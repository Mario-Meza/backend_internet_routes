# routers/routes.py
from fastapi import APIRouter, Depends, status

from core.security import get_current_user, require_admin
from schemas.route import (
    CompleteServiceRequest,
    RouteCreate,
    RouteDetailResponse,
    RouteResponse,
    RouteServiceCreate,
    RouteServiceUpdate,
    RouteStatusUpdate,
    RouteUpdate,
)
from services import route_service, route_services_ops

router = APIRouter(
    prefix="/routes",
    tags=["Routes"],
)


@router.post(
    "/",
    response_model=RouteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_route(route: RouteCreate):
    return await route_service.create_route(route)


@router.get("/{route_id}", response_model=RouteDetailResponse)
async def get_route(
    route_id: str,
    current_user: dict = Depends(get_current_user),
):
    return await route_service.get_route_detail(route_id, current_user)


@router.get("/", response_model=list[RouteResponse])
async def get_routes(current_user: dict = Depends(get_current_user)):
    return await route_service.list_routes(current_user)


@router.put(
    "/{route_id}",
    response_model=RouteResponse,
    dependencies=[Depends(require_admin)],
)
async def update_route(route_id: str, data: RouteUpdate):
    return await route_service.update_route(route_id, data)


@router.patch("/{route_id}/status", response_model=RouteResponse)
async def update_route_status(
    route_id: str,
    data: RouteStatusUpdate,
    current_user: dict = Depends(get_current_user),
):
    return await route_service.update_route_status(route_id, data, current_user)


@router.delete(
    "/{route_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_route(route_id: str):
    await route_service.delete_route(route_id)


@router.post(
    "/{route_id}/services",
    response_model=RouteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def add_route_service(route_id: str, service: RouteServiceCreate):
    return await route_services_ops.add_route_service(route_id, service)


@router.patch(
    "/{route_id}/services/{service_id}/start",
    response_model=RouteResponse,
)
async def start_service(
    route_id: str,
    service_id: str,
    current_user: dict = Depends(get_current_user),
):
    return await route_services_ops.start_service(route_id, service_id, current_user)


@router.patch(
    "/{route_id}/services/{service_id}/complete",
    response_model=RouteResponse,
)
async def complete_service(
    route_id: str,
    service_id: str,
    data: CompleteServiceRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    return await route_services_ops.complete_service(
        route_id,
        service_id,
        data,
        current_user,
    )


@router.put(
    "/{route_id}/services/{service_id}",
    response_model=RouteResponse,
    dependencies=[Depends(require_admin)],
)
async def update_route_service(
    route_id: str,
    service_id: str,
    data: RouteServiceUpdate,
):
    return await route_services_ops.update_route_service(route_id, service_id, data)


@router.delete(
    "/{route_id}/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_route_service(route_id: str, service_id: str):
    await route_services_ops.delete_route_service(route_id, service_id)