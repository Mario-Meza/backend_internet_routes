# services/route_helpers.py
from bson import ObjectId
from fastapi import HTTPException

from core.database import (
    customers_collection,
    routes_collection,
    technicians_collection,
)
from schemas.route import RouteDetailResponse, RouteResponse


def validate_object_id(value: str, label: str = "ID") -> ObjectId:
    """Valida que un string sea un ObjectId válido o responde 400."""
    if not ObjectId.is_valid(value):
        raise HTTPException(
            status_code=400,
            detail=f"{label} inválido",
        )
    return ObjectId(value)


async def get_route_or_404(route_id: str) -> dict:
    """Valida el ID y devuelve la ruta, o responde 400 / 404."""
    route_object_id = validate_object_id(route_id, "ID de ruta")
    route = await routes_collection.find_one({"_id": route_object_id})

    if not route:
        raise HTTPException(
            status_code=404,
            detail="Ruta no encontrada",
        )

    return route


def ensure_route_access(
    current_user: dict,
    route: dict,
    detail: str = "No tienes acceso a esta ruta.",
) -> None:
    """Permite acceso al admin o al técnico asignado a la ruta; resto -> 403."""
    role = current_user.get("role")
    if role == "admin":
        return

    technician_id = current_user.get("id")
    if (
        role == "technician"
        and technician_id
        and route.get("technician_id") == technician_id
    ):
        return

    raise HTTPException(status_code=403, detail=detail)


async def validate_active_technician(technician_id: str) -> dict:
    """Verifica que el técnico exista y esté activo."""
    tech_object_id = validate_object_id(technician_id, "ID de técnico")
    technician = await technicians_collection.find_one(
        {
            "_id": tech_object_id,
            "active": True,
        }
    )

    if not technician:
        raise HTTPException(
            status_code=404,
            detail="Técnico no encontrado o inactivo",
        )

    return technician


async def validate_active_customers(customer_ids: list[str]) -> None:
    """Valida en lote que todos los clientes tengan ID válido y estén activos."""
    invalid_customer_ids = [
        customer_id
        for customer_id in customer_ids
        if not ObjectId.is_valid(customer_id)
    ]
    if invalid_customer_ids:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Uno o más IDs de clientes son inválidos",
                "customer_ids": invalid_customer_ids,
            },
        )

    if not customer_ids:
        return

    customer_object_ids = [ObjectId(customer_id) for customer_id in customer_ids]
    found_customer_ids: set[str] = set()

    async for customer in customers_collection.find(
        {
            "_id": {"$in": customer_object_ids},
            "active": {"$ne": False},
        }
    ):
        found_customer_ids.add(str(customer["_id"]))

    missing_customer_ids = [
        customer_id
        for customer_id in customer_ids
        if customer_id not in found_customer_ids
    ]
    if missing_customer_ids:
        raise HTTPException(
            status_code=404,
            detail={
                "message": "Uno o más clientes no fueron encontrados",
                "customer_ids": missing_customer_ids,
            },
        )


def serialize_route(route: dict) -> RouteResponse:
    """Convierte un documento de MongoDB a RouteResponse."""
    return RouteResponse(
        id=str(route["_id"]),
        route_date=route["route_date"],
        technician_id=route["technician_id"],
        status=route["status"],
        services=route.get("services", []),
    )


async def build_route_detail(route: dict) -> RouteDetailResponse:
    """Arma el detalle de la ruta enriquecido con técnico y clientes."""
    technician_id = route["technician_id"]
    if not ObjectId.is_valid(technician_id):
        raise HTTPException(
            status_code=500,
            detail="La ruta contiene un ID de técnico inválido",
        )

    technician = await technicians_collection.find_one({"_id": ObjectId(technician_id)})
    if not technician:
        raise HTTPException(
            status_code=404,
            detail="El técnico de la ruta no fue encontrado",
        )

    route_services = route.get("services", [])
    customer_object_ids = [
        ObjectId(service["customer_id"])
        for service in route_services
        if ObjectId.is_valid(service["customer_id"])
    ]

    customers_map: dict[str, dict] = {}
    if customer_object_ids:
        async for customer in customers_collection.find(
            {"_id": {"$in": customer_object_ids}}
        ):
            customers_map[str(customer["_id"])] = {
                "id": str(customer["_id"]),
                "name": customer["name"],
                "phone": customer["phone"],
                "location": customer["location"],
                "reference": customer.get("reference"),
            }

    services = [
        {
            "service_id": service["service_id"],
            "customer_id": service["customer_id"],
            "customer": customers_map.get(service["customer_id"]),
            "service_type": service["service_type"],
            "status": service["status"],
            "notes": service.get("notes"),
            "started_at": service.get("started_at"),
            "completed_at": service.get("completed_at"),
        }
        for service in route_services
    ]

    return RouteDetailResponse(
        id=str(route["_id"]),
        route_date=route["route_date"],
        technician_id=technician_id,
        technician={
            "id": str(technician["_id"]),
            "name": technician["name"],
            "phone": technician.get("phone"),
            "active": technician.get("active", True),
        },
        status=route["status"],
        services=services,
    )