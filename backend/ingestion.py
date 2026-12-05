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
import unicodedata
from typing import Any
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET
import zipfile

import httpx
import openpyxl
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

_SUMMARY_SHEET_HINTS = (
    "synthese",
    "summary",
    "dashboard",
    "tableau de bord",
    "sommaire",
    "accueil",
    "resume",
    "bilan",
    "kpi",
    "overview",
    "recap",
    "vue d'ensemble",
)
_DICTIONARY_SHEET_HINTS = (
    "dictionnaire",
    "dictionary",
    "lexique",
    "glossaire",
    "metadata",
    "metadonnees",
    "readme",
    "notice",
    "mode d'emploi",
    "instructions",
    "legende",
)
_TOTAL_ROW_LABELS = frozenset(
    {"total", "grand total", "sous-total", "sous total", "total general", "totaux", "somme"}
)


def _norm_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[\s_\-]+", " ", stripped.lower()).strip()


@dataclass(frozen=True, slots=True)
class ExcelSheetCandidate:
    name: str
    kind: str  # "data" | "summary" | "dictionary" | "empty"
    header_row: int
    row_count: int
    column_count: int
    merged_ranges_count: int
    disjoint_blocks: int
    block_nrows: int | None
    score: float

    def to_metadata(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "row_count": self.row_count,
            "column_count": self.column_count,
            "merged_ranges_count": self.merged_ranges_count,
            "disjoint_blocks": self.disjoint_blocks,
        }


@dataclass(frozen=True, slots=True)
class IngestedDataset:
    frame: pd.DataFrame
    filename: str
    source_type: str  # "csv" | "xlsx" | "google_sheets" | "demo"
    source_url: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    sheet_name: str | None = None
    sheets: tuple[dict[str, Any], ...] = field(default_factory=tuple)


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


def _is_non_empty_cell(value: Any) -> bool:
    return value is not None and not (isinstance(value, float) and pd.isna(value)) and str(value).strip() != ""


def _row_looks_like_header_cells(cells: list[Any]) -> bool:
    non_null = [v for v in cells if _is_non_empty_cell(v)]
    if len(non_null) < 2:
        return False
    text_count = sum(
        1 for v in non_null if isinstance(v, str) and _try_parse_numeric_string(v) is None
    )
    unique_ratio = len({str(v).strip().casefold() for v in non_null}) / len(non_null)
    return text_count == len(non_null) and unique_ratio >= 0.9


def _extract_xlsx_merged_ranges_by_sheet(raw: bytes, sheet_names: list[str]) -> dict[str, list[tuple[int, int, int, int]]]:
    """Extract (min_row, min_col, max_row, max_col) merged ranges directly from xlsx XML in <1ms."""
    result: dict[str, list[tuple[int, int, int, int]]] = {name: [] for name in sheet_names}
    try:
        from openpyxl.utils.cell import range_boundaries

        with zipfile.ZipFile(BytesIO(raw), "r") as zf:
            names_in_zip = set(zf.namelist())
            for idx, sname in enumerate(sheet_names, start=1):
                xml_path = f"xl/worksheets/sheet{idx}.xml"
                if xml_path not in names_in_zip:
                    continue
                xml_bytes = zf.read(xml_path)
                if b"mergeCell" not in xml_bytes:
                    continue
                for match in re.finditer(rb'<mergeCell\b[^>]*\bref="([A-Z0-9:]+)"', xml_bytes):
                    ref = match.group(1).decode("ascii", errors="ignore")
                    min_col, min_row, max_col, max_row = range_boundaries(ref)
                    result[sname].append((int(min_row), int(min_col), int(max_row), int(max_col)))
    except Exception:
        pass
    return result


def _inspect_excel_worksheet(
    ws: Any,
    sheet_name: str,
    xml_merged_ranges: list[tuple[int, int, int, int]] | None = None,
) -> ExcelSheetCandidate:
    """Inspect an openpyxl worksheet structure without loading 25k+ rows into pandas upfront."""
    max_row = int(ws.max_row or 0)
    max_col = int(ws.max_column or 0)
    if max_row == 0 or max_col == 0:
        return ExcelSheetCandidate(
            name=sheet_name,
            kind="empty",
            header_row=0,
            row_count=0,
            column_count=0,
            merged_ranges_count=0,
            disjoint_blocks=0,
            block_nrows=None,
            score=-1.0,
        )

    scan_limit = max_row if max_row <= 200 else 120
    sample_rows: list[list[Any]] = [
        list(r[: min(max_col, 80)])
        for r in ws.iter_rows(min_row=1, max_row=scan_limit, values_only=True)
    ]
    if not any(any(_is_non_empty_cell(v) for v in r) for r in sample_rows):
        return ExcelSheetCandidate(
            name=sheet_name,
            kind="empty",
            header_row=0,
            row_count=0,
            column_count=0,
            merged_ranges_count=0,
            disjoint_blocks=0,
            block_nrows=None,
            score=-1.0,
        )

    if xml_merged_ranges is not None:
        merged_tuples = xml_merged_ranges
    else:
        raw_ranges = list(ws.merged_cells.ranges) if getattr(ws, "merged_cells", None) else []
        merged_tuples = [
            (int(r.min_row), int(r.min_col), int(r.max_row), int(r.max_col))
            for r in raw_ranges
        ]
    merged_count = len(merged_tuples)

    # Identify KPI card rows where >= 2 separate horizontal merges appear on the same row
    kpi_merged_rows: set[int] = set()
    for r_idx_1 in range(1, min(30, scan_limit + 1)):
        horiz_on_row = [
            (min_r, min_c, max_r, max_c)
            for (min_r, min_c, max_r, max_c) in merged_tuples
            if min_r <= r_idx_1 <= max_r and max_c > min_c
        ]
        if len(horiz_on_row) >= 2:
            kpi_merged_rows.add(r_idx_1 - 1)

    # Detect best tabular header row in top 20 rows, skipping KPI-merged rows
    header_scan = min(20, len(sample_rows))
    best_row = 0
    best_header_score = -1.0
    for idx in range(header_scan):
        if idx in kpi_merged_rows:
            continue
        row = sample_rows[idx]
        populated_positions = [i for i, v in enumerate(row) if _is_non_empty_cell(v)]
        if len(populated_positions) < 2:
            continue
        non_null = [row[i] for i in populated_positions]
        span_len = populated_positions[-1] - populated_positions[0] + 1
        interior_holes = span_len - len(populated_positions)
        hole_ratio = interior_holes / max(1, span_len)

        text_count = sum(
            1
            for v in non_null
            if isinstance(v, str) and _try_parse_numeric_string(v) is None
        )
        unique_ratio = len({str(v).strip().casefold() for v in non_null}) / len(non_null)

        has_data_below = False
        if idx + 1 < len(sample_rows) and (idx + 1) not in kpi_merged_rows:
            below_non_null = sum(1 for v in sample_rows[idx + 1] if _is_non_empty_cell(v))
            has_data_below = below_non_null >= max(2, len(non_null) // 2)

        score = (
            len(non_null) * 2.0
            + text_count * 1.5
            + unique_ratio * 2.0
            + (3.0 if has_data_below else 0.0)
            - idx * 0.05
        )
        # Penalize sparse KPI-like rows that alternate label / blank / label / blank
        if hole_ratio > 0.30:
            score -= hole_ratio * 12.0

        if score > best_header_score:
            best_header_score = score
            best_row = idx

    header_cells = sample_rows[best_row] if best_row < len(sample_rows) else []
    header_non_null = [str(v).strip() for v in header_cells if _is_non_empty_cell(v)]
    col_count = max(len(header_non_null), 1)

    # Analyze contiguous table blocks after best_row
    blocks: list[tuple[int, int]] = []  # (start_idx, end_idx_exclusive)
    cur_start: int | None = None
    for idx in range(best_row + 1, len(sample_rows)):
        if idx in kpi_merged_rows:
            if cur_start is not None:
                blocks.append((cur_start, idx))
                cur_start = None
            continue
        if any(_is_non_empty_cell(v) for v in sample_rows[idx]):
            if cur_start is None:
                cur_start = idx
        else:
            if cur_start is not None:
                blocks.append((cur_start, idx))
                cur_start = None
    if cur_start is not None:
        blocks.append((cur_start, len(sample_rows)))

    # Distinguish true disjoint stacked tables (e.g. a second header row or Total before blank gap)
    disjoint_tables = 1 if blocks else 0
    block_nrows: int | None = None
    if len(blocks) >= 2:
        first_start, first_end = blocks[0]
        last_row_first = sample_rows[first_end - 1]
        first_non_empty_last = next(
            (_norm_ascii(str(v)) for v in last_row_first if _is_non_empty_cell(v)),
            "",
        )
        second_first_row = sample_rows[blocks[1][0]]
        if (
            first_non_empty_last in _TOTAL_ROW_LABELS
            or _row_looks_like_header_cells(second_first_row)
            or len(kpi_merged_rows) > 0
        ):
            disjoint_tables = len(blocks)
            block_nrows = first_end - (best_row + 1)

    if block_nrows is not None:
        est_rows = max(0, block_nrows)
        # Exclude trailing Total row from estimated clean rows
        last_in_block = sample_rows[best_row + block_nrows]
        first_lbl = next((_norm_ascii(str(v)) for v in last_in_block if _is_non_empty_cell(v)), "")
        if first_lbl in _TOTAL_ROW_LABELS and est_rows >= 2:
            est_rows -= 1
    elif max_row <= scan_limit:
        est_rows = sum(
            1
            for r in sample_rows[best_row + 1 :]
            if any(_is_non_empty_cell(v) for v in r)
        )
    else:
        est_rows = max(0, max_row - (best_row + 1))

    norm_name = _norm_ascii(sheet_name)
    norm_headers = {_norm_ascii(h) for h in header_non_null}

    is_dict_headers = (
        len(norm_headers & {"colonne", "column", "champ", "field", "variable"}) >= 1
        and len(norm_headers & {"description", "definition", "signification", "type", "type attendu"}) >= 1
        and est_rows <= 250
    )
    is_dict = any(h in norm_name for h in _DICTIONARY_SHEET_HINTS) or is_dict_headers

    has_summary_structure = (
        len(kpi_merged_rows) >= 1
        or disjoint_tables >= 2
        or (merged_count >= 4 and est_rows <= 60)
    )
    is_summary = (
        not is_dict
        and (
            has_summary_structure
            or (any(h in norm_name for h in _SUMMARY_SHEET_HINTS) and est_rows <= 250)
        )
    )

    if est_rows == 0:
        kind = "empty"
        sheet_score = -1.0
    elif is_dict:
        kind = "dictionary"
        sheet_score = 1_000.0 + float(est_rows)
    elif is_summary:
        kind = "summary"
        sheet_score = 10_000.0 + float(est_rows * max(1, min(col_count, 15)))
    else:
        kind = "data"
        sheet_score = 1_000_000.0 + float(est_rows * max(2, min(col_count, 25)))

    return ExcelSheetCandidate(
        name=sheet_name,
        kind=kind,
        header_row=best_row,
        row_count=est_rows,
        column_count=col_count,
        merged_ranges_count=merged_count,
        disjoint_blocks=disjoint_tables,
        block_nrows=block_nrows,
        score=sheet_score,
    )


def _strip_summary_total_rows(frame: pd.DataFrame, warnings: list[str]) -> pd.DataFrame:
    """Drop trailing 'Total' / 'Grand Total' summary rows so aggregates are never double-counted."""
    if len(frame) < 2 or len(frame.columns) == 0:
        return frame
    keep_mask: list[bool] = []
    dropped = 0
    for idx in range(len(frame)):
        row = frame.iloc[idx]
        first_text = ""
        for val in row.tolist():
            if _is_non_empty_cell(val):
                if isinstance(val, str) and _try_parse_numeric_string(val) is None:
                    first_text = _norm_ascii(val)
                break
        if first_text in _TOTAL_ROW_LABELS and idx >= len(frame) - 2:
            keep_mask.append(False)
            dropped += 1
        else:
            keep_mask.append(True)
    if dropped > 0 and any(keep_mask):
        warnings.append(
            f"{dropped} ligne(s) récapitulative(s) « Total » exclue(s) automatiquement pour éviter tout double comptage."
        )
        return frame.loc[keep_mask].reset_index(drop=True)
    return frame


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
        # Fast pre-check on up to 100 evenly spaced values before scanning 25k+ rows
        if len(non_null) > 120:
            step = max(1, len(non_null) // 100)
            quick_sample = non_null.iloc[::step].head(100)
            if float(quick_sample.map(_try_parse_numeric_string).notna().mean()) < 0.6:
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
    sheets: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    initial_warnings: list[str] | None = None,
) -> IngestedDataset:
    warnings: list[str] = list(initial_warnings or [])
    cleaned = _clean_and_deduplicate_columns(frame, warnings)
    cleaned = _strip_summary_total_rows(cleaned, warnings)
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
        sheets=tuple(sheets),
    )


