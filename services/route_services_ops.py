# services/route_services_ops.py
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException

from core.database import customers_collection, routes_collection
from core.websockets import manager
from schemas.route import (
    CompleteServiceRequest,
    RouteResponse,
    RouteServiceCreate,
    RouteServiceUpdate,
    RouteStatus,
    ServiceStatus,
)
from services.route_helpers import (
    ensure_route_access,
    get_route_or_404,
    serialize_route,
    validate_object_id,
)


async def add_route_service(route_id: str, service: RouteServiceCreate) -> RouteResponse:
    route = await get_route_or_404(route_id)

    if route.get("status") != RouteStatus.ASSIGNED.value:
        raise HTTPException(
            status_code=409,
            detail="Solo se pueden agregar servicios a una ruta asignada.",
        )

    customer_object_id = validate_object_id(service.customer_id, "ID de cliente")
    customer = await customers_collection.find_one(
        {
            "_id": customer_object_id,
            "active": {"$ne": False},
        }
    )
    if not customer:
        raise HTTPException(
            status_code=404,
            detail="Cliente no encontrado o inactivo",
        )

    new_service = {
        "service_id": str(uuid4()),
        "customer_id": service.customer_id,
        "service_type": service.service_type.value,
        "status": ServiceStatus.PENDING.value,
        "notes": None,
        "started_at": None,
        "completed_at": None,
    }

    result = await routes_collection.update_one(
        {
            "_id": route["_id"],
            "status": RouteStatus.ASSIGNED.value,
        },
        {
            "$push": {"services": new_service},
            "$set": {"updated_at": datetime.now(UTC)},
        },
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=409,
            detail="No se pudo agregar el servicio.",
        )

    updated_route = await routes_collection.find_one({"_id": route["_id"]})

    await manager.notify_technician(
        technician_id=updated_route["technician_id"],
        message={
            "event": "NEW_SERVICE_ADDED",
            "route_detail": {
                "id": str(updated_route["_id"]),
                "status": updated_route["status"],
            },
        },
    )

    return serialize_route(updated_route)



async def start_service(
    route_id: str,
    service_id: str,
    current_user: dict,
) -> RouteResponse:
    route = await get_route_or_404(route_id)
    ensure_route_access(
        current_user,
        route,
        detail="Esta ruta pertenece a otro técnico.",
    )
    route_object_id = route["_id"]

    if route.get("status") not in {
        RouteStatus.ASSIGNED.value,
        RouteStatus.IN_PROGRESS.value,
    }:
        raise HTTPException(
            status_code=409,
            detail="No se pueden iniciar servicios en una ruta completada o cancelada.",
        )

    service_exists = any(
        item.get("service_id") == service_id for item in route.get("services", [])
    )
    if not service_exists:
        raise HTTPException(
            status_code=404,
            detail="Servicio no encontrado",
        )

    now = datetime.now(UTC)
    result = await routes_collection.update_one(
        {
            "_id": route_object_id,
            "status": {
                "$in": [
                    RouteStatus.ASSIGNED.value,
                    RouteStatus.IN_PROGRESS.value,
                ]
            },
            "services": {
                "$elemMatch": {
                    "service_id": service_id,
                    "status": ServiceStatus.PENDING.value,
                }
            },
        },
        {
            "$set": {
                "services.$.status": ServiceStatus.IN_PROGRESS.value,
                "services.$.started_at": now,
                "status": RouteStatus.IN_PROGRESS.value,
                "updated_at": now,
            }
        },
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=409,
            detail=(
                "El servicio ya no está pendiente o la ruta dejó de estar activa. "
                "Actualiza la página."
            ),
        )

    updated_route = await routes_collection.find_one({"_id": route_object_id})

    await manager.notify_admins(
        {
            "event": "ROUTE_UPDATED",
            "route_id": str(updated_route["_id"]),
            "service_id": service_id,
            "status": updated_route["status"],
        }
    )

    return serialize_route(updated_route)


async def complete_service(
    route_id: str,
    service_id: str,
    data: CompleteServiceRequest | None,
    current_user: dict,
) -> RouteResponse:
    route = await get_route_or_404(route_id)
    ensure_route_access(
        current_user,
        route,
        detail="Esta ruta pertenece a otro técnico.",
    )
    route_object_id = route["_id"]
    notes = data.notes if data else None

    if route.get("status") != RouteStatus.IN_PROGRESS.value:
        raise HTTPException(
            status_code=409,
            detail="Solo se pueden completar servicios de una ruta en proceso.",
        )

    service_exists = any(
        item.get("service_id") == service_id for item in route.get("services", [])
    )
    if not service_exists:
        raise HTTPException(
            status_code=404,
            detail="Servicio no encontrado",
        )

    now = datetime.now(UTC)
    result = await routes_collection.update_one(
        {
            "_id": route_object_id,
            "status": RouteStatus.IN_PROGRESS.value,
            "services": {
                "$elemMatch": {
                    "service_id": service_id,
                    "status": ServiceStatus.IN_PROGRESS.value,
                }
            },
        },
        {
            "$set": {
                "services.$.status": ServiceStatus.COMPLETED.value,
                "services.$.completed_at": now,
                "services.$.notes": notes,
                "updated_at": now,
            }
        },
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=409,
            detail=(
                "El servicio debe estar en proceso y la ruta debe seguir activa "
                "para poder completarlo."
            ),
        )

    updated_route = await routes_collection.find_one({"_id": route_object_id})
    services = updated_route.get("services", [])
    all_completed = bool(services) and all(
        item.get("status") == ServiceStatus.COMPLETED.value for item in services
    )

    if all_completed:
        await routes_collection.update_one(
            {
                "_id": route_object_id,
                "status": RouteStatus.IN_PROGRESS.value,
            },
            {
                "$set": {
                    "status": RouteStatus.COMPLETED.value,
                    "updated_at": datetime.now(UTC),
                }
            },
        )
        updated_route = await routes_collection.find_one({"_id": route_object_id})

        # we can notify admins that the route is completed
        await manager.notify_admins(
            {
                "event": "ROUTE_UPDATED",
                "route_id": str(updated_route["_id"]),
                "service_id": service_id,
                "status": updated_route["status"],
            }
        )
    return serialize_route(updated_route)


async def update_route_service(
    route_id: str,
    service_id: str,
    data: RouteServiceUpdate,
) -> RouteResponse:
    route = await get_route_or_404(route_id)

    if route["status"] != RouteStatus.ASSIGNED.value:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden editar servicios de rutas que estén en estado assigned.",
        )

    service = next(
        (item for item in route.get("services", []) if item.get("service_id") == service_id),
        None,
    )
    if not service:
        raise HTTPException(status_code=404, detail="Servicio no encontrado")

    if service["status"] != ServiceStatus.PENDING.value:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden editar servicios que estén pendientes.",
        )

    update_fields: dict = {}
    if data.customer_id is not None:
        customer_object_id = validate_object_id(data.customer_id, "ID de cliente")
        customer = await customers_collection.find_one({"_id": customer_object_id})
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente no encontrado")
        update_fields["services.$.customer_id"] = data.customer_id

    if data.service_type is not None:
        update_fields["services.$.service_type"] = data.service_type.value

    if not update_fields:
        raise HTTPException(
            status_code=400,
            detail="No se proporcionaron datos para actualizar.",
        )

    update_fields["updated_at"] = datetime.now(UTC)

    result = await routes_collection.update_one(
        {
            "_id": route["_id"],
            "services.service_id": service_id,
        },
        {"$set": update_fields},
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=400,
            detail="No se pudo actualizar el servicio.",
        )

    updated_route = await routes_collection.find_one({"_id": route["_id"]})
    return serialize_route(updated_route)


async def delete_route_service(route_id: str, service_id: str) -> None:
    route = await get_route_or_404(route_id)

    if route["status"] != RouteStatus.ASSIGNED.value:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden eliminar servicios de rutas que estén en estado assigned.",
        )

    services = route.get("services", [])
    service = next(
        (item for item in services if item.get("service_id") == service_id),
        None,
    )
    if not service:
        raise HTTPException(status_code=404, detail="Servicio no encontrado")

    if service["status"] != ServiceStatus.PENDING.value:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden eliminar servicios que estén pendientes.",
        )

    if len(services) <= 1:
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar el último servicio de la ruta.",
        )

    route_object_id = route["_id"]
    result = await routes_collection.update_one(
        {"_id": route_object_id},
        {
            "$pull": {"services": {"service_id": service_id}},
            "$set": {"updated_at": datetime.now(UTC)},
        },
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=400,
            detail="No se pudo eliminar el servicio.",
        )

    await manager.notify_technician(
        technician_id=route["technician_id"],
        message={
            "event": "SERVICE_DELETED",
            "route_detail": {
                "id": str(route_object_id),
                "service_id": service_id,
            },
        },
    )