# services/route_service.py
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException

from core.database import routes_collection
from core.websockets import manager
from schemas.route import (
    RouteCreate,
    RouteDetailResponse,
    RouteResponse,
    RouteStatus,
    RouteStatusUpdate,
    RouteUpdate,
    ServiceStatus,
)
from services.route_helpers import (
    build_route_detail,
    ensure_route_access,
    get_route_or_404,
    serialize_route,
    validate_active_customers,
    validate_active_technician,
)


async def create_route(route: RouteCreate) -> RouteResponse:
    await validate_active_technician(route.technician_id)
    await validate_active_customers([service.customer_id for service in route.services])

    services = [
        {
            "service_id": str(uuid4()),
            "customer_id": service.customer_id,
            "service_type": service.service_type.value,
            "status": ServiceStatus.PENDING.value,
            "notes": None,
            "started_at": None,
            "completed_at": None,
        }
        for service in route.services
    ]

    now = datetime.now(UTC)
    route_data = {
        "route_date": route.route_date.isoformat(),
        "technician_id": route.technician_id,
        "status": RouteStatus.ASSIGNED.value,
        "services": services,
        "created_at": now,
        "updated_at": now,
    }

    result = await routes_collection.insert_one(route_data)

    await manager.notify_technician(
        technician_id=route.technician_id,
        message={
            "event": "NEW_ROUTE_ASSIGNED",
            "route_detail": {
                "id": str(result.inserted_id),
                "date": route.route_date.isoformat(),
                "status": RouteStatus.ASSIGNED.value,
            },
        },
    )

    return RouteResponse(
        id=str(result.inserted_id),
        route_date=route.route_date,
        technician_id=route.technician_id,
        status=RouteStatus.ASSIGNED,
        services=services,
    )


async def get_route_detail(route_id: str, current_user: dict) -> RouteDetailResponse:
    route = await get_route_or_404(route_id)
    ensure_route_access(current_user, route)
    return await build_route_detail(route)


async def list_routes(current_user: dict) -> list[RouteResponse]:
    query: dict = {}

    if current_user.get("role") != "admin":
        technician_id = current_user.get("id")
        if current_user.get("role") != "technician" or not technician_id:
            raise HTTPException(
                status_code=403,
                detail="No tienes acceso a las rutas.",
            )
        query = {"technician_id": technician_id}

    routes: list[RouteResponse] = []
    async for route in routes_collection.find(query).sort("route_date", -1):
        routes.append(serialize_route(route))
    return routes


async def update_route(route_id: str, data: RouteUpdate) -> RouteResponse:
    route = await get_route_or_404(route_id)

    if route["status"] != RouteStatus.ASSIGNED.value:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden editar rutas que estén en estado assigned.",
        )

    update_data: dict = {}
    if data.route_date is not None:
        update_data["route_date"] = data.route_date.isoformat()

    if data.technician_id is not None:
        await validate_active_technician(data.technician_id)
        update_data["technician_id"] = data.technician_id

    if not update_data:
        raise HTTPException(
            status_code=400,
            detail="No se proporcionaron datos para actualizar.",
        )

    update_data["updated_at"] = datetime.now(UTC)
    result = await routes_collection.update_one(
        {"_id": route["_id"]},
        {"$set": update_data},
    )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=400,
            detail="No se pudo actualizar la ruta.",
        )

    updated_route = await routes_collection.find_one({"_id": route["_id"]})
    return serialize_route(updated_route)


