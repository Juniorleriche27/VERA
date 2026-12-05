"""Universal tabular ingestion for VERA V1: CSV (FR/EN), Excel (.xlsx), and Google Sheets.

Handles real-world messy business spreadsheets safely without silently distorting data:
- CSV auto-encoding (UTF-8-BOM, UTF-8, CP1252, Latin-1) and delimiter detection (',' ';' '\t')
- Excel (.xlsx) smart header-row detection (skips top banner/title rows cleanly)
- Column header cleanup (line breaks, blank headers, duplicate column deduplication)
- Content-based date detection (ISO, DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY, French month names)
- Numeric coercion (FCFA/EUR/USD/MAD/XOF, non-breaking spaces, EU decimals, accounting negatives)
- Safe link-shared Google Sheets import (strict docs.google.com allowlist against SSRF)
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from io import BytesIO, StringIO
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pandas as pd

from backend.data_preparation import DatasetPreparationError, prepare_dataset


class IngestionError(ValueError):
    """Base error raised when an uploaded or linked dataset cannot be ingested."""


class UnsupportedFormatError(IngestionError):
    """Raised when the file extension or media type is unsupported (HTTP 415)."""


class RemoteSourceError(IngestionError):
    """Raised when a Google Sheet cannot be fetched or is not shared in read-only mode."""


_TEMPORAL_EXACT = frozenset({"date", "datetime", "timestamp", "time"})
_TEMPORAL_HINTS = (
    "date",
    "jour",
    "mois",
    "semaine",
    "periode",
    "période",
    "created_at",
    "updated_at",
    "ordered_at",
    "timestamp",
    "horodatage",
)
_CURRENCY_RE = re.compile(
    r"(?:fcfa|xof|xaf|cfa|eur|usd|mad|dh|tnd|gnf|€|\$|£)",
    re.IGNORECASE,
)
_SPACES_RE = re.compile(r"[\s\u00a0\u202f]+")
_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]+)")
_DATE_LIKE_RE = re.compile(
    r"^(?:\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2}|\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_FR_MONTHS = (
    (r"janv\.?|janvier", "01"),
    (r"f[eé]vr\.?|f[eé]vrier", "02"),
    (r"mars", "03"),
    (r"avr\.?|avril", "04"),
    (r"mai", "05"),
    (r"juin", "06"),
    (r"juil\.?|juillet", "07"),
    (r"ao[uû]t", "08"),
    (r"sept\.?|septembre", "09"),
    (r"oct\.?|octobre", "10"),
    (r"nov\.?|novembre", "11"),
    (r"d[eé]c\.?|d[eé]cembre", "12"),
)
_FR_DATE_RE = re.compile(
    r"^(\d{1,2})\s+([a-zA-Zéèêëàâîïôöùûç\.]+)\s+(\d{4})$"
)
_THOUSANDS_DOT_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$")
_THOUSANDS_COMMA_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+$")


@dataclass(frozen=True, slots=True)
class IngestedDataset:
    frame: pd.DataFrame
    filename: str
    source_type: str  # "csv" | "xlsx" | "google_sheets" | "demo"
    source_url: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    sheet_name: str | None = None


def _decode_csv_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IngestionError(
        "Impossible de décoder ce fichier CSV. Enregistrez-le en UTF-8 puis réessayez."
    )


def _detect_delimiter(sample_text: str) -> str:
    lines = [line for line in sample_text.splitlines()[:15] if line.strip()]
    if not lines:
        return ","
    header = lines[0]
    counts = {sep: header.count(sep) for sep in (",", ";", "\t")}
    best_sep = max(counts, key=lambda sep: counts[sep])
    if counts[best_sep] > 0:
        if len(lines) >= 2:
            consistent = [
                sep
                for sep in (",", ";", "\t")
                if counts[sep] > 0 and all(line.count(sep) == counts[sep] for line in lines[1:5])
            ]
            if consistent:
                return max(consistent, key=lambda sep: counts[sep])
        return best_sep
    try:
        dialect = csv.Sniffer().sniff("\n".join(lines[:5]), delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        return ","


def _detect_excel_header_row(raw_sheet: pd.DataFrame) -> int:
    """Detect the real table header row when an Excel file starts with title/banner rows."""
    max_scan = min(15, len(raw_sheet))
    if max_scan <= 1:
        return 0

    best_row = 0
    best_score = -1.0
    for idx in range(max_scan):
        row = raw_sheet.iloc[idx]
        non_null = [v for v in row.tolist() if pd.notna(v) and str(v).strip() != ""]
        if len(non_null) < 2:
            continue
        # Header rows are mostly non-numeric text labels and distinct
        text_count = sum(
            1
            for v in non_null
            if isinstance(v, str) and _try_parse_numeric_string(v) is None
        )
        unique_ratio = len({str(v).strip().casefold() for v in non_null}) / len(non_null)
        # Check that at least one following row also has >= 2 populated cells
        has_data_below = False
        if idx + 1 < len(raw_sheet):
            below = raw_sheet.iloc[idx + 1]
            below_non_null = sum(
                1 for v in below.tolist() if pd.notna(v) and str(v).strip() != ""
            )
            has_data_below = below_non_null >= max(2, len(non_null) // 2)
        score = len(non_null) * 2.0 + text_count * 1.5 + unique_ratio * 2.0 + (3.0 if has_data_below else 0.0)
        # Small preference for earlier rows when scores tie
        score -= idx * 0.05
        if score > best_score:
            best_score = score
            best_row = idx
    return best_row


def _clean_and_deduplicate_columns(frame: pd.DataFrame, warnings: list[str]) -> pd.DataFrame:
    result = frame.copy()
    result = result.dropna(how="all")

    # Drop columns that are both unnamed/blank and completely empty
    keep_indices: list[int] = []
    for idx, col in enumerate(result.columns):
        label = re.sub(r"\s+", " ", str(col)).strip() if pd.notna(col) else ""
        is_unnamed = not label or label.lower().startswith("unnamed:")
        if is_unnamed and result.iloc[:, idx].isna().all():
            continue
        keep_indices.append(idx)
    if keep_indices:
        result = result.iloc[:, keep_indices]

    # Normalize & deduplicate remaining headers
    new_names: list[str] = []
    seen: dict[str, int] = {}
    blank_counter = 1
    deduped = False

    for col in result.columns:
        raw_label = "" if pd.isna(col) else re.sub(r"\s+", " ", str(col)).strip()
        if not raw_label or raw_label.lower().startswith("unnamed:"):
            base = f"colonne_{blank_counter}"
            blank_counter += 1
        else:
            base = raw_label

        key = base.casefold()
        if key not in seen:
            seen[key] = 1
            new_names.append(base)
        else:
            seen[key] += 1
            new_names.append(f"{base}_{seen[key]}")
            deduped = True

    if deduped:
        warnings.append(
            "Des colonnes portant le même nom ont été renommées automatiquement pour éviter toute ambiguïté."
        )
    result.columns = new_names
    return result.reset_index(drop=True)


def _try_parse_numeric_string(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "n/a", "NA", "null", "None", "#N/A", "#DIV/0!"}:
        return None

    negative = False
    if text.startswith("(") and text.endswith(")") and len(text) > 2:
        negative = True
        text = text[1:-1].strip()

    cleaned = _CURRENCY_RE.sub("", text)
    cleaned = cleaned.replace("%", "").strip()
    cleaned = _SPACES_RE.sub("", cleaned)
    if not cleaned:
        return None

    if _THOUSANDS_DOT_RE.match(cleaned):
        cleaned = cleaned.replace(".", "")
    elif _THOUSANDS_COMMA_RE.match(cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2, 3) and parts[0].lstrip("+-").isdigit():
            if len(parts[1]) == 3 and 1 <= len(parts[0].lstrip("+-")) <= 3:
                cleaned = cleaned.replace(",", "")
            else:
                cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")

    try:
        number = float(cleaned)
    except ValueError:
        return None
    if not pd.notna(number):
        return None
    return -abs(number) if negative else number


def _coerce_numeric_columns(frame: pd.DataFrame, warnings: list[str]) -> pd.DataFrame:
    result = frame.copy()
    for col in result.columns:
        series = result[col]
        if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_datetime64_any_dtype(series):
            continue
        if pd.api.types.is_bool_dtype(series):
            continue
        non_null = series.dropna()
        if non_null.empty:
            continue
        sample_str = non_null.astype(str).head(25)
        if sample_str.str.contains(r"\d{2,4}[-/]\d{1,2}[-/]\d{2,4}", regex=True).mean() >= 0.5:
            continue
        parsed = non_null.map(_try_parse_numeric_string)
        success_rate = float(parsed.notna().mean())
        if success_rate >= 0.9:
            coerced = series.map(_try_parse_numeric_string)
            result[col] = pd.to_numeric(coerced, errors="coerce")
            if success_rate < 1.0:
                warnings.append(
                    f"Colonne '{col}' convertie en nombre ({int((1 - success_rate) * len(non_null))} valeur(s) non numérique(s) ignorée(s))."
                )
    return result


def _normalize_french_date_text(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    s = re.sub(r"\s+", " ", value.strip())
    match = _FR_DATE_RE.match(s)
    if not match:
        return s
    day, month_raw, year = match.groups()
    month_low = month_raw.lower()
    for pattern, month_num in _FR_MONTHS:
        if re.fullmatch(pattern, month_low):
            return f"{year}-{month_num}-{int(day):02d}"
    return s


def _looks_like_date_series(series: pd.Series) -> bool:
    non_null = series.dropna()
    if non_null.empty:
        return False
    sample = non_null.astype(str).str.strip().head(30)
    normalized = sample.map(_normalize_french_date_text)
    matches = normalized.map(lambda s: bool(_DATE_LIKE_RE.match(str(s))))
    return float(matches.mean()) >= 0.9


def _try_parse_flexible_dates(series: pd.Series) -> pd.Series | None:
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
        return None
    non_null = series.dropna()
    if non_null.empty:
        return None

    normalized = series.map(lambda v: _normalize_french_date_text(v) if pd.notna(v) else v)

    # ISO8601 first
    iso = pd.to_datetime(normalized, errors="coerce", format="ISO8601")
    if iso.notna().sum() == non_null.shape[0] and pd.api.types.is_datetime64_any_dtype(iso):
        return iso

    # Common European / French / international explicit formats
    for fmt in (
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%Y/%m/%d",
        "%Y.%m.%d",
        "%m/%d/%Y",
    ):
        parsed = pd.to_datetime(normalized, errors="coerce", format=fmt)
        if parsed.notna().sum() == non_null.shape[0] and pd.api.types.is_datetime64_any_dtype(parsed):
            return parsed

    # Mixed dayfirst fallback when >= 95% parse cleanly
    mixed = pd.to_datetime(normalized, errors="coerce", dayfirst=True, format="mixed")
    if pd.api.types.is_datetime64_any_dtype(mixed):
        ratio = float(mixed.notna().sum()) / float(len(non_null))
        if ratio >= 0.95:
            return mixed
    return None


def _coerce_temporal_columns(frame: pd.DataFrame, warnings: list[str]) -> pd.DataFrame:
    result = frame.copy()
    for col in result.columns:
        if pd.api.types.is_datetime64_any_dtype(result[col]):
            continue
        low = str(col).strip().casefold()
        is_exact = low in _TEMPORAL_EXACT
        looks_named_temporal = is_exact or any(hint in low for hint in _TEMPORAL_HINTS)

        # Preserve strict rejection if an exact temporal column is pure numeric
        if is_exact and pd.api.types.is_numeric_dtype(result[col]):
            continue

        if not looks_named_temporal and not _looks_like_date_series(result[col]):
            continue

        parsed = _try_parse_flexible_dates(result[col])
        if parsed is not None:
            invalid_count = int((result[col].notna() & parsed.isna()).sum())
            if invalid_count > 0 and is_exact:
                # Let prepare_dataset raise the exact strict error for invalid explicit dates
                continue
            result[col] = parsed
            if not looks_named_temporal:
                warnings.append(f"Colonne '{col}' détectée automatiquement comme colonne de date.")
            elif invalid_count > 0:
                warnings.append(
                    f"Colonne date '{col}' : {invalid_count} date(s) invalide(s) laissée(s) vide(s)."
                )
    return result


def _finalize_frame(
    frame: pd.DataFrame,
    *,
    filename: str,
    source_type: str,
    source_url: str | None = None,
    sheet_name: str | None = None,
    initial_warnings: list[str] | None = None,
) -> IngestedDataset:
    warnings: list[str] = list(initial_warnings or [])
    cleaned = _clean_and_deduplicate_columns(frame, warnings)
    if cleaned.empty or len(cleaned.columns) == 0:
        raise IngestionError("Dataset must contain at least one row and one column.")
    cleaned = _coerce_temporal_columns(cleaned, warnings)
    cleaned = _coerce_numeric_columns(cleaned, warnings)
    try:
        prepared = prepare_dataset(cleaned)
    except DatasetPreparationError as exc:
        raise IngestionError(str(exc)) from exc
    return IngestedDataset(
        frame=prepared.frame,
        filename=filename,
        source_type=source_type,
        source_url=source_url,
        warnings=tuple(warnings),
        sheet_name=sheet_name,
    )


def parse_tabular_upload(filename: str, raw: bytes) -> IngestedDataset:
    """Parse an uploaded CSV or Excel (.xlsx) dataset with FR/EN real-world tolerance."""
    clean_name = (filename or "dataset.csv").strip() or "dataset.csv"
    lower = clean_name.lower()

    if not (lower.endswith(".csv") or lower.endswith(".xlsx")):
        raise UnsupportedFormatError(
            "Format non pris en charge. Importez un fichier CSV (.csv) ou Excel (.xlsx)."
        )
    if not raw:
        raise IngestionError("Uploaded dataset is empty.")

    if lower.endswith(".xlsx"):
        warnings: list[str] = []
        try:
            excel = pd.ExcelFile(BytesIO(raw), engine="openpyxl")
            chosen_sheet: str | None = None
            frame: pd.DataFrame | None = None
            for sheet in excel.sheet_names:
                raw_sheet = pd.read_excel(excel, sheet_name=sheet, header=None)
                if raw_sheet.dropna(how="all").empty:
                    continue
                header_row = _detect_excel_header_row(raw_sheet)
                candidate = pd.read_excel(excel, sheet_name=sheet, header=header_row)
                if not candidate.dropna(how="all").empty and len(candidate.columns) > 0:
                    chosen_sheet = str(sheet)
                    frame = candidate
                    if header_row > 0:
                        warnings.append(
                            f"En-tête détecté automatiquement à la ligne {header_row + 1} ({header_row} ligne(s) d'en-tête ignorée(s))."
                        )
                    break
            if frame is None:
                raise IngestionError("Le fichier Excel ne contient aucune feuille avec des données.")
        except IngestionError:
            raise
        except Exception as exc:
            raise IngestionError(
                "Impossible de lire ce fichier Excel (.xlsx). Vérifiez qu'il n'est pas protégé par mot de passe ou corrompu."
            ) from exc
        return _finalize_frame(
            frame,
            filename=clean_name,
            source_type="xlsx",
            sheet_name=chosen_sheet,
            initial_warnings=warnings,
        )

    # CSV path
    if b"\x00" in raw:
        raise IngestionError(
            "Could not parse CSV dataset. Binary or corrupted file content detected."
        )
    text = _decode_csv_bytes(raw)
    delimiter = _detect_delimiter(text)
    try:
        frame = pd.read_csv(StringIO(text), sep=delimiter)
    except Exception as exc:
        raise IngestionError(
            "Could not parse CSV dataset. Check its encoding and CSV structure."
        ) from exc

    return _finalize_frame(
        frame,
        filename=clean_name,
        source_type="csv",
    )


def extract_google_sheet_export_url(url: str) -> tuple[str, str]:
    """Validate a Google Sheets URL and return (sheet_id, csv_export_url)."""
    if not isinstance(url, str) or not url.strip():
        raise RemoteSourceError("Veuillez coller un lien Google Sheets valide.")
    raw = url.strip()
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != "docs.google.com":
        raise RemoteSourceError(
            "Seuls les liens Google Sheets (docs.google.com/spreadsheets/...) sont acceptés."
        )
    match = _SHEET_ID_RE.search(parsed.path)
    if not match:
        raise RemoteSourceError(
            "Lien Google Sheets invalide : identifiant de feuille introuvable."
        )
    sheet_id = match.group(1)

    gid: str | None = None
    query = parse_qs(parsed.query)
    if "gid" in query and query["gid"]:
        gid = query["gid"][0]
    elif parsed.fragment:
        frag_match = re.search(r"gid=(\d+)", parsed.fragment)
        if frag_match:
            gid = frag_match.group(1)

    export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    if gid and gid.isdigit():
        export_url += f"&gid={gid}"
    return sheet_id, export_url


def fetch_google_sheet(
    url: str,
    *,
    max_bytes: int,
    timeout: float = 15.0,
    http_client: Any | None = None,
) -> IngestedDataset:
    """Download a public/link-shared Google Sheet as CSV and ingest it safely."""
    sheet_id, export_url = extract_google_sheet_export_url(url)

    try:
        if http_client is not None:
            response = http_client.get(export_url, follow_redirects=True, timeout=timeout)
        else:
            with httpx.Client(follow_redirects=True, timeout=timeout) as client:
                response = client.get(export_url)
    except Exception as exc:
        raise RemoteSourceError(
            "Impossible de joindre Google Sheets pour le moment. Vérifiez votre connexion et réessayez."
        ) from exc

    if response.status_code in {401, 403}:
        raise RemoteSourceError(
            "Ce Google Sheet n'est pas accessible en lecture. Partagez-le en mode « Tous les utilisateurs disposant du lien — Lecteur » puis réessayez."
        )
    if response.status_code == 404:
        raise RemoteSourceError("Google Sheet introuvable. Vérifiez le lien.")
    if response.status_code >= 400:
        raise RemoteSourceError(
            f"Google Sheets a renvoyé une erreur ({response.status_code}). Vérifiez le partage du fichier."
        )

    content_type = str(response.headers.get("content-type", "")).lower()
    raw = response.content
    if len(raw) > max_bytes:
        raise IngestionError(
            f"Uploaded dataset exceeds the configured maximum size of {max_bytes} bytes."
        )
    if "text/html" in content_type or raw.lstrip()[:20].lower().startswith((b"<!doctype html", b"<html")):
        raise RemoteSourceError(
            "Ce Google Sheet demande une connexion Google. Activez le partage « Tous les utilisateurs disposant du lien — Lecteur »."
        )

    ingested = parse_tabular_upload(f"google-sheet-{sheet_id[:8]}.csv", raw)
    return IngestedDataset(
        frame=ingested.frame,
        filename=ingested.filename,
        source_type="google_sheets",
        source_url=url.strip(),
        warnings=ingested.warnings,
    )
