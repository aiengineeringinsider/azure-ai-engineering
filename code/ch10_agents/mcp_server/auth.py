"""Microsoft Entra ID bearer-token validation for the MCP server.

The server is an OAuth 2.0 *resource server*: it never issues tokens, it only
validates them. A token is accepted only if its signature verifies against the
tenant's published keys, it has not expired, its issuer is our tenant, and its
audience is this server's application ID URI (or client ID). App roles in the
``roles`` claim become MCP scopes, which the tools check before acting.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken

KeyResolver = Callable[[str], Any]   # token -> signing key


def entra_key_resolver(tenant_id: str) -> KeyResolver:
    """Resolve the signing key from the tenant's JWKS (cached by PyJWKClient)."""
    jwks = jwt.PyJWKClient(
        f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
        cache_keys=True, lifespan=3600)
    return lambda token: jwks.get_signing_key_from_jwt(token).key


class EntraTokenVerifier:
    """Implements the MCP SDK's TokenVerifier protocol."""

    def __init__(self, *, tenant_id: str, audiences: list[str], resolve_key: KeyResolver,
                 leeway: int = 60) -> None:
        self.issuers = [f"https://login.microsoftonline.com/{tenant_id}/v2.0",
                        f"https://sts.windows.net/{tenant_id}/"]          # v2 and v1 tokens
        self.audiences = audiences
        self.resolve_key = resolve_key
        self.leeway = leeway

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = jwt.decode(
                token, self.resolve_key(token), algorithms=["RS256"],
                audience=self.audiences, issuer=self.issuers, leeway=self.leeway,
                options={"require": ["exp", "iat", "aud", "iss", "oid"]})
        except Exception:   # any validation failure: the middleware returns 401
            return None
        return AccessToken(
            token=token,
            client_id=claims.get("azp") or claims.get("appid", ""),
            scopes=list(claims.get("roles", [])) + claims.get("scp", "").split(),
            expires_at=int(claims["exp"]),
            resource=claims["aud"] if isinstance(claims["aud"], str) else None,
            subject=claims["oid"],
            claims={k: claims.get(k) for k in ("iss", "tid", "oid", "name", "idtyp")},
        )