async def update_route_status(
    route_id: str,
    data: RouteStatusUpdate,
    current_user: dict,
) -> RouteResponse:
    """Actualiza el estado de una ruta aplicando las reglas de transición."""
    route = await get_route_or_404(route_id)
    ensure_route_access(
        current_user,
        route,
        detail="No puedes modificar la ruta de otro técnico.",
    )

    if current_user.get("role") != "admin" and data.status == RouteStatus.CANCELED:
        raise HTTPException(
            status_code=403,
            detail="Solo la oficina puede cancelar una ruta.",
        )

    route_object_id = route["_id"]
    current_status = route["status"]
    new_status = data.status.value

    if current_status == new_status:
        if new_status == RouteStatus.CANCELED.value:
            await routes_collection.update_one(
                {
                    "_id": route_object_id,
                    "status": RouteStatus.CANCELED.value,
                },
                {
                    "$set": {
                        "services.$[service].status": ServiceStatus.CANCELED.value,
                    }
                },
                array_filters=[
                    {
                        "service.status": {
                            "$in": [
                                ServiceStatus.PENDING.value,
                                ServiceStatus.IN_PROGRESS.value,
                            ]
                        }
                    }
                ],
            )
            route = await routes_collection.find_one({"_id": route_object_id})
        return serialize_route(route)

    if current_status in {RouteStatus.COMPLETED.value, RouteStatus.CANCELED.value}:
        raise HTTPException(
            status_code=409,
            detail="Una ruta completada o cancelada no puede cambiar de estado.",
        )

    now = datetime.now(UTC)

    if (
        current_status == RouteStatus.ASSIGNED.value
        and new_status == RouteStatus.IN_PROGRESS.value
    ):
        result = await routes_collection.update_one(
            {
                "_id": route_object_id,
                "status": RouteStatus.ASSIGNED.value,
            },
            {
                "$set": {
                    "status": RouteStatus.IN_PROGRESS.value,
                    "updated_at": now,
                }
            },
        )
    elif new_status == RouteStatus.CANCELED.value and current_status in {
        RouteStatus.ASSIGNED.value,
        RouteStatus.IN_PROGRESS.value,
    }:
        result = await routes_collection.update_one(
            {
                "_id": route_object_id,
                "status": current_status,
            },
            {
                "$set": {
                    "status": RouteStatus.CANCELED.value,
                    "updated_at": now,
                    "services.$[service].status": ServiceStatus.CANCELED.value,
                }
            },
            array_filters=[
                {
                    "service.status": {
                        "$in": [
                            ServiceStatus.PENDING.value,
                            ServiceStatus.IN_PROGRESS.value,
                        ]
                    }
                }
            ],
        )
    elif (
        current_status == RouteStatus.IN_PROGRESS.value
        and new_status == RouteStatus.COMPLETED.value
    ):
        services = route.get("services", [])
        if not services:
            raise HTTPException(
                status_code=409,
                detail="La ruta no tiene servicios y no se puede completar.",
            )

        if not all(
            service.get("status") == ServiceStatus.COMPLETED.value
            for service in services
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "No se puede completar la ruta porque todavía existen "
                    "servicios pendientes, en proceso o cancelados."
                ),
            )

        result = await routes_collection.update_one(
            {
                "_id": route_object_id,
                "status": RouteStatus.IN_PROGRESS.value,
            },
            {
                "$set": {
                    "status": RouteStatus.COMPLETED.value,
                    "updated_at": now,
                }
            },
        )
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                f"No se permite cambiar la ruta de '{current_status}' "
                f"a '{new_status}'."
            ),
        )

    if result.modified_count == 0:
        raise HTTPException(
            status_code=409,
            detail=(
                "La ruta cambió mientras se procesaba la solicitud. "
                "Recarga la página e inténtalo de nuevo."
            ),
        )

    updated_route = await routes_collection.find_one({"_id": route_object_id})
    if not updated_route:
        raise HTTPException(
            status_code=404,
            detail="Ruta no encontrada después de actualizarla.",
        )

    if new_status == RouteStatus.CANCELED.value:
        await manager.notify_technician(
            technician_id=updated_route["technician_id"],
            message={
                "event": "ROUTE_CANCELED",
                "route_detail": {"id": str(updated_route["_id"])},
            },
        )
        await manager.notify_admins(
            {
                "event": "ROUTE_UPDATED",
                "route_id": str(updated_route["_id"]),
                "status": updated_route["status"],
            }
        )

    return serialize_route(updated_route)


async def delete_route(route_id: str) -> None:
    route = await get_route_or_404(route_id)

    if route["status"] != RouteStatus.ASSIGNED.value:
        raise HTTPException(
            status_code=409,
            detail=(
                "Solo se pueden eliminar rutas asignadas. "
                "Las rutas en proceso, completadas o canceladas "
                "se conservan como historial."
            ),
        )

    route_object_id = route["_id"]
    technician_id_to_notify = route["technician_id"]

    result = await routes_collection.delete_one({"_id": route_object_id})
    if result.deleted_count == 0:
        raise HTTPException(
            status_code=404,
            detail="No se pudo eliminar la ruta.",
        )

    await manager.notify_technician(
        technician_id=technician_id_to_notify,
        message={
            "event": "ROUTE_DELETED",
            "route_detail": {"id": str(route_object_id)},
        },
    )