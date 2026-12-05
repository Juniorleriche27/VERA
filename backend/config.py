from __future__ import annotations

from dataclasses import dataclass
import os

from dotenv import load_dotenv

load_dotenv(override=False)


def _csv_env(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if value < 1:
        raise ValueError(f"{name} must be positive.")
    return value


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class AppSettings:
    app_name: str = "VERA API"
    app_version: str = "1.0.0"
    environment: str = "development"
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)
    cors_origin_regex: str = ""
    max_upload_bytes: int = 25 * 1024 * 1024
    # Persistence
    database_path: str = ":memory:"
    datasets_dir: str = "storage/datasets"
    # Planner / Knowlia
    planner_provider: str = "auto"  # "auto" | "knowlia" | "meta"
    knowlia_base_url: str = "https://knowlia.koryxa.fr"
    knowlia_api_key: str = ""
    knowlia_tenant_id: str = "vera"
    knowlia_model: str = ""
    # KORYXA Identity (Clerk + KORYXA Admin)
    auth_mode: str = "demo"  # "demo" | "hybrid" | "required"
    clerk_issuer: str = ""
    clerk_jwks_url: str = ""
    clerk_audience: str = ""
    clerk_authorized_parties: tuple[str, ...] = ()
    koryxa_admin_api_url: str = ""
    koryxa_identity_bridge_key: str = ""
    koryxa_project_slug: str = "vera"
    koryxa_admin_strict: bool = False

    @classmethod
    def from_env(cls) -> "AppSettings":
        default_db = ":memory:" if os.getenv("PYTEST_CURRENT_TEST") else "storage/vera.db"
        return cls(
            app_name=os.getenv("VERA_APP_NAME", "VERA API").strip() or "VERA API",
            app_version=os.getenv("VERA_APP_VERSION", "1.0.0").strip() or "1.0.0",
            environment=os.getenv("VERA_ENV", "development").strip() or "development",
            cors_origins=_csv_env("VERA_CORS_ORIGINS", "http://localhost:3000"),
            cors_origin_regex=os.getenv("VERA_CORS_ORIGIN_REGEX", "").strip(),
            max_upload_bytes=_positive_int_env(
                "VERA_MAX_UPLOAD_BYTES",
                25 * 1024 * 1024,
            ),
            database_path=os.getenv("VERA_DATABASE_PATH", default_db).strip() or default_db,
            datasets_dir=os.getenv("VERA_DATASETS_DIR", "storage/datasets").strip() or "storage/datasets",
            planner_provider=os.getenv("VERA_PLANNER_PROVIDER", "auto").strip().lower() or "auto",
            knowlia_base_url=os.getenv("KNOWLIA_BASE_URL", "https://knowlia.koryxa.fr").strip(),
            knowlia_api_key=os.getenv("KNOWLIA_API_KEY", "").strip(),
            knowlia_tenant_id=os.getenv("KNOWLIA_TENANT_ID", "vera").strip() or "vera",
            knowlia_model=os.getenv("KNOWLIA_MODEL", "").strip(),
            auth_mode=os.getenv("VERA_AUTH_MODE", "demo").strip().lower() or "demo",
            clerk_issuer=os.getenv("CLERK_ISSUER", "").strip(),
            clerk_jwks_url=os.getenv("CLERK_JWKS_URL", "").strip(),
            clerk_audience=os.getenv("CLERK_AUDIENCE", "").strip(),
            clerk_authorized_parties=_csv_env("CLERK_AUTHORIZED_PARTIES", ""),
            koryxa_admin_api_url=os.getenv("KORYXA_ADMIN_API_URL", "").strip(),
            koryxa_identity_bridge_key=os.getenv("KORYXA_IDENTITY_BRIDGE_KEY", "").strip(),
            koryxa_project_slug=os.getenv("KORYXA_PROJECT_SLUG", "vera").strip() or "vera",
            koryxa_admin_strict=_bool_env("KORYXA_ADMIN_STRICT", False),
        )


def get_settings() -> AppSettings:
    return AppSettings.from_env()
