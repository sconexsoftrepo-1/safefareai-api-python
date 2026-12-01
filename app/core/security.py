"""JWT access-token validation - a Python port of the FleetManagement (Java) resource server.

Java reference: SecurityConfig.jwtDecoder + FleetJwtAuthenticationConverter + AuthPrincipal.

Token (issued by the Java service, JwtTokenService):
    HS256, signed with FLEET_JWT_SECRET (Base64, decodes to >= 32 bytes), issuer FLEET_JWT_ISSUER
    (default ``safefare-fleet-bff``). Claims: sub=user id, tid=tenant id (absent for the Safe-Fare Admin),
    role, platform (true when no tenant), perms, exp, iat.

Tenant rules (same as Java):
    * Tenant user: tenant_id is ALWAYS the ``tid`` claim. An ``X-Tenant-Id`` header / ``?tenantId=`` is optional
      and, when sent, must equal the token's tenant, otherwise 403.
    * Safe-Fare Admin (no ``tid``): must name the tenant with ``X-Tenant-Id`` (or ``?tenantId=``), otherwise 400.

Not ported: the Java side also re-reads the user / tenant status and permissions from its database on every
request. This service only verifies the token (signature, issuer, expiry), so a disabled user keeps working
until the 15 minute access token expires.
"""
from __future__ import annotations

import base64
import binascii
import logging
import os
from dataclasses import dataclass
from typing import Any, Optional

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer

log = logging.getLogger(__name__)

# Declares the Bearer scheme so Swagger (/docs) shows the "Authorize" button. The token itself is validated below.
bearer_scheme = HTTPBearer(auto_error=False, description="Access token from the FleetManagement login")

TENANT_HEADER = "X-Tenant-Id"
TENANT_PARAM = "tenantId"

_MIN_SECRET_BYTES = 32
_secret_cache: Optional[bytes] = None


@dataclass(frozen=True)
class AuthPrincipal:
    user_id: int
    tenant_id: Optional[int]        # the tenant every query must use (home tenant, or the admin's selected one)
    home_tenant_id: Optional[int]   # None for the Safe-Fare Admin
    role: str                       # role code from the token, e.g. "ADMIN", "MANAGER", "DRIVER"
    permissions: frozenset
    is_platform: bool


def _error(status: int, message: str) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return HTTPException(status_code=status, detail=message, headers=headers)


def _secret() -> bytes:
    """FLEET_JWT_SECRET must be the same Base64 value the Java service uses."""
    global _secret_cache
    if _secret_cache is not None:
        return _secret_cache
    raw = os.getenv("FLEET_JWT_SECRET", "").strip()
    if not raw:
        log.error("FLEET_JWT_SECRET is not set; every authenticated request is rejected")
        raise _error(500, "Authentication is not configured")
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise _error(500, "FLEET_JWT_SECRET must be Base64 encoded")
    if len(key) < _MIN_SECRET_BYTES:
        raise _error(500, "FLEET_JWT_SECRET must decode to at least 32 bytes")
    _secret_cache = key
    return key


def _bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _error(401, "Authentication required")
    return token.strip()


def decode_token(token: str) -> dict:
    """Verify signature (HS256 only), issuer, expiry and the required claims; return the claims."""
    issuer = os.getenv("FLEET_JWT_ISSUER", "safefare-fleet-bff")
    try:
        return jwt.decode(
            token,
            _secret(),
            algorithms=["HS256"],                     # never accept "none" or another algorithm
            issuer=issuer,
            options={"require": ["exp", "iss", "sub"]},
            leeway=5,
        )
    except jwt.ExpiredSignatureError:
        raise _error(401, "Token has expired")
    except jwt.InvalidTokenError:
        raise _error(401, "Invalid token")


def _to_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _requested_tenant(request: Request) -> Optional[int]:
    """The tenant named by X-Tenant-Id / ?tenantId=. Both may be sent but must agree."""
    header = (request.headers.get(TENANT_HEADER) or "").strip() or None
    param = (request.query_params.get(TENANT_PARAM) or "").strip() or None
    if header and param and header != param:
        raise _error(400, f"{TENANT_HEADER} and ?{TENANT_PARAM}= name different tenants")
    raw = header or param
    if raw is None:
        return None
    tenant = _to_int(raw)
    if tenant is None:
        raise _error(400, f"{TENANT_HEADER} / ?{TENANT_PARAM}= must be a tenant id")
    return tenant


def get_principal(request: Request, _credentials=Depends(bearer_scheme)) -> AuthPrincipal:
    """FastAPI dependency: validate the Bearer token and return the caller. Cached per request."""
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached

    claims = decode_token(_bearer_token(request))
    user_id = _to_int(claims.get("sub"))
    if user_id is None:
        raise _error(401, "Invalid token")

    home_tenant = _to_int(claims.get("tid"))
    if claims.get("tid") is not None and home_tenant is None:
        raise _error(401, "Invalid token")
    requested = _requested_tenant(request)

    if home_tenant is not None:
        if requested is not None and requested != home_tenant:
            raise _error(403, "You cannot access another tenant")
        tenant = home_tenant                      # always from the token, never from the request
    else:
        if requested is None:
            raise _error(400, f"Safe-Fare Admin must send the {TENANT_HEADER} header (or ?{TENANT_PARAM}=)")
        tenant = requested

    principal = AuthPrincipal(
        user_id=user_id,
        tenant_id=tenant,
        home_tenant_id=home_tenant,
        role=str(claims.get("role") or "").strip(),
        permissions=frozenset(claims.get("perms") or ()),
        is_platform=home_tenant is None,
    )
    request.state.principal = principal
    return principal
