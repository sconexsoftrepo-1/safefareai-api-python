from fastapi import Depends

from app.core.security import AuthPrincipal, get_principal


def get_tenant_id(principal: AuthPrincipal = Depends(get_principal)) -> int:
    """The caller's tenant_id, taken from the validated JWT (``tid`` claim).

    Tenant users always get their own tenant. The Safe-Fare Admin has no ``tid`` and must send X-Tenant-Id
    (see app/core/security.py). Use as ``tenant_id: int = Depends(get_tenant_id)``.
    """
    return principal.tenant_id