def parse_tabular_upload(
    filename: str,
    raw: bytes,
    *,
    sheet_name: str | None = None,
) -> IngestedDataset:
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
            wb = excel.book
            snames = [str(s) for s in excel.sheet_names]
            merged_by_sheet = _extract_xlsx_merged_ranges_by_sheet(raw, snames)
            candidates: list[ExcelSheetCandidate] = [
                _inspect_excel_worksheet(wb[sname], sname, merged_by_sheet.get(sname))
                for sname in snames
            ]
            non_empty = [c for c in candidates if c.kind != "empty"]
            if not non_empty:
                raise IngestionError("Le fichier Excel ne contient aucune feuille avec des données.")

            requested = (sheet_name or "").strip()
            chosen: ExcelSheetCandidate | None = None
            if requested:
                chosen = next((c for c in non_empty if c.name == requested), None)
                if chosen is None:
                    chosen = next(
                        (c for c in non_empty if c.name.casefold() == requested.casefold()),
                        None,
                    )
                if chosen is None:
                    available_list = ", ".join(f"« {c.name} »" for c in non_empty)
                    raise IngestionError(
                        f"L'onglet « {requested} » est introuvable ou vide. Onglets disponibles : {available_list}."
                    )
            else:
                # Auto-select the best raw tabular sheet instead of blindly taking sheet #1
                chosen = max(non_empty, key=lambda c: c.score)
                if len(non_empty) > 1:
                    first_non_empty = non_empty[0]
                    if chosen.name != first_non_empty.name and first_non_empty.kind in {"summary", "dictionary"}:
                        kind_fr = (
                            "feuille de synthèse"
                            if first_non_empty.kind == "summary"
                            else "dictionnaire de données"
                        )
                        warnings.append(
                            f"Onglet « {chosen.name} » sélectionné automatiquement parmi {len(non_empty)} feuilles "
                            f"(« {first_non_empty.name} » ignoré car détecté comme {kind_fr})."
                        )
                    elif chosen.name != first_non_empty.name:
                        warnings.append(
                            f"Onglet « {chosen.name} » sélectionné automatiquement (plus grande table de données sur {len(non_empty)} feuilles)."
                        )

            if chosen.kind == "summary":
                warnings.append(
                    f"Attention : l'onglet « {chosen.name} » ressemble à une feuille de synthèse "
                    "(cellules fusionnées ou tableaux récapitulatifs). Sélectionnez un onglet de données brutes si disponible."
                )
            elif chosen.kind == "dictionary":
                warnings.append(
                    f"Attention : l'onglet « {chosen.name} » ressemble à un dictionnaire de données plutôt qu'à des transactions brutes."
                )

            if chosen.header_row > 0:
                warnings.append(
                    f"En-tête détecté automatiquement à la ligne {chosen.header_row + 1} ({chosen.header_row} ligne(s) d'en-tête ignorée(s))."
                )
            if chosen.disjoint_blocks >= 2 and chosen.block_nrows is not None:
                warnings.append(
                    f"Plusieurs blocs détectés sur « {chosen.name} » : seul le premier tableau cohérent ({chosen.block_nrows} lignes) a été retenu."
                )

            read_kwargs: dict[str, Any] = {
                "sheet_name": chosen.name,
                "header": chosen.header_row,
            }
            if chosen.block_nrows is not None:
                read_kwargs["nrows"] = chosen.block_nrows
            frame = pd.read_excel(excel, **read_kwargs)
            if frame.dropna(how="all").empty or len(frame.columns) == 0:
                raise IngestionError("Le fichier Excel ne contient aucune feuille avec des données.")

            sheets_meta = [c.to_metadata() for c in non_empty]
        except IngestionError:
            raise
        except Exception as exc:
            raise IngestionError(
                "Impossible de lire ce fichier Excel (.xlsx). Vérifiez qu'il n'est pas protégé par mot de passe ou corrompu."
            ) from exc

        finalized = _finalize_frame(
            frame,
            filename=clean_name,
            source_type="xlsx",
            sheet_name=chosen.name,
            sheets=sheets_meta,
            initial_warnings=warnings,
        )
        # Update chosen sheet metadata with exact finalized row & column counts
        updated_sheets = tuple(
            {
                **meta,
                "row_count": int(len(finalized.frame)),
                "column_count": int(len(finalized.frame.columns)),
            }
            if meta["name"] == chosen.name
            else meta
            for meta in finalized.sheets
        )
        return IngestedDataset(
            frame=finalized.frame,
            filename=finalized.filename,
            source_type=finalized.source_type,
            source_url=finalized.source_url,
            warnings=finalized.warnings,
            sheet_name=finalized.sheet_name,
            sheets=updated_sheets,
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
