"""Automatic 1-click deterministic dataset overview powered by data-analysis-engine."""
from __future__ import annotations

from math import isfinite
import re
from typing import Any, Mapping

import numpy as np
import pandas as pd

from analytics_extensions.anova import OneWayANOVA
from data_analysis_engine import DataAnalysisEngine


_METRIC_PRIORITY = (
    "ventes",
    "sales",
    "chiffre",
    "revenue",
    "ca",
    "montant",
    "amount",
    "benefice",
    "bénéfice",
    "profit",
    "marge",
    "total",
    "prix",
    "price",
    "commandes",
    "orders",
)
ROW_COUNT_METRIC = "__row_count__"
_GROUP_PRIORITY = (
    "canal",
    "channel",
    "categorie",
    "catégorie",
    "category",
    "segment",
    "pays",
    "country",
    "region",
    "région",
    "statut",
    "status",
    "boutique",
    "store",
    "produit",
    "product",
    "client",
)
_MEAN_KPI_HINTS = (
    "pct",
    "percent",
    "pourcent",
    "taux",
    "rate",
    "ratio",
    "remise",
    "discount",
    "note",
    "score",
    "rating",
    "avis",
    "satisfaction",
    "prix_unitaire",
    "unit_price",
    "moyen",
    "moyenne",
    "average",
    "avg",
    "age",
    "âge",
    "duree",
    "durée",
    "delai",
    "délai",
)
_ID_COL_RE = re.compile(
    r"(?:^id$|^id[_\s]|_id$|^code[_\s]|_code$|^ref[_\s]|_ref$|^num[_\s]|^numero[_\s]|^numéro[_\s])",
    re.IGNORECASE,
)


def _is_mean_kpi_column(name: str) -> bool:
    low = str(name).strip().casefold()
    return any(hint in low for hint in _MEAN_KPI_HINTS)


def _is_high_cardinality_id(col: Mapping[str, Any], row_count: int) -> bool:
    unique_count = int(col.get("unique_count") or 0)
    name = str(col.get("name") or "")
    if unique_count > 100 and row_count > 0 and (unique_count / row_count) >= 0.5:
        return True
    if _ID_COL_RE.search(name) and unique_count > 100:
        return True
    return False


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        return None
    f = float(value)
    return f if isfinite(f) else None


def _pick_column(columns: list[dict[str, Any]], role: str, hints: tuple[str, ...]) -> str | None:
    candidates = [c for c in columns if c.get("role") == role]
    if not candidates:
        return None
    if role == "dimension":
        # Prefer low-cardinality dimensions (2..25 unique values)
        good = [c for c in candidates if 2 <= int(c.get("unique_count") or 0) <= 25]
        if good:
            candidates = good
    for hint in hints:
        for col in candidates:
            if hint in str(col.get("name", "")).casefold():
                return str(col["name"])
    return str(candidates[0]["name"])


def build_dataset_preview(
    frame: pd.DataFrame,
    *,
    max_rows: int = 12,
    offset: int = 0,
) -> dict[str, Any]:
    """Return a clean JSON-safe table preview of a slice of rows."""
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(max_rows), 200))
    window = frame.iloc[safe_offset : safe_offset + safe_limit]
    rows: list[dict[str, Any]] = []
    for _, row in window.iterrows():
        item: dict[str, Any] = {}
        for col in window.columns:
            val = row[col]
            if pd.isna(val):
                item[str(col)] = None
            elif isinstance(val, pd.Timestamp):
                item[str(col)] = val.strftime("%Y-%m-%d")
            elif isinstance(val, (np.integer, int)):
                item[str(col)] = int(val)
            elif isinstance(val, (np.floating, float)):
                f = float(val)
                item[str(col)] = round(f, 4) if isfinite(f) else None
            else:
                item[str(col)] = str(val)
        rows.append(item)
    return {
        "columns": [str(c) for c in frame.columns],
        "rows": rows,
        "total_rows": int(len(frame)),
        "shown_rows": len(rows),
        "offset": safe_offset,
        "limit": safe_limit,
    }


def _compute_quality(engine: DataAnalysisEngine, frame: pd.DataFrame, primary_metric: str | None) -> dict[str, Any]:
    total_cells = int(len(frame) * len(frame.columns))
    missing_cells = int(frame.isna().sum().sum())
    completeness = round(((total_cells - missing_cells) / total_cells) * 100.0, 1) if total_cells else 100.0
    exact_duplicate_rows = int(frame.duplicated().sum())

    # Detect primary-key / unique identifier duplicates (e.g. duplicate ID_Commande keys)
    key_duplicate_rows = 0
    duplicate_column: str | None = None
    if len(frame) >= 20:
        for col in frame.columns:
            col_name = str(col)
            if not _ID_COL_RE.search(col_name):
                continue
            non_null = frame[col].dropna()
            n_valid = len(non_null)
            if n_valid < 20:
                continue
            n_unique = int(non_null.nunique())
            unique_ratio = n_unique / n_valid
            # A primary-key identifier is >= 90% unique across rows (unlike a foreign key such as Client_ID)
            if 0.90 <= unique_ratio < 1.0:
                dup_cnt = int(n_valid - n_unique)
                if dup_cnt > key_duplicate_rows:
                    key_duplicate_rows = dup_cnt
                    duplicate_column = col_name

    duplicate_rows = max(exact_duplicate_rows, key_duplicate_rows)
    if exact_duplicate_rows >= key_duplicate_rows and exact_duplicate_rows > 0:
        duplicate_column = None

    outlier_count = 0
    outlier_rate = 0.0
    if primary_metric and primary_metric in frame.columns:
        try:
            vals = [float(x) for x in frame[primary_metric].dropna().tolist()]
            if len(vals) >= 4:
                out = engine.analyze("outlier_diagnostic", values=vals).to_dict()["result"]
                outlier_count = int(out.get("outlier_count") or 0)
                outlier_rate = float(out.get("outlier_rate") or (outlier_count / len(vals)))
        except Exception:
            outlier_count = 0

    missing_columns = [
        {"column": str(col), "missing_count": int(frame[col].isna().sum())}
        for col in frame.columns
        if int(frame[col].isna().sum()) > 0
    ]

    score = 100
    score -= min(40, int((100.0 - completeness) * 1.5))
    if duplicate_rows > 0:
        score -= min(20, max(5, int((duplicate_rows / max(1, len(frame))) * 100)))
    if outlier_count > 0:
        # Scale penalty proportionally to outlier rate on large datasets
        if len(frame) >= 500:
            score -= min(12, max(2, int(round(outlier_rate * 100))))
        else:
            score -= min(15, outlier_count * 2)
    score = max(10, min(100, score))

    status_label = (
        "Excellente" if score >= 90 else "Bonne" if score >= 75 else "À vérifier" if score >= 55 else "Attention requise"
    )
    return {
        "score": score,
        "status_label": status_label,
        "completeness_percent": completeness,
        "missing_cells": missing_cells,
        "duplicate_rows": duplicate_rows,
        "duplicate_column": duplicate_column,
        "outlier_count": outlier_count,
        "missing_columns": missing_columns,
    }


