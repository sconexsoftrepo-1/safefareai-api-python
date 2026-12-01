from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.integration.auth_adapter import CurrentUser, get_current_user
from app.schemas.tyre_maintenance import (
    CreateTyreMaintenanceRequest,
    TyreChangeCompleteRequest,
)
from app.services import tyre_maintenance_service as service


router = APIRouter(
    prefix="/api/v1/tyre-maintenance",
    tags=["Tyre Maintenance"],
)


@router.get("/alerts")
def get_alerts(
    vehicle_number: str | None = Query(
        None,
        description="Only return alerts for this vehicle. Omit for all vehicles.",
    ),
    user: CurrentUser = Depends(get_current_user),
):
    """
    Alerts for the logged-in user's organization (tenant from the auth/JWT user),
    newest first.
    Without vehicle_number: all vehicles of the organization.
    With vehicle_number: only that vehicle's alerts.
    """

    items = service.get_alerts(user.tenant_id, vehicle_number=vehicle_number)

    return {
        "count": len(items),
        "items": items,
    }


@router.get("/vehicle/{vehicle_number}")
def get_tyre_maintenance_by_vehicle(
    vehicle_number: str,
    user: CurrentUser = Depends(get_current_user),
):
    """Get tyre maintenance details using vehicle number."""

    try:
        return service.get_tyre_maintenance_by_vehicle(
            tenant_id=user.tenant_id,
            vehicle_number=vehicle_number,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )


@router.post("/vehicle/{vehicle_number}/register")
def create_tyre_maintenance(
    vehicle_number: str,
    payload: CreateTyreMaintenanceRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Create the first tyre maintenance record for a new vehicle.
    tenant_id / device_id are taken from dbo.vehicles by vehicle_number.
    Skipped (no changes) if the vehicle already has one.
    """

    try:
        return service.create_tyre_maintenance_by_vehicle(
            vehicle_number=vehicle_number,
            tyre_life_limit_km=payload.tyre_life_limit_km,
            current_date=payload.current_date,
            tenant_id=user.tenant_id,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )


@router.post("/vehicle/{vehicle_number}/complete")
def complete_tyre_replacement(
    vehicle_number: str,
    payload: TyreChangeCompleteRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Complete tyre replacement using vehicle number."""

    try:
        return service.complete_tyre_replacement_by_vehicle(
            tenant_id=user.tenant_id,
            vehicle_number=vehicle_number,
            replacement_date=payload.replacement_date,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )