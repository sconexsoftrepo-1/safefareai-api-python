"""Bridge to YOUR existing driver-assignment and user data (read-only).

>>> WIRE-UP POINT 2 <<<
The three SQL statements below are the only guesses about tables outside
``vehicle_maintenance`` / ``vehicles``. Replace them with your real
relationships (or replace this class with calls into your existing services).
They are SELECT-only; nothing here creates or alters tables.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Protocol

from app.core.vm_database import Database

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Recipient:
    user_id: Any
    role: str  # "fleet_owner" | "driver"
    email: Optional[str] = None
    phone: Optional[str] = None
    device_token: Optional[str] = None


class MaintenanceDirectory(Protocol):
    def driver_vehicle_numbers(self, tenant_id, driver_user_id) -> set[str]: ...
    def fleet_owner_recipients(self, tenant_id, vehicle_number: Optional[str] = None) -> list[Recipient]: ...
    def driver_recipients(self, tenant_id, vehicle_number: str) -> list[Recipient]: ...
    def vehicle_drivers(self, tenant_id, vehicle_numbers: list) -> dict: ...
    def tenants_of_driver_vehicle(self, driver_id, vehicle_number: str) -> list: ...


# The chain used everywhere below (all read-only SELECTs):
#   vehicles.driver_id  = drivers.id
#   drivers.user_id     = users.id            (the driver's user: gets the driver alert)
#   users.parent_user_id = users.id           (the fleet owner: gets the owner alert; must be in the vehicle's tenant)
# A vehicle's driver_id belongs to the caller if it equals the sent id (drivers.id) OR drivers.user_id equals it.
DRIVER_VEHICLES_SQL = (
    "SELECT v.vehicle_number FROM [{schema}].[{vehicles}] v WHERE v.tenant_id = ? AND EXISTS ("
    "SELECT 1 FROM [{schema}].[{drivers}] d WHERE d.id = v.driver_id AND (d.id = ? OR d.user_id = ?))"
)
# Fleet owner recipient of ONE vehicle: vehicles.driver_id -> drivers.user_id -> users.parent_user_id -> users.id.
# Columns: user_id, email, phone. No status filter; the owner must be in the vehicle's tenant.
FLEET_OWNER_OF_VEHICLE_SQL = (
    "SELECT DISTINCT o.id, o.email, o.phone FROM [{schema}].[{vehicles}] v "
    "JOIN [{schema}].[{drivers}] d ON d.id = v.driver_id "
    "JOIN [{schema}].[users] u ON u.id = d.user_id "
    "JOIN [{schema}].[users] o ON o.id = u.parent_user_id AND o.tenant_id = v.tenant_id "
    "WHERE v.tenant_id = ? AND LTRIM(RTRIM(v.vehicle_number)) = ?"
)
# The driver of a vehicle. The alert is STORED under vehicles.driver_id (= drivers.id) so it matches the vehicles table;
# email / phone come from the driver's user (drivers.user_id -> users.id). Columns: driver_id, email, phone.
VEHICLE_DRIVERS_SQL = (
    "SELECT v.driver_id, u.email, u.phone FROM [{schema}].[{vehicles}] v "
    "JOIN [{schema}].[{drivers}] d ON d.id = v.driver_id "
    "JOIN [{schema}].[users] u ON u.id = d.user_id AND u.tenant_id = v.tenant_id "
    "WHERE v.tenant_id = ? AND LTRIM(RTRIM(v.vehicle_number)) = ? AND u.status = 'ACTIVE'"
)
# vehicle -> driver id (drivers.id) + driver NAME from users.display_name via drivers.user_id.
# {marks} is replaced by one ? per vehicle number.
VEHICLE_DRIVER_NAMES_SQL = (
    "SELECT LTRIM(RTRIM(v.vehicle_number)), v.driver_id, u.display_name FROM [{schema}].[{vehicles}] v "
    "LEFT JOIN [{schema}].[{drivers}] d ON d.id = v.driver_id "
    "LEFT JOIN [{schema}].[users] u ON u.id = d.user_id AND u.tenant_id = v.tenant_id "
    "WHERE v.tenant_id = ? AND LTRIM(RTRIM(v.vehicle_number)) IN ({marks})"
)
# Which tenant(s) does this vehicle belong to, for this driver id? Used to check a driver's own id.
VEHICLE_TENANTS_SQL = (
    "SELECT DISTINCT v.tenant_id FROM [{schema}].[{vehicles}] v "
    "WHERE LTRIM(RTRIM(v.vehicle_number)) = ?"
)
DRIVER_VEHICLE_TENANTS_SQL = (
    "SELECT DISTINCT v.tenant_id FROM [{schema}].[{vehicles}] v "
    "WHERE LTRIM(RTRIM(v.vehicle_number)) = ? AND EXISTS ("
    "SELECT 1 FROM [{schema}].[{drivers}] d WHERE d.id = v.driver_id AND (d.id = ? OR d.user_id = ?))"
)


class SqlMaintenanceDirectory:
    def __init__(self, db: Database, schema: str = "dbo", vehicles_table: str = "vehicles",
                 drivers_table: str = "drivers"):
        self._db = db
        self._fmt = {"schema": schema, "vehicles": vehicles_table, "drivers": drivers_table}

    def _query(self, sql: str, *params, **fmt) -> list:
        with self._db.transaction() as conn:
            cur = conn.cursor()
            cur.execute(sql.format(**self._fmt, **fmt), *params)
            return cur.fetchall()

    def driver_vehicle_numbers(self, tenant_id, driver_user_id) -> set[str]:
        rows = self._query(DRIVER_VEHICLES_SQL, tenant_id, driver_user_id, driver_user_id)
        return {str(r[0]).strip() for r in rows if r[0] is not None}

    def fleet_owner_recipients(self, tenant_id, vehicle_number=None) -> list[Recipient]:
        """The owner of this vehicle's driver (users.parent_user_id of drivers.user_id), in the vehicle's tenant."""
        if vehicle_number is None:
            return []
        rows = self._query(FLEET_OWNER_OF_VEHICLE_SQL, tenant_id, vehicle_number)
        return [Recipient(r[0], "fleet_owner", r[1], r[2]) for r in rows]

    def driver_recipients(self, tenant_id, vehicle_number) -> list[Recipient]:
        rows = self._query(VEHICLE_DRIVERS_SQL, tenant_id, vehicle_number)
        return [Recipient(r[0], "driver", r[1], r[2]) for r in rows]

    def vehicle_drivers(self, tenant_id, vehicle_numbers) -> dict:
        """{vehicle_number: {"driver_id": ..., "driver_name": ...}} (name from users.display_name)."""
        numbers = sorted({str(v).strip() for v in vehicle_numbers})
        if not numbers:
            return {}
        rows = self._query(VEHICLE_DRIVER_NAMES_SQL, tenant_id, *numbers, marks=", ".join("?" for _ in numbers))
        return {str(r[0]).strip(): {"driver_id": r[1], "driver_name": r[2]} for r in rows}

    def tenants_of_driver_vehicle(self, driver_id, vehicle_number) -> list:
        if driver_id is None:          # driver_id is optional on postpone / complete: identify the vehicle by number only
            return [r[0] for r in self._query(VEHICLE_TENANTS_SQL, vehicle_number)]
        return [r[0] for r in self._query(DRIVER_VEHICLE_TENANTS_SQL, vehicle_number, driver_id, driver_id)]