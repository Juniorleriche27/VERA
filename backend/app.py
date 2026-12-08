from __future__ import annotations

from pathlib import Path
import json
from typing import Any, Callable, Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
import pandas as pd
from pydantic import BaseModel, Field

from agent.analytics_executor import AnalyticsToolExecutor
from agent.knowlia_planner import KnowliaClient, KnowliaNarrator, KnowliaPlanner
from agent.local_planner import LocalIntentPlanner
from agent.meta_planner import MetaModelConfigurationError, MetaModelError, MetaModelPlanner
from agent.pipeline import PipelineError
from agent.preprocessing_agent import PreprocessingAgent
from agent.preprocessing_advanced import benchmark_imputation_methods, reconcile_sources
from agent.preprocessing_revenue import compute_granularity_summary, evaluate_coherence_rule
from backend.analysis import _brief_payload, run_analysis
from backend.config import AppSettings, get_settings
from backend.identity import KoryxaIdentityVerifier
from backend.ingestion import (
    IngestionError,
    RemoteSourceError,
    UnsupportedFormatError,
    fetch_google_sheet,
    parse_tabular_upload,
)
from backend.overview import build_dataset_overview, build_dataset_preview
from backend.storage import VeraStore
from backend.streaming import analysis_stream
from backend.studio import StudioExecutionError, get_studio_catalog, run_studio_tool


_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEMO_CATALOG: dict[str, dict[str, str]] = {
    "whatsapp_tiktok": {
        "key": "whatsapp_tiktok",
        "title": "Boutique WhatsApp & TikTok (60 jours)",
        "description": "Ventes quotidiennes, coûts, budget pub et bénéfices sur 3 canaux (WhatsApp, TikTok, Boutique) avec promo et pics.",
        "filename": "vera_whatsapp_tiktok_demo.csv",
        "path": str(_REPO_ROOT / "demo" / "vera_whatsapp_tiktok_demo.csv"),
    },
    "sales_campaign": {
        "key": "sales_campaign",
        "title": "Campagne Marketing & Ventes (Régions)",
        "description": "Données de ventes multi-régions avec série de contrôle pour analyser tendance, rupture et impact causal.",
        "filename": "vera_sales_campaign_demo.csv",
        "path": str(_REPO_ROOT / "demo" / "vera_sales_campaign_demo.csv"),
    },
}


class AnalysisRequest(BaseModel):
    dataset_id: str = Field(min_length=1)
    question: str = Field(min_length=1)


class GoogleSheetImportRequest(BaseModel):
    url: str = Field(min_length=10)
    name: str | None = None


class SwitchExcelSheetRequest(BaseModel):
    sheet_name: str = Field(min_length=1)


class UpdateColumnRolesRequest(BaseModel):
    roles: dict[str, Literal["measure", "time", "dimension", "ignore"]] = Field(default_factory=dict)


class PreprocessingActionItem(BaseModel):
    column: str | None = None
    method: str = Field(min_length=1)
    rule: dict[str, Any] | None = None


class ApplyPreprocessingRequest(BaseModel):
    actions: list[PreprocessingActionItem] = Field(default_factory=list)
    granularity_config: dict[str, Any] | None = None
    coherence_rule: dict[str, Any] | None = None
    rule_versions_used: list[dict[str, Any]] = Field(default_factory=list)
    expected_preview_token: str | None = None


class GranularityCheckRequest(BaseModel):
    granularity: str = "invoice_line"
    amount_column: str = Field(min_length=1)
    amount_scope: Literal["invoice_total", "line_item"] = "line_item"
    document_key: str | None = None
    unit: str = ""
    tolerance: float = 1e-6


class CoherenceCheckRequest(BaseModel):
    qty_col: str = Field(min_length=1)
    unit_price_col: str = Field(min_length=1)
    discount_col: str | None = None
    discount_unit: Literal["amount", "percent", "ratio"] = "amount"
    net_col: str = Field(min_length=1)
    tolerance: float = 0.01
    unit: str = ""


class ImputationBenchmarkRequest(BaseModel):
    target_col: str = Field(min_length=1)
    group_col: str | None = None
    seed: int = 42
    mask_fraction: float = 0.2
    forecast_mode: bool = False
    unit: str | None = None


class ReconcileSourcesRequest(BaseModel):
    left_dataset_id: str = Field(min_length=1)
    right_dataset_id: str = Field(min_length=1)
    left_mapping: dict[str, str | None] = Field(default_factory=dict)
    right_mapping: dict[str, str | None] = Field(default_factory=dict)
    date_tolerance_days: int = 3
    amount_tolerance: float = 0.0
    unit: str = ""


class WorkspaceRuleSaveRequest(BaseModel):
    rule_id: str | None = None
    file_type: str = "general"
    name: str = Field(min_length=1)
    rule_type: Literal["granularity", "coherence", "column_roles", "composite_key", "reconciliation"]
    config: dict[str, Any] = Field(default_factory=dict)
    change_note: str = ""
    active: bool = True


class WorkspaceRuleStatusRequest(BaseModel):
    active: bool


class StudioRunRequest(BaseModel):
    tool: str = Field(min_length=1)
    bindings: dict[str, Any] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)


def _safe_dataset_profile(frame: pd.DataFrame) -> dict[str, Any]:
    columns: list[dict[str, Any]] = []
    row_count = int(len(frame))

    for name in frame.columns:
        series = frame[name]
        if pd.api.types.is_bool_dtype(series):
            role = "dimension"
        elif pd.api.types.is_numeric_dtype(series):
            role = "measure"
        elif pd.api.types.is_datetime64_any_dtype(series):
            role = "time"
        else:
            role = "dimension"

        missing_count = int(series.isna().sum())
        columns.append(
            {
                "name": str(name),
                "dtype": str(series.dtype),
                "role": role,
                "missing_count": missing_count,
                "missing_rate": (missing_count / row_count) if row_count else 0.0,
                "unique_count": int(series.nunique(dropna=True)),
            }
        )
        if role == "time" and series.notna().any():
            columns[-1]["min_timestamp"] = series.min().isoformat()
            columns[-1]["max_timestamp"] = series.max().isoformat()

    return {
        "row_count": row_count,
        "column_count": int(len(frame.columns)),
        "columns": columns,
    }


def _default_planner_factory(config: AppSettings) -> Callable[[], Any]:
    mode = config.planner_provider
    if mode == "knowlia" or (mode == "auto" and config.knowlia_api_key):
        def _knowlia_factory() -> Any:
            return KnowliaPlanner(
                base_url=config.knowlia_base_url,
                api_key=config.knowlia_api_key,
                tenant_id=config.knowlia_tenant_id,
                model=config.knowlia_model or None,
            )
        return _knowlia_factory
    return MetaModelPlanner


