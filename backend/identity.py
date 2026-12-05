"""KORYXA Identity integration (Clerk JWT + KORYXA Admin authorization check).

Conforms to KORYXA-IDENTITY-INTEGRATION-STANDARD.md:
- Never trusts a browser-supplied email header.
- Validates Clerk JWT signature (JWKS), expiration, issuer, and optional authorized party.
- Uses verified JWT `sub` (`clerk_user_id`) as the canonical user identity.
- Supports three modes:
  - 'demo': local development / automated tests without Clerk credentials.
  - 'hybrid': demo datasets remain freely testable; personal imports & history require KORYXA Identity.
  - 'required': every dataset/analysis endpoint requires a valid KORYXA Identity JWT.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status
import httpx
import jwt
from jwt import PyJWKClient

from backend.config import AppSettings


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    user_id: str
    authenticated: bool
    auth_mode: str
    role: str = "member"
    provider: str = "demo"

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "authenticated": self.authenticated,
            "auth_mode": self.auth_mode,
            "role": self.role,
            "provider": self.provider,
        }


class KoryxaIdentityVerifier:
    """Validates Clerk Production KORYXA JWTs and optional KORYXA Admin project access."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self._jwk_client: PyJWKClient | None = (
            PyJWKClient(settings.clerk_jwks_url)
            if settings.clerk_jwks_url
            else None
        )

    def _extract_bearer(self, request: Request) -> str | None:
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
            return token or None
        return None

    def _verify_clerk_jwt(self, token: str) -> dict[str, Any]:
        if self._jwk_client is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="KORYXA Identity JWKS is not configured on this server.",
            )
        try:
            signing_key = self._jwk_client.get_signing_key_from_jwt(token)
            options = {"verify_aud": bool(self.settings.clerk_audience)}
            kwargs: dict[str, Any] = {
                "algorithms": ["RS256"],
                "options": options,
            }
            if self.settings.clerk_issuer:
                kwargs["issuer"] = self.settings.clerk_issuer
            if self.settings.clerk_audience:
                kwargs["audience"] = self.settings.clerk_audience
            claims = jwt.decode(token, signing_key.key, **kwargs)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session KORYXA invalide ou expirée. Veuillez vous reconnecter.",
            ) from exc

        if self.settings.clerk_authorized_parties:
            azp = claims.get("azp")
            if azp and azp not in self.settings.clerk_authorized_parties:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Origine de session KORYXA non autorisée.",
                )
        sub = str(claims.get("sub") or "").strip()
        if not sub:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Identifiant KORYXA (sub) manquant dans le jeton.",
            )
        return claims

    def _check_admin_project_access(self, clerk_user_id: str) -> str:
        """Optional verification against KORYXA Admin API when bridge key is configured."""
        if not (self.settings.koryxa_admin_api_url and self.settings.koryxa_identity_bridge_key):
            return "member"
        url = (
            f"{self.settings.koryxa_admin_api_url.rstrip('/')}"
            f"/v1/identity/access/{self.settings.koryxa_project_slug}/{clerk_user_id}"
        )
        try:
            with httpx.Client(timeout=6.0) as client:
                response = client.get(
                    url,
                    headers={"X-Koryxa-Identity-Bridge-Key": self.settings.koryxa_identity_bridge_key},
                )
            if response.status_code == 403:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Accès à VERA suspendu ou non autorisé sur votre compte KORYXA.",
                )
            if response.status_code == 200:
                data = response.json()
                status_val = str(data.get("status") or "active").lower()
                if status_val in {"suspended", "revoked", "blocked"}:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Accès à VERA suspendu ou révoqué.",
                    )
                return str(data.get("role") or "member")
        except HTTPException:
            raise
        except Exception:
            # Fail closed only when strict admin check is enforced
            if self.settings.koryxa_admin_strict:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Impossible de vérifier vos droits auprès de KORYXA Admin.",
                )
        return "member"

    def resolve(self, request: Request, *, require_auth: bool = False) -> AuthenticatedIdentity:
        mode = self.settings.auth_mode
        token = self._extract_bearer(request)

        if token:
            claims = self._verify_clerk_jwt(token)
            clerk_user_id = str(claims["sub"]).strip()
            role = self._check_admin_project_access(clerk_user_id)
            return AuthenticatedIdentity(
                user_id=clerk_user_id,
                authenticated=True,
                auth_mode=mode,
                role=role,
                provider="koryxa_identity",
            )

        if mode == "required" or (mode == "hybrid" and require_auth):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Connectez-vous avec votre compte KORYXA pour importer vos propres données.",
            )

        return AuthenticatedIdentity(
            user_id="guest_demo",
            authenticated=False,
            auth_mode=mode,
            role="demo",
            provider="demo",
        )