def _compute_kpis(
    frame: pd.DataFrame,
    columns: list[dict[str, Any]],
    time_column: str | None,
    primary_metric: str | None = None,
) -> list[dict[str, Any]]:
    raw_measures = [c["name"] for c in columns if c.get("role") == "measure"]
    # Prioritize selected primary metric first, then additive totals, then customer rating/score, then unit-price/rate averages
    additive = [m for m in raw_measures if m != primary_metric and not _is_mean_kpi_column(m)]
    averagable = sorted(
        [m for m in raw_measures if m != primary_metric and _is_mean_kpi_column(m)],
        key=lambda m: (0 if any(k in m.casefold() for k in ("note", "score", "satisfaction", "avis", "panier")) else 1),
    )
    ordered_measures = (
        ([primary_metric] if primary_metric and primary_metric in raw_measures else [])
        + additive
        + averagable
    )
    kpis: list[dict[str, Any]] = []

    ordered_frame = frame
    if time_column and time_column in frame.columns:
        ordered_frame = frame.dropna(subset=[time_column]).sort_values(time_column)

    for col in ordered_measures[:6]:
        series = pd.to_numeric(frame[col], errors="coerce").dropna()
        if series.empty:
            continue
        primary_agg = "mean" if _is_mean_kpi_column(col) else "sum"
        change_pct: float | None = None
        if time_column and time_column in ordered_frame.columns:
            grouped_ts = ordered_frame.groupby(time_column, sort=True)[col]
            ts = (grouped_ts.mean() if primary_agg == "mean" else grouped_ts.sum()).dropna()
            if len(ts) >= 4:
                mid = len(ts) // 2
                first_half = float(ts.iloc[:mid].mean() if primary_agg == "mean" else ts.iloc[:mid].sum())
                second_half = float(ts.iloc[mid:].mean() if primary_agg == "mean" else ts.iloc[mid:].sum())
                if first_half != 0:
                    change_pct = round(((second_half - first_half) / abs(first_half)) * 100.0, 1)

        kpis.append(
            {
                "column": col,
                "primary_agg": primary_agg,
                "sum": round(float(series.sum()), 2),
                "mean": round(float(series.mean()), 2),
                "median": round(float(series.median()), 2),
                "min": round(float(series.min()), 2),
                "max": round(float(series.max()), 2),
                "count": int(len(series)),
                "change_percent": change_pct,
            }
        )
    return kpis