def create_app(
    planner_factory: Callable[[], Any] | None = None,
    settings: AppSettings | None = None,
) -> FastAPI:
    config = settings or get_settings()
    app = FastAPI(
        title=config.app_name,
        version=config.app_version,
        description="VERA V1 — Verifiable Data Analysis Platform",
    )

    if config.cors_origins or config.cors_origin_regex:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.cors_origins),
            allow_origin_regex=config.cors_origin_regex or None,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    store = VeraStore(db_path=config.database_path, data_dir=config.datasets_dir)
    identity_verifier = KoryxaIdentityVerifier(config)
    knowlia_client = KnowliaClient(
        base_url=config.knowlia_base_url,
        api_key=config.knowlia_api_key,
        tenant_id=config.knowlia_tenant_id,
        model=config.knowlia_model or None,
    )
    narrator = KnowliaNarrator(knowlia_client) if planner_factory is None else None

    app.state.settings = config
    app.state.store = store
    app.state.datasets = {}
    app.state.analyses = {}
    app.state.planner_factory = planner_factory or _default_planner_factory(config)
    app.state.identity_verifier = identity_verifier
    app.state.narrator = narrator

    def _get_dataset_record(dataset_id: str, owner_id: str | None = None) -> dict[str, Any]:
        record = app.state.datasets.get(dataset_id)
        if record is None:
            record = store.get_dataset(dataset_id)
            if record is not None:
                app.state.datasets[dataset_id] = record
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Dataset not found.",
            )
        if (
            owner_id is not None
            and not record.get("is_demo", False)
            and record.get("owner_id") not in {None, "guest_demo", owner_id}
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Vous n'avez pas accès à ce jeu de données.",
            )
        return record

    def _store_ingested(
        *,
        owner_id: str,
        filename: str,
        frame: pd.DataFrame,
        source_type: str,
        source_url: str | None = None,
        is_demo: bool = False,
        warnings: tuple[str, ...] | list[str] = (),
        sheet_name: str | None = None,
        sheets: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
        raw_bytes: bytes | None = None,
        dataset_id: str | None = None,
    ) -> dict[str, Any]:
        did = dataset_id or uuid4().hex
        profile = _safe_dataset_profile(frame)
        record = store.save_dataset(
            dataset_id=did,
            owner_id=owner_id,
            filename=filename,
            source_type=source_type,
            source_url=source_url,
            is_demo=is_demo,
            frame=frame,
            profile=profile,
            warnings=warnings,
            sheet_name=sheet_name,
            sheets=sheets,
            raw_bytes=raw_bytes,
        )
        app.state.datasets[did] = record
        return record

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "vera-api"}

    @app.get("/v1/status")
    def v1_status() -> dict[str, Any]:
        executor = AnalyticsToolExecutor()
        active_provider = (
            "knowlia"
            if (config.planner_provider == "knowlia" or (config.planner_provider == "auto" and config.knowlia_api_key))
            else "meta_model_api"
        )
        return {
            "status": "ok",
            "version": config.app_version,
            "engine_tool_count": executor.tool_count,
            "planner_provider": active_provider,
            "knowlia_configured": bool(config.knowlia_api_key),
            "auth_mode": config.auth_mode,
            "demos": [
                {"key": item["key"], "title": item["title"], "description": item["description"]}
                for item in _DEMO_CATALOG.values()
            ],
        }

    @app.get("/v1/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        return ident.as_dict()

    @app.get("/v1/demos")
    def list_demos() -> dict[str, Any]:
        return {
            "demos": [
                {"key": item["key"], "title": item["title"], "description": item["description"]}
                for item in _DEMO_CATALOG.values()
            ]
        }

    @app.post("/v1/demos/{demo_key}/load", status_code=status.HTTP_201_CREATED)
    def load_demo(demo_key: str, request: Request) -> dict[str, Any]:
        meta = _DEMO_CATALOG.get(demo_key)
        if meta is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Démo introuvable.")
        ident = identity_verifier.resolve(request, require_auth=False)
        path = Path(meta["path"])
        if not path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fichier de démo introuvable.")
        ingested = parse_tabular_upload(meta["filename"], path.read_bytes())
        record = _store_ingested(
            owner_id=ident.user_id,
            filename=meta["filename"],
            frame=ingested.frame,
            source_type="demo",
            is_demo=True,
            warnings=ingested.warnings,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "is_demo": True,
            "profile": record["profile"],
            "warnings": record["warnings"],
        }

    @app.post("/datasets", status_code=status.HTTP_201_CREATED)
    async def upload_dataset(
        request: Request,
        file: UploadFile = File(...),
        sheet_name: str | None = Form(default=None),
        sheet: str | None = Query(default=None),
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        filename = file.filename or "dataset.csv"
        lower = filename.lower()
        if not (lower.endswith(".csv") or lower.endswith(".xlsx")):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Only CSV (.csv) and Excel (.xlsx) datasets are supported in VERA V1.",
            )

        raw = await file.read(config.max_upload_bytes + 1)
        if len(raw) > config.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    "Uploaded dataset exceeds the configured maximum size of "
                    f"{config.max_upload_bytes} bytes."
                ),
            )
        if not raw:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded dataset is empty.",
            )

        chosen_sheet_arg = (sheet_name or sheet or "").strip() or None
        try:
            ingested = parse_tabular_upload(filename, raw, sheet_name=chosen_sheet_arg)
        except UnsupportedFormatError as exc:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        except IngestionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        record = _store_ingested(
            owner_id=ident.user_id,
            filename=ingested.filename,
            frame=ingested.frame,
            source_type=ingested.source_type,
            warnings=ingested.warnings,
            sheet_name=ingested.sheet_name,
            sheets=ingested.sheets,
            raw_bytes=raw if ingested.source_type == "xlsx" else None,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "profile": record["profile"],
        }

    @app.post("/v1/datasets/upload", status_code=status.HTTP_201_CREATED)
    async def v1_upload_dataset(
        request: Request,
        file: UploadFile = File(...),
        sheet_name: str | None = Form(default=None),
        sheet: str | None = Query(default=None),
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        filename = file.filename or "dataset.csv"
        lower = filename.lower()
        if not (lower.endswith(".csv") or lower.endswith(".xlsx")):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Format non pris en charge. Importez un fichier CSV (.csv) ou Excel (.xlsx).",
            )

        raw = await file.read(config.max_upload_bytes + 1)
        if len(raw) > config.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    "Uploaded dataset exceeds the configured maximum size of "
                    f"{config.max_upload_bytes} bytes."
                ),
            )
        if not raw:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded dataset is empty.",
            )

        chosen_sheet_arg = (sheet_name or sheet or "").strip() or None
        try:
            ingested = parse_tabular_upload(filename, raw, sheet_name=chosen_sheet_arg)
        except UnsupportedFormatError as exc:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        except IngestionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        record = _store_ingested(
            owner_id=ident.user_id,
            filename=ingested.filename,
            frame=ingested.frame,
            source_type=ingested.source_type,
            warnings=ingested.warnings,
            sheet_name=ingested.sheet_name,
            sheets=ingested.sheets,
            raw_bytes=raw if ingested.source_type == "xlsx" else None,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "sheet_name": record["sheet_name"],
            "sheets": record["sheets"],
            "warnings": record["warnings"],
            "profile": record["profile"],
        }

    @app.post("/v1/datasets/{dataset_id}/sheet")
    def switch_excel_sheet(
        dataset_id: str,
        payload: SwitchExcelSheetRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        existing = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        if existing.get("source_type") != "xlsx":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Seuls les fichiers Excel (.xlsx) possèdent plusieurs onglets.",
            )
        raw_bytes = store.get_raw_bytes(dataset_id)
        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Le classeur Excel original n'est plus en cache. Réimportez le fichier pour changer d'onglet.",
            )
        try:
            ingested = parse_tabular_upload(
                existing["filename"],
                raw_bytes,
                sheet_name=payload.sheet_name,
            )
        except IngestionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        record = _store_ingested(
            dataset_id=dataset_id,
            owner_id=existing["owner_id"],
            filename=existing["filename"],
            frame=ingested.frame,
            source_type="xlsx",
            warnings=ingested.warnings,
            sheet_name=ingested.sheet_name,
            sheets=ingested.sheets,
            raw_bytes=raw_bytes,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "sheet_name": record["sheet_name"],
            "sheets": record["sheets"],
            "warnings": record["warnings"],
            "profile": record["profile"],
            "updated_at": record["updated_at"],
        }

    @app.post("/v1/datasets/google-sheets", status_code=status.HTTP_201_CREATED)
    def import_google_sheet(payload: GoogleSheetImportRequest, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        try:
            ingested = fetch_google_sheet(payload.url, max_bytes=config.max_upload_bytes)
        except RemoteSourceError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except IngestionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        display_name = (payload.name or "").strip() or ingested.filename
        record = _store_ingested(
            owner_id=ident.user_id,
            filename=display_name,
            frame=ingested.frame,
            source_type="google_sheets",
            source_url=ingested.source_url,
            warnings=ingested.warnings,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "source_url": record["source_url"],
            "profile": record["profile"],
            "warnings": record["warnings"],
        }

    @app.post("/v1/datasets/{dataset_id}/refresh")
    def refresh_google_sheet(dataset_id: str, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        existing = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        if existing.get("source_type") != "google_sheets" or not existing.get("source_url"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Seuls les jeux de données liés à Google Sheets peuvent être actualisés.",
            )
        try:
            ingested = fetch_google_sheet(existing["source_url"], max_bytes=config.max_upload_bytes)
        except (RemoteSourceError, IngestionError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        record = _store_ingested(
            dataset_id=dataset_id,
            owner_id=existing["owner_id"],
            filename=existing["filename"],
            frame=ingested.frame,
            source_type="google_sheets",
            source_url=existing["source_url"],
            warnings=ingested.warnings,
        )
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "source_url": record["source_url"],
            "profile": record["profile"],
            "warnings": record["warnings"],
            "updated_at": record["updated_at"],
        }

    @app.get("/v1/datasets")
    def list_datasets(request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        return {"datasets": store.list_datasets(ident.user_id)}

    @app.get("/v1/datasets/{dataset_id}")
    def get_dataset_metadata(dataset_id: str, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "source_url": record.get("source_url"),
            "is_demo": bool(record.get("is_demo", False)),
            "sheet_name": record.get("sheet_name"),
            "sheets": record.get("sheets") or [],
            "warnings": record.get("warnings") or [],
            "profile": record["profile"],
            "updated_at": record.get("updated_at"),
        }

    @app.delete("/v1/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        _get_dataset_record(dataset_id, owner_id=ident.user_id)
        app.state.datasets.pop(dataset_id, None)
        store.delete_dataset(dataset_id)
        return {"deleted": True, "dataset_id": dataset_id}

    @app.get("/v1/datasets/{dataset_id}/preview")
    def dataset_preview(
        dataset_id: str,
        request: Request,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=12, ge=1, le=200),
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        return build_dataset_preview(record["frame"], max_rows=limit, offset=offset)

    @app.get("/v1/datasets/{dataset_id}/csv")
    def dataset_csv(
        dataset_id: str,
        request: Request,
        filters: str | None = Query(default=None),
        time_column: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
    ) -> Response:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        frame = record["frame"]
        if filters:
            try:
                parsed = json.loads(filters)
                if isinstance(parsed, dict):
                    for col, val in parsed.items():
                        if col in frame.columns and val is not None and str(val).strip() != "":
                            frame = frame[frame[col].astype(str) == str(val).strip()]
            except json.JSONDecodeError:
                pass
        if (date_from or date_to) and not frame.empty:
            t_col = time_column if time_column in frame.columns else next(
                (c["name"] for c in record["profile"].get("columns", []) if c.get("role") == "time"),
                None,
            )
            if t_col and t_col in frame.columns:
                ts_s = pd.to_datetime(frame[t_col], errors="coerce")
                mask = ts_s.notna()
                if date_from:
                    try:
                        mask &= ts_s >= pd.Timestamp(date_from)
                    except Exception:
                        pass
                if date_to:
                    try:
                        mask &= ts_s <= pd.Timestamp(date_to)
                    except Exception:
                        pass
                frame = frame[mask]
        csv_text = frame.to_csv(index=False)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/datasets/{dataset_id}/overview")
    def dataset_overview(
        dataset_id: str,
        request: Request,
        metric_column: str | None = Query(default=None),
        time_column: str | None = Query(default=None),
        group_column: str | None = Query(default=None),
        granularity: str = Query(default="auto"),
        filters: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        parsed_filters: dict[str, Any] | None = None
        if filters:
            try:
                raw_f = json.loads(filters)
                if isinstance(raw_f, dict):
                    parsed_filters = raw_f
            except json.JSONDecodeError:
                parsed_filters = None
        ov = build_dataset_overview(
            record["frame"],
            record["profile"],
            metric_column=metric_column,
            time_column=time_column,
            group_column=group_column,
            granularity=granularity,
            filters=parsed_filters,
            date_from=date_from,
            date_to=date_to,
        )
        ov["dataset_meta"] = {
            "source_type": record.get("source_type"),
            "sheet_name": record.get("sheet_name"),
            "sheets": record.get("sheets") or [],
            "warnings": record.get("warnings") or [],
        }
        return ov

    @app.post("/v1/datasets/{dataset_id}/columns/roles")
    def update_column_roles(
        dataset_id: str,
        payload: UpdateColumnRolesRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        existing = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        frame = existing["frame"].copy(deep=True)
        from backend.ingestion import _try_parse_flexible_dates, _try_parse_numeric_string

        for col_name, target_role in payload.roles.items():
            if col_name not in frame.columns:
                continue
            if target_role == "measure" and not pd.api.types.is_numeric_dtype(frame[col_name]):
                coerced = frame[col_name].map(_try_parse_numeric_string)
                if coerced.notna().any():
                    frame[col_name] = pd.to_numeric(coerced, errors="coerce")
            elif target_role == "time" and not pd.api.types.is_datetime64_any_dtype(frame[col_name]):
                parsed = _try_parse_flexible_dates(frame[col_name])
                if parsed is not None:
                    frame[col_name] = parsed

        profile = _safe_dataset_profile(frame)
        for col_meta in profile["columns"]:
            override = payload.roles.get(col_meta["name"])
            if override in {"measure", "time", "dimension", "ignore"}:
                col_meta["role"] = override

        record = store.save_dataset(
            dataset_id=dataset_id,
            owner_id=existing["owner_id"],
            filename=existing["filename"],
            source_type=existing["source_type"],
            source_url=existing.get("source_url"),
            is_demo=bool(existing.get("is_demo", False)),
            frame=frame,
            profile=profile,
            warnings=existing.get("warnings") or (),
            sheet_name=existing.get("sheet_name"),
            sheets=existing.get("sheets") or (),
        )
        app.state.datasets[dataset_id] = record
        return {
            "dataset_id": record["dataset_id"],
            "filename": record["filename"],
            "source_type": record["source_type"],
            "sheet_name": record.get("sheet_name"),
            "sheets": record.get("sheets") or [],
            "warnings": record.get("warnings") or [],
            "profile": record["profile"],
            "updated_at": record["updated_at"],
        }

    @app.get("/v1/datasets/{dataset_id}/preprocessing/plan")
    def dataset_preprocessing_plan(
        dataset_id: str,
        request: Request,
        workspace_id: str | None = Query(default=None),
        file_type: str | None = Query(default=None),
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        ws_id = (workspace_id or ident.user_id or "default").strip()
        saved_rules = store.list_workspace_rules(workspace_id=ws_id, file_type=file_type, include_inactive=False)
        agent = PreprocessingAgent()
        plan = agent.diagnose(record["frame"], record["profile"], workspace_rules=saved_rules)
        plan["has_backup"] = store.has_raw_backup(dataset_id)
        plan["workspace_id"] = ws_id
        return plan

    @app.post("/v1/datasets/{dataset_id}/preprocessing/granularity")
    def check_dataset_granularity(
        dataset_id: str,
        payload: GranularityCheckRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        try:
            return compute_granularity_summary(
                record["frame"],
                granularity=payload.granularity,
                amount_column=payload.amount_column,
                amount_scope=payload.amount_scope,
                document_key=payload.document_key,
                unit=payload.unit,
                tolerance=payload.tolerance,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/v1/datasets/{dataset_id}/preprocessing/coherence")
    def check_dataset_coherence(
        dataset_id: str,
        payload: CoherenceCheckRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        try:
            return evaluate_coherence_rule(record["frame"], payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/v1/datasets/{dataset_id}/preprocessing/simulate")
    def simulate_dataset_preprocessing(
        dataset_id: str,
        payload: ApplyPreprocessingRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        agent = PreprocessingAgent()
        try:
            return agent.simulate(
                record["frame"],
                record["profile"],
                [a.model_dump() for a in payload.actions],
                granularity_config=payload.granularity_config,
                coherence_rule=payload.coherence_rule,
                rule_versions_used=payload.rule_versions_used,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/v1/datasets/{dataset_id}/preprocessing/benchmark")
    def benchmark_dataset_imputation(
        dataset_id: str,
        payload: ImputationBenchmarkRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        try:
            return benchmark_imputation_methods(
                record["frame"],
                record["profile"],
                target_col=payload.target_col,
                group_col=payload.group_col,
                seed=payload.seed,
                mask_fraction=payload.mask_fraction,
                forecast_mode=payload.forecast_mode,
                unit=payload.unit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/v1/reconcile")
    def reconcile_two_datasets(
        payload: ReconcileSourcesRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        left_rec = _get_dataset_record(payload.left_dataset_id, owner_id=ident.user_id)
        right_rec = _get_dataset_record(payload.right_dataset_id, owner_id=ident.user_id)
        try:
            return reconcile_sources(
                left_rec["frame"],
                right_rec["frame"],
                left_mapping=payload.left_mapping,
                right_mapping=payload.right_mapping,
                date_tolerance_days=payload.date_tolerance_days,
                amount_tolerance=payload.amount_tolerance,
                left_label=left_rec["filename"],
                right_label=right_rec["filename"],
                unit=payload.unit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.get("/v1/workspaces/{workspace_id}/rules")
    def list_rules_for_workspace(
        workspace_id: str,
        request: Request,
        file_type: str | None = Query(default=None),
        include_inactive: bool = Query(default=True),
    ) -> dict[str, Any]:
        identity_verifier.resolve(request, require_auth=False)
        items = store.list_workspace_rules(
            workspace_id=workspace_id,
            file_type=file_type,
            include_inactive=include_inactive,
        )
        return {"workspace_id": workspace_id, "rules": items}

    @app.post("/v1/workspaces/{workspace_id}/rules", status_code=status.HTTP_201_CREATED)
    def save_rule_for_workspace(
        workspace_id: str,
        payload: WorkspaceRuleSaveRequest,
        request: Request,
    ) -> dict[str, Any]:
        identity_verifier.resolve(request, require_auth=True)
        rule = store.save_workspace_rule(
            workspace_id=workspace_id,
            file_type=payload.file_type,
            name=payload.name,
            rule_type=payload.rule_type,
            config=payload.config,
            rule_id=payload.rule_id,
            change_note=payload.change_note,
            active=payload.active,
        )
        return {"rule": rule}

    @app.patch("/v1/workspaces/{workspace_id}/rules/{rule_id}")
    def update_rule_status_for_workspace(
        workspace_id: str,
        rule_id: str,
        payload: WorkspaceRuleStatusRequest,
        request: Request,
    ) -> dict[str, Any]:
        identity_verifier.resolve(request, require_auth=True)
        updated = store.set_workspace_rule_active(
            workspace_id=workspace_id,
            rule_id=rule_id,
            active=payload.active,
        )
        if updated is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Règle introuvable.")
        return {"rule": updated}

    @app.get("/v1/workspaces/{workspace_id}/rules/{rule_id}/history")
    def get_rule_history_for_workspace(
        workspace_id: str,
        rule_id: str,
        request: Request,
    ) -> dict[str, Any]:
        identity_verifier.resolve(request, require_auth=False)
        versions = store.get_workspace_rule_history(workspace_id=workspace_id, rule_id=rule_id)
        return {"workspace_id": workspace_id, "rule_id": rule_id, "versions": versions}

    @app.post("/v1/datasets/{dataset_id}/preprocessing/apply")
    def apply_dataset_preprocessing(
        dataset_id: str,
        payload: ApplyPreprocessingRequest,
        request: Request,
    ) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        existing = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        if not payload.actions:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Aucune action approuvée à exécuter.",
            )
        store.save_raw_backup_if_missing(dataset_id, existing["frame"], existing["profile"])
        agent = PreprocessingAgent()
        cleaned_frame, report = agent.apply(
            existing["frame"],
            existing["profile"],
            [a.model_dump() for a in payload.actions],
            granularity_config=payload.granularity_config,
            coherence_rule=payload.coherence_rule,
            rule_versions_used=payload.rule_versions_used,
            expected_preview_token=payload.expected_preview_token,
        )
        new_profile = _safe_dataset_profile(cleaned_frame)
        # Preserve any manual 'ignore' role overrides set by the analyst
        ignored = {
            c["name"]
            for c in existing["profile"].get("columns", ())
            if c.get("role") == "ignore"
        }
        for col_meta in new_profile["columns"]:
            if col_meta["name"] in ignored:
                col_meta["role"] = "ignore"

        record = store.save_dataset(
            dataset_id=dataset_id,
            owner_id=existing["owner_id"],
            filename=existing["filename"],
            source_type=existing["source_type"],
            source_url=existing.get("source_url"),
            is_demo=bool(existing.get("is_demo", False)),
            frame=cleaned_frame,
            profile=new_profile,
            warnings=existing.get("warnings") or (),
            sheet_name=existing.get("sheet_name"),
            sheets=existing.get("sheets") or (),
        )
        app.state.datasets[dataset_id] = record
        report["has_backup"] = store.has_raw_backup(dataset_id)
        return {
            "dataset": {
                "dataset_id": record["dataset_id"],
                "filename": record["filename"],
                "source_type": record["source_type"],
                "sheet_name": record.get("sheet_name"),
                "sheets": record.get("sheets") or [],
                "warnings": record.get("warnings") or [],
                "profile": record["profile"],
                "updated_at": record["updated_at"],
            },
            "report": report,
        }

    @app.post("/v1/datasets/{dataset_id}/preprocessing/restore")
    def restore_dataset_preprocessing(dataset_id: str, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=True)
        existing = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        restored = store.restore_raw_backup(dataset_id)
        if restored is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Aucune sauvegarde brute disponible pour ce jeu de données.",
            )
        raw_frame, raw_profile = restored
        profile = raw_profile if raw_profile.get("columns") else _safe_dataset_profile(raw_frame)
        record = store.save_dataset(
            dataset_id=dataset_id,
            owner_id=existing["owner_id"],
            filename=existing["filename"],
            source_type=existing["source_type"],
            source_url=existing.get("source_url"),
            is_demo=bool(existing.get("is_demo", False)),
            frame=raw_frame,
            profile=profile,
            warnings=existing.get("warnings") or (),
            sheet_name=existing.get("sheet_name"),
            sheets=existing.get("sheets") or (),
        )
        app.state.datasets[dataset_id] = record
        return {
            "restored": True,
            "dataset": {
                "dataset_id": record["dataset_id"],
                "filename": record["filename"],
                "source_type": record["source_type"],
                "sheet_name": record.get("sheet_name"),
                "sheets": record.get("sheets") or [],
                "warnings": record.get("warnings") or [],
                "profile": record["profile"],
                "updated_at": record["updated_at"],
            },
        }

    @app.get("/v1/studio/catalog")
    def studio_catalog() -> dict[str, Any]:
        return get_studio_catalog()

    @app.post("/v1/datasets/{dataset_id}/studio/run")
    def studio_run(dataset_id: str, payload: StudioRunRequest, request: Request) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        record = _get_dataset_record(dataset_id, owner_id=ident.user_id)
        try:
            return run_studio_tool(
                frame=record["frame"],
                tool=payload.tool,
                bindings=payload.bindings,
                parameters=payload.parameters,
            )
        except StudioExecutionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.get("/v1/analyses")
    def list_analyses(request: Request, dataset_id: str | None = Query(default=None)) -> dict[str, Any]:
        ident = identity_verifier.resolve(request, require_auth=False)
        return {"analyses": store.list_analyses(owner_id=ident.user_id, dataset_id=dataset_id)}

    def analysis_input(request: Request, payload: AnalysisRequest) -> tuple[dict[str, Any], str, str]:
        ident = identity_verifier.resolve(request, require_auth=False)
        dataset = _get_dataset_record(payload.dataset_id, owner_id=ident.user_id)
        if not dataset.get("is_demo", False) and not ident.authenticated and config.auth_mode in {"hybrid", "required"}:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Connectez-vous avec votre compte KORYXA pour analyser ce jeu de données.",
            )
        question = payload.question.strip()
        if not question:
            raise HTTPException(
                status_code=422,
                detail="Question must not be blank.",
            )
        return dataset, question, ident.user_id

    @app.post("/analyses", status_code=status.HTTP_201_CREATED)
    def create_analysis(payload: AnalysisRequest, request: Request) -> dict[str, Any]:
        dataset, question, owner_id = analysis_input(request, payload)
        try:
            return run_analysis(
                analysis_id=uuid4().hex,
                dataset_id=payload.dataset_id,
                question=question,
                dataset=dataset,
                planner_factory=app.state.planner_factory,
                analyses=app.state.analyses,
                narrator=app.state.narrator,
                store=store,
                owner_id=owner_id,
            )
        except MetaModelConfigurationError as exc:
            raise HTTPException(status_code=503, detail="Planning provider is not configured.") from exc
        except (MetaModelError, PipelineError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Planning provider could not produce a valid analysis plan. Please retry.",
            ) from exc

    @app.post("/analyses/stream")
    async def stream_analysis(payload: AnalysisRequest, request: Request) -> StreamingResponse:
        dataset, question, owner_id = analysis_input(request, payload)
        return StreamingResponse(
            analysis_stream(
                analysis_id=uuid4().hex,
                dataset_id=payload.dataset_id,
                question=question,
                dataset=dataset,
                planner_factory=app.state.planner_factory,
                analyses=app.state.analyses,
                narrator=app.state.narrator,
                store=store,
                owner_id=owner_id,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    def _v1_assistant_planner_factory() -> Any:
        if config.knowlia_api_key:
            return KnowliaPlanner(
                base_url=config.knowlia_base_url,
                api_key=config.knowlia_api_key,
                tenant_id=config.knowlia_tenant_id,
                model=config.knowlia_model or None,
            )
        return LocalIntentPlanner()

    @app.post("/v1/assistant/stream")
    async def v1_stream_assistant(payload: AnalysisRequest, request: Request) -> StreamingResponse:
        dataset, question, owner_id = analysis_input(request, payload)
        factory = (
            planner_factory
            if planner_factory is not None
            else _v1_assistant_planner_factory
        )
        return StreamingResponse(
            analysis_stream(
                analysis_id=uuid4().hex,
                dataset_id=payload.dataset_id,
                question=question,
                dataset=dataset,
                planner_factory=factory,
                analyses=app.state.analyses,
                narrator=app.state.narrator,
                store=store,
                owner_id=owner_id,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    @app.get("/analyses/{analysis_id}")
    def get_analysis(analysis_id: str) -> dict[str, Any]:
        analysis = app.state.analyses.get(analysis_id) or store.get_analysis(analysis_id)
        if analysis is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Analysis not found.",
            )
        return analysis

    return app


app = create_app()