def _compute_timeseries_and_forecast(
    engine: DataAnalysisEngine,
    frame: pd.DataFrame,
    *,
    time_column: str,
    metric_column: str,
    granularity: str = "day",
    horizon: int | None = None,
) -> dict[str, Any] | None:
    is_row_count = metric_column == ROW_COUNT_METRIC
    if is_row_count:
        sub = frame[[time_column]].dropna()
    else:
        sub = frame[[time_column, metric_column]].dropna()
    if len(sub) < 4:
        return None

    clean_gran = granularity if granularity in {"day", "week", "month"} else "day"
    if horizon is None:
        horizon = 3 if clean_gran == "month" else 4 if clean_gran == "week" else 7

    use_mean = (not is_row_count) and _is_mean_kpi_column(metric_column)
    if clean_gran == "day":
        if is_row_count:
            grouped = sub.groupby(time_column, sort=True).size().astype(float)
        elif use_mean:
            grouped = sub.groupby(time_column, sort=True)[metric_column].mean()
        else:
            grouped = sub.groupby(time_column, sort=True)[metric_column].sum()
    else:
        rule = "W-MON" if clean_gran == "week" else "ME"
        indexed = sub.set_index(time_column).sort_index()
        if is_row_count:
            grouped = indexed.resample(rule).size().astype(float)
            grouped = grouped[grouped > 0]
        elif use_mean:
            grouped = indexed[metric_column].resample(rule).mean().dropna()
        else:
            grouped = indexed[metric_column].resample(rule).sum().dropna()

    if len(grouped) < 3:
        return None

    timestamps = [pd.Timestamp(t).isoformat() for t in grouped.index]
    date_fmt = "%Y-%m" if clean_gran == "month" else "%Y-%m-%d"
    labels = [pd.Timestamp(t).strftime(date_fmt) for t in grouped.index]
    values = [float(v) for v in grouped.values]

    # 1. Linear trend
    trend_info: dict[str, Any] = {}
    fitted_values: list[float | None] = [None] * len(values)
    try:
        tr = engine.analyze("linear_trend", time=timestamps, values=values).to_dict()["result"]
        fitted = tr.get("fitted_values") or []
        if len(fitted) == len(values):
            fitted_values = [round(float(x), 2) for x in fitted]
        slope = _safe_float(tr.get("slope"))
        trend_info = {
            "slope": round(slope, 3) if slope is not None else None,
            "direction": "hausse" if (slope or 0) > 0 else "baisse" if (slope or 0) < 0 else "stable",
            "r_squared": round(float(tr["r_squared"]), 3) if _safe_float(tr.get("r_squared")) is not None else None,
        }
    except Exception:
        pass

    # 2. Change point
    change_point: dict[str, Any] | None = None
    try:
        cp = engine.analyze("mean_shift_change_point", time=timestamps, values=values).to_dict()["result"]
        if cp.get("detected") is True:
            cand = cp.get("strongest_candidate") or {}
            change_point = {
                "timestamp": str(cp.get("change_timestamp") or "")[:10],
                "left_mean": round(float(cand["left_mean"]), 2) if _safe_float(cand.get("left_mean")) is not None else None,
                "right_mean": round(float(cand["right_mean"]), 2) if _safe_float(cand.get("right_mean")) is not None else None,
            }
    except Exception:
        pass

    # 3. Anomalies (rolling MAD)
    anomaly_dates: set[str] = set()
    anomalies: list[dict[str, Any]] = []
    if len(values) >= 10:
        try:
            mad = engine.analyze("rolling_mad_anomaly", time=timestamps, values=values, window=min(7, max(4, len(values) // 6))).to_dict()["result"]
            for rec in mad.get("records") or []:
                if rec.get("is_anomaly") or rec.get("anomaly"):
                    day = str(rec.get("timestamp") or "")[:10]
                    anomaly_dates.add(day)
                    raw_z = (
                        rec.get("modified_z_score")
                        if rec.get("modified_z_score") is not None
                        else rec.get("modified_zscore")
                        if rec.get("modified_zscore") is not None
                        else rec.get("score") or 0
                    )
                    anomalies.append(
                        {
                            "date": day,
                            "value": round(float(rec.get("value", 0)), 2),
                            "score": round(float(raw_z), 2),
                        }
                    )
        except Exception:
            pass

    # 4. Automatic forecast with conformal intervals
    forecast_rows: list[dict[str, Any]] = []
    forecast_meta: dict[str, Any] | None = None
    if len(values) >= 14:
        try:
            fc = engine.analyze(
                "automatic_forecast_with_intervals",
                time=timestamps,
                values=values,
                horizon=horizon,
            ).to_dict()["result"]
            forecast_meta = {
                "selected_model": str(fc.get("selected_model") or ""),
                "horizon": int(fc.get("horizon") or horizon),
                "coverage": _safe_float(fc.get("coverage")),
                "total_predicted": round(sum(float(x.get("point_forecast", 0)) for x in (fc.get("intervals") or [])), 2),
            }
            for item in fc.get("intervals") or []:
                forecast_rows.append(
                    {
                        "date": str(item.get("timestamp") or "")[:10],
                        "observed": None,
                        "fitted": None,
                        "forecast": round(float(item["point_forecast"]), 2),
                        "lower": round(float(item["lower_bound"]), 2),
                        "upper": round(float(item["upper_bound"]), 2),
                        "is_anomaly": False,
                    }
                )
        except Exception:
            pass

    series_rows: list[dict[str, Any]] = []
    for idx, (day, obs, fit) in enumerate(zip(labels, values, fitted_values)):
        series_rows.append(
            {
                "date": day,
                "observed": round(obs, 2),
                "fitted": fit,
                "forecast": round(obs, 2) if idx == len(values) - 1 and forecast_rows else None,
                "lower": round(obs, 2) if idx == len(values) - 1 and forecast_rows else None,
                "upper": round(obs, 2) if idx == len(values) - 1 and forecast_rows else None,
                "is_anomaly": day in anomaly_dates,
            }
        )
    series_rows.extend(forecast_rows)

    return {
        "time_column": time_column,
        "metric_column": "Nombre de lignes" if is_row_count else metric_column,
        "granularity": clean_gran,
        "period_count": len(values),
        "trend": trend_info,
        "change_point": change_point,
        "anomalies": anomalies[:8],
        "forecast_meta": forecast_meta,
        "points": series_rows,
    }


def _compute_breakdown(
    frame: pd.DataFrame,
    *,
    group_column: str,
    metric_column: str,
) -> dict[str, Any] | None:
    is_row_count = metric_column == ROW_COUNT_METRIC
    if is_row_count:
        sub = frame[[group_column]].dropna()
        if sub.empty:
            return None
        counts = sub[group_column].value_counts()
        total = float(counts.sum()) or 1.0
        items = [
            {
                "group": str(grp),
                "total": float(cnt),
                "mean": 1.0,
                "count": int(cnt),
                "share_percent": round((float(cnt) / total) * 100.0, 1),
            }
            for grp, cnt in counts.head(10).items()
        ]
        return {
            "group_column": group_column,
            "metric_column": "Nombre de lignes",
            "items": items,
            "significance": None,
        }

    sub = frame[[group_column, metric_column]].dropna()
    if sub.empty:
        return None
    grouped = sub.groupby(group_column)[metric_column].agg(["sum", "mean", "count"]).reset_index()
    grouped = grouped.sort_values("sum", ascending=False)
    total = float(grouped["sum"].sum()) or 1.0

    items = [
        {
            "group": str(row[group_column]),
            "total": round(float(row["sum"]), 2),
            "mean": round(float(row["mean"]), 2),
            "count": int(row["count"]),
            "share_percent": round((float(row["sum"]) / total) * 100.0, 1),
        }
        for _, row in grouped.head(10).iterrows()
    ]

    significance: dict[str, Any] | None = None
    if 2 <= len(grouped) <= 20:
        try:
            buckets: dict[str, list[float]] = {}
            for g, v in zip(sub[group_column], sub[metric_column]):
                buckets.setdefault(str(g), []).append(float(v))
            buckets = {k: vals for k, vals in buckets.items() if len(vals) >= 2}
            if len(buckets) >= 2:
                anova = OneWayANOVA().execute(data=buckets)
                p_val = _safe_float(anova.get("p_value"))
                significance = {
                    "test": "one_way_anova",
                    "p_value": round(p_val, 5) if p_val is not None else None,
                    "significant": bool(p_val is not None and p_val < 0.05),
                    "summary_fr": (
                        f"Les écarts moyens selon « {group_column} » sont statistiquement confirmés."
                        if p_val is not None and p_val < 0.05
                        else f"Les écarts moyens selon « {group_column} » ne sont pas encore statistiquement significatifs."
                    ),
                }
        except Exception:
            pass

    return {
        "group_column": group_column,
        "metric_column": metric_column,
        "items": items,
        "significance": significance,
    }


def _suggested_questions(
    *,
    time_col: str | None,
    metric_col: str | None,
    group_col: str | None,
    columns: list[dict[str, Any]],
) -> list[str]:
    questions: list[str] = []
    m = metric_col or "les résultats"
    if time_col and metric_col and group_col:
        questions.append(
            f"Comment évolue {m} dans le temps, quand y a-t-il eu un changement et quels {group_col} performent le mieux ?"
        )
    if time_col and metric_col:
        questions.append(f"Quelle est la tendance de {m} et à quel moment observe-t-on une rupture ?")
    if group_col and metric_col:
        questions.append(f"Y a-t-il une différence réelle de {m} selon {group_col} ?")
    if time_col and metric_col:
        min_ts = next((c.get("min_timestamp") for c in columns if c.get("name") == time_col), None)
        max_ts = next((c.get("max_timestamp") for c in columns if c.get("name") == time_col), None)
        if min_ts and max_ts:
            try:
                mid = pd.Timestamp(min_ts) + (pd.Timestamp(max_ts) - pd.Timestamp(min_ts)) / 2
                questions.append(
                    f"Quel a été l'impact réel de notre campagne sur {m} à partir du {mid.strftime('%Y-%m-%d')} ?"
                )
            except Exception:
                pass
    if not questions and metric_col:
        questions.append(f"Quelles sont les statistiques descriptives principales de {metric_col} ?")
    return questions[:4]


def build_dataset_overview(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    *,
    metric_column: str | None = None,
    time_column: str | None = None,
    group_column: str | None = None,
    granularity: str = "auto",
    filters: Mapping[str, Any] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Build the complete 1-click deterministic overview for a dataset."""
    engine = DataAnalysisEngine()
    columns = list(profile.get("columns") or [])

    row_count = int(profile.get("row_count") or len(frame))
    all_dim_cols = [c for c in columns if c.get("role") == "dimension"]
    clean_dim_cols = [c for c in all_dim_cols if not _is_high_cardinality_id(c, row_count)]
    effective_dim_cols = clean_dim_cols if clean_dim_cols else all_dim_cols

    # Collect full-dataset dimension values & time bounds BEFORE filtering so filter controls stay complete
    dimension_values: dict[str, list[str]] = {}
    for col_meta in effective_dim_cols:
        cname = str(col_meta["name"])
        u_cnt = int(col_meta.get("unique_count") or 0)
        if cname in frame.columns and 2 <= u_cnt <= 25:
            vc = frame[cname].dropna().astype(str).value_counts()
            dimension_values[cname] = [str(k) for k in vc.index[:25]]

    if metric_column == ROW_COUNT_METRIC:
        selected_metric: str | None = ROW_COUNT_METRIC
    elif metric_column in frame.columns:
        selected_metric = metric_column
    else:
        selected_metric = _pick_column(columns, "measure", _METRIC_PRIORITY)

    selected_time = time_column if time_column in frame.columns else _pick_column(columns, "time", ("date", "time", "jour"))
    selected_group = group_column if group_column in frame.columns else _pick_column(effective_dim_cols, "dimension", _GROUP_PRIORITY)

    time_bounds: dict[str, str | None] = {"min": None, "max": None}
    if selected_time and selected_time in frame.columns:
        valid_ts = pd.to_datetime(frame[selected_time], errors="coerce").dropna()
        if not valid_ts.empty:
            time_bounds = {
                "min": valid_ts.min().strftime("%Y-%m-%d"),
                "max": valid_ts.max().strftime("%Y-%m-%d"),
            }

    # Apply business filters & date range cleanly
    working_frame = frame
    active_filters: dict[str, str] = {}
    if filters:
        for f_col, f_val in filters.items():
            if f_col in working_frame.columns and f_val is not None and str(f_val).strip() != "":
                val_str = str(f_val).strip()
                working_frame = working_frame[working_frame[f_col].astype(str) == val_str]
                active_filters[str(f_col)] = val_str

    clean_date_from = (date_from or "").strip() or None
    clean_date_to = (date_to or "").strip() or None
    if selected_time and selected_time in working_frame.columns and (clean_date_from or clean_date_to):
        ts_series = pd.to_datetime(working_frame[selected_time], errors="coerce")
        mask = ts_series.notna()
        if clean_date_from:
            try:
                mask &= ts_series >= pd.Timestamp(clean_date_from)
            except Exception:
                clean_date_from = None
        if clean_date_to:
            try:
                mask &= ts_series <= pd.Timestamp(clean_date_to)
            except Exception:
                clean_date_to = None
        working_frame = working_frame[mask]

    if granularity in {"day", "week", "month"}:
        clean_gran = granularity
    else:
        clean_gran = "day"
        if selected_time and selected_time in working_frame.columns and not working_frame.empty:
            span_ts = pd.to_datetime(working_frame[selected_time], errors="coerce").dropna()
            if len(span_ts) >= 2:
                span_days = int((span_ts.max() - span_ts.min()).days)
                if span_days > 180:
                    clean_gran = "month"
                elif span_days > 60:
                    clean_gran = "week"

    metric_for_quality = None if selected_metric == ROW_COUNT_METRIC else selected_metric
    kpis = _compute_kpis(
        working_frame,
        columns,
        selected_time,
        primary_metric=metric_for_quality,
    )
    quality = _compute_quality(engine, working_frame, metric_for_quality)
    timeseries = (
        _compute_timeseries_and_forecast(
            engine,
            working_frame,
            time_column=selected_time,
            metric_column=selected_metric,
            granularity=clean_gran,
        )
        if selected_time and selected_metric and not working_frame.empty
        else None
    )
    breakdown = (
        _compute_breakdown(working_frame, group_column=selected_group, metric_column=selected_metric)
        if selected_group and selected_metric and not working_frame.empty
        else None
    )

    metric_label = "Nombre de lignes" if selected_metric == ROW_COUNT_METRIC else selected_metric
    gran_unit = "mois" if clean_gran == "month" else "semaines" if clean_gran == "week" else "périodes"
    highlights_fr: list[str] = []
    if working_frame.empty:
        highlights_fr.append("Aucune ligne ne correspond aux filtres sélectionnés. Réinitialisez un filtre pour afficher les résultats.")
    else:
        if timeseries and timeseries.get("trend", {}).get("direction"):
            direction = timeseries["trend"]["direction"]
            highlights_fr.append(
                f"Tendance de « {metric_label} » : {direction} sur {timeseries['period_count']} {gran_unit}."
            )
        if timeseries and timeseries.get("change_point"):
            cp = timeseries["change_point"]
            highlights_fr.append(f"Rupture de niveau détectée autour du {cp['timestamp']}.")
        if timeseries and timeseries.get("forecast_meta"):
            fm = timeseries["forecast_meta"]
            highlights_fr.append(
                f"Prévision sur les {fm['horizon']} prochains {gran_unit} : "
                f"total estimé à {fm['total_predicted']:,.0f}.".replace(",", " ")
            )
        if breakdown and breakdown.get("items"):
            top = breakdown["items"][0]
            highlights_fr.append(
                f"Segment n°1 ({selected_group}) : « {top['group']} » représente {top['share_percent']} % du total."
            )
        if quality["duplicate_rows"] > 0 or quality["missing_cells"] > 0:
            dup_label = (
                f"{quality['duplicate_rows']} doublon(s) sur « {quality['duplicate_column']} »"
                if quality.get("duplicate_column")
                else f"{quality['duplicate_rows']} doublon(s)"
            )
            highlights_fr.append(
                f"Santé du fichier : {quality['score']}/100 ({dup_label}, {quality['missing_cells']} valeur(s) manquante(s))."
            )

    return {
        "selected": {
            "metric_column": selected_metric,
            "time_column": selected_time,
            "group_column": selected_group,
            "granularity": clean_gran,
        },
        "available_columns": {
            "measures": [c["name"] for c in columns if c.get("role") == "measure"],
            "times": [c["name"] for c in columns if c.get("role") == "time"],
            "dimensions": [c["name"] for c in effective_dim_cols],
        },
        "dimension_values": dimension_values,
        "filter_summary": {
            "total_rows": int(len(frame)),
            "filtered_rows": int(len(working_frame)),
            "active_filters": active_filters,
            "date_from": clean_date_from,
            "date_to": clean_date_to,
            "time_bounds": time_bounds,
        },
        "kpis": kpis,
        "quality": quality,
        "timeseries": timeseries,
        "breakdown": breakdown,
        "highlights_fr": highlights_fr,
        "suggested_questions": _suggested_questions(
            time_col=selected_time,
            metric_col=metric_for_quality,
            group_col=selected_group,
            columns=columns,
        ),
        "preview": build_dataset_preview(working_frame),
    }
