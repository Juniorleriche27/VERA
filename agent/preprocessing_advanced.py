"""Functions 4 & 5 for VERA Data Preparation.

4. Empirical Imputation Benchmark on client data (global median, group median, KNN, time-based).
   - Reproducible masking with fixed seed.
   - Fits strictly on unmasked training rows; excludes IDs and leakage columns.
   - Chronological past-only evaluation in forecast mode.
   - Reports MAE in column unit, tested count, coverage %, common-row MAE comparison,
     and explicit insufficient-data / tie diagnostics. Never mutates source DataFrame.

5. Two-Source Reconciliation (e.g. Sales vs Mobile Money payments).
   - Exact unique reference matches first.
   - Multi-payment aggregation per reference (total paid + balance = 0 or partial).
   - Tolerance-based candidates (date + amount + currency) with strict anti-double-counting.
   - Explicit separation of confirmed, partial, suggested candidates, ambiguous, and unmatched.
"""
from __future__ import annotations

from math import isfinite
import re
from typing import Any, Mapping

import numpy as np
import pandas as pd

from agent.preprocessing_agent import _ID_COL_RE, _is_continuous_time_series
from agent.preprocessing_revenue import _detect_unit_hint, _fmt_amount, _fmt_fr


_LEAKAGE_CORR_THRESHOLD = 0.999


# =============================================================================
# 4. EMPIRICAL IMPUTATION BENCHMARK
# =============================================================================

def _select_best_group_column(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    target_col: str,
    train_mask: np.ndarray,
    requested_group_col: str | None = None,
) -> str | None:
    if requested_group_col and requested_group_col in frame.columns and requested_group_col != target_col:
        return requested_group_col

    cols_meta = list(profile.get("columns") or [])
    candidate_cols: list[str] = []
    for c in cols_meta:
        cname = str(c.get("name") or "")
        if cname == target_col or cname not in frame.columns:
            continue
        if c.get("role") in {"time", "measure"}:
            continue
        if _ID_COL_RE.search(cname):
            continue
        candidate_cols.append(cname)

    if not candidate_cols:
        for col in frame.columns:
            cname = str(col)
            if cname == target_col or _ID_COL_RE.search(cname):
                continue
            if not pd.api.types.is_numeric_dtype(frame[col]) and not pd.api.types.is_datetime64_any_dtype(frame[col]):
                candidate_cols.append(cname)

    y_train = pd.to_numeric(frame.loc[train_mask, target_col], errors="coerce")
    best_col: str | None = None
    best_score = -1.0

    for col in candidate_cols:
        g_train = frame.loc[train_mask, col].dropna().astype(str).str.strip()
        if g_train.empty:
            continue
        counts = g_train.value_counts()
        valid_groups = counts[counts >= 2]
        if len(valid_groups) < 2 or len(valid_groups) > max(50, int(len(g_train) * 0.6)):
            continue
        # Score by between-group variance reduction (eta^2 on training rows only -> zero test leakage)
        df_tmp = pd.DataFrame({"g": frame.loc[train_mask, col].astype(str).str.strip(), "y": y_train}).dropna()
        if len(df_tmp) < 6:
            continue
        total_var = float(df_tmp["y"].var())
        if not isfinite(total_var) or total_var <= 0:
            continue
        group_means = df_tmp.groupby("g")["y"].transform("mean")
        explained = float(((group_means - float(df_tmp["y"].mean())) ** 2).sum())
        total_ss = float(((df_tmp["y"] - float(df_tmp["y"].mean())) ** 2).sum())
        eta2 = explained / total_ss if total_ss > 0 else 0.0
        if eta2 > best_score:
            best_score = eta2
            best_col = col

    return best_col


def _select_safe_knn_predictors(
    frame: pd.DataFrame,
    target_col: str,
    train_mask: np.ndarray,
) -> tuple[list[str], list[str]]:
    """Select numeric predictors while excluding IDs and direct leakage columns (|r| >= 0.999)."""
    y_train = pd.to_numeric(frame.loc[train_mask, target_col], errors="coerce")
    safe_cols: list[str] = []
    excluded_leakage: list[str] = []

    for col in frame.columns:
        cname = str(col)
        if cname == target_col:
            continue
        if _ID_COL_RE.search(cname):
            continue
        if not pd.api.types.is_numeric_dtype(frame[col]):
            continue
        x_train = pd.to_numeric(frame.loc[train_mask, col], errors="coerce")
        valid = x_train.notna() & y_train.notna()
        if int(valid.sum()) < 5:
            continue
        std_x = float(x_train[valid].std() or 0.0)
        if std_x <= 0:
            continue
        r = x_train[valid].corr(y_train[valid])
        if pd.notna(r) and isfinite(float(r)) and abs(float(r)) >= _LEAKAGE_CORR_THRESHOLD:
            excluded_leakage.append(cname)
            continue
        safe_cols.append(cname)

    return safe_cols, excluded_leakage


def _knn_predict_on_split(
    frame: pd.DataFrame,
    target_col: str,
    predictor_cols: list[str],
    train_idx: np.ndarray,
    test_idx: np.ndarray,
    k: int = 5,
) -> np.ndarray:
    """Fit KNN strictly on train_idx and predict target_col on test_idx."""
    if not predictor_cols or len(train_idx) < 2:
        return np.full(len(test_idx), np.nan, dtype=float)

    train_X_df = frame.iloc[train_idx][predictor_cols].apply(pd.to_numeric, errors="coerce")
    medians = train_X_df.median()
    train_X_df = train_X_df.fillna(medians)
    test_X_df = frame.iloc[test_idx][predictor_cols].apply(pd.to_numeric, errors="coerce").fillna(medians)

    valid_cols = [c for c in predictor_cols if train_X_df[c].notna().all() and float(train_X_df[c].std() or 0) > 0]
    if not valid_cols:
        return np.full(len(test_idx), np.nan, dtype=float)

    X_tr = train_X_df[valid_cols].to_numpy(dtype=float)
    X_te = test_X_df[valid_cols].to_numpy(dtype=float)
    means = X_tr.mean(axis=0)
    stds = X_tr.std(axis=0)
    stds[stds == 0] = 1.0
    X_tr_n = (X_tr - means) / stds
    X_te_n = (X_te - means) / stds

    y_tr = pd.to_numeric(frame.iloc[train_idx][target_col], errors="coerce").to_numpy(dtype=float)
    k_eff = min(max(1, int(k)), len(y_tr))
    if len(X_tr_n) > 4000:
        step = max(1, len(X_tr_n) // 4000)
        X_tr_n = X_tr_n[::step]
        y_tr = y_tr[::step]

    tr_sq = np.sum(X_tr_n * X_tr_n, axis=1)
    te_sq = np.sum(X_te_n * X_te_n, axis=1, keepdims=True)
    dists = te_sq + tr_sq[None, :] - 2.0 * (X_te_n @ X_tr_n.T)
    if k_eff == 1:
        return y_tr[np.argmin(dists, axis=1)]
    part = np.argpartition(dists, kth=k_eff - 1, axis=1)[:, :k_eff]
    return np.median(y_tr[part], axis=1)


def benchmark_imputation_methods(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    *,
    target_col: str,
    group_col: str | None = None,
    seed: int = 42,
    mask_fraction: float = 0.2,
    forecast_mode: bool = False,
    unit: str | None = None,
) -> dict[str, Any]:
    """Empirically benchmark applicable imputation methods on temporarily masked known values."""
    if target_col not in frame.columns:
        raise ValueError(f"Colonne cible introuvable : {target_col}")

    work = frame.copy(deep=True)
    unit_label = unit if unit is not None else _detect_unit_hint(work, profile)
    y_all = pd.to_numeric(work[target_col], errors="coerce")
    observed_pos = np.flatnonzero(y_all.notna().to_numpy())
    n_obs = len(observed_pos)

    if n_obs < 10:
        return {
            "target_column": target_col,
            "unit": unit_label,
            "seed": seed,
            "forecast_mode": forecast_mode,
            "status": "insufficient_data",
            "tested_count": 0,
            "observed_count": n_obs,
            "methods": [],
            "recommended_method": None,
            "excluded_leakage_columns": [],
            "disclaimer_fr": (
                f"Données insuffisantes ({n_obs} observation(s) connue(s) dans « {target_col} » ; "
                "minimum 10 requis) pour évaluer empiriquement les méthodes d'imputation."
            ),
            "summary_fr": (
                f"Impossible de comparer les méthodes sur « {target_col} » : seulement {n_obs} valeur(s) connue(s)."
            ),
        }

    cols_meta = list(profile.get("columns") or [])
    time_col = next(
        (str(c["name"]) for c in cols_meta if c.get("role") == "time" and c["name"] in work.columns),
        None,
    )
    is_ts = _is_continuous_time_series(work, profile)

    # Choose masked test positions reproducibly
    n_test = max(5, min(200, int(round(n_obs * mask_fraction))))
    if n_test >= n_obs - 4:
        n_test = max(3, n_obs // 4)

    if forecast_mode and time_col:
        ts_obs = pd.to_datetime(work.iloc[observed_pos][time_col], errors="coerce")
        valid_ts_order = np.argsort(ts_obs.astype("int64").to_numpy(), kind="mergesort")
        ordered_obs = observed_pos[valid_ts_order]
        test_pos = ordered_obs[-n_test:]
        train_pos = ordered_obs[:-n_test]
    else:
        rng = np.random.default_rng(int(seed))
        perm = rng.permutation(observed_pos)
        test_pos = np.sort(perm[:n_test])
        train_pos = np.sort(perm[n_test:])

    train_mask = np.zeros(len(work), dtype=bool)
    train_mask[train_pos] = True
    y_true = y_all.iloc[test_pos].to_numpy(dtype=float)

    chosen_group = _select_best_group_column(work, profile, target_col, train_mask, requested_group_col=group_col)
    knn_predictors, excluded_leakage = _select_safe_knn_predictors(work, target_col, train_mask)

    predictions: dict[str, tuple[str, np.ndarray]] = {}

    # 1. Global median (strictly fitted on train_pos)
    global_med = float(np.median(y_all.iloc[train_pos].to_numpy(dtype=float)))
    predictions["global_median"] = (
        "Médiane globale",
        np.full(len(test_pos), global_med, dtype=float),
    )

    # 2. Group median (strictly fitted on train_pos; unseen groups stay NaN so coverage is honest)
    if chosen_group:
        tr_g = work.iloc[train_pos][chosen_group].astype(str).str.strip()
        tr_y = y_all.iloc[train_pos]
        group_meds = pd.DataFrame({"g": tr_g, "y": tr_y}).groupby("g")["y"].median().to_dict()
        te_g = work.iloc[test_pos][chosen_group].astype(str).str.strip()
        preds_grp = np.array([group_meds.get(val, np.nan) for val in te_g], dtype=float)
        predictions["group_median"] = (f"Médiane par « {chosen_group} »", preds_grp)

    # 3. KNN (strictly fitted on train_pos, excluding IDs & leakage columns)
    if knn_predictors:
        preds_knn = _knn_predict_on_split(work, target_col, knn_predictors, train_pos, test_pos, k=5)
        predictions["knn_imputation"] = ("KNN (k=5)", preds_knn)

    # 4. Time-based method (only when continuous time series structure allows)
    if is_ts and time_col:
        ts_all = pd.to_datetime(work[time_col], errors="coerce")
        tr_valid = ts_all.iloc[train_pos].notna().to_numpy()
        tr_t = ts_all.iloc[train_pos[tr_valid]].astype("int64").to_numpy(dtype=np.float64)
        tr_y_ts = y_all.iloc[train_pos[tr_valid]].to_numpy(dtype=float)
        order = np.argsort(tr_t, kind="mergesort")
        tr_t_s = tr_t[order]
        tr_y_s = tr_y_ts[order]

        te_t = ts_all.iloc[test_pos].astype("int64").to_numpy(dtype=np.float64)
        if forecast_mode:
            # Strict past-only prediction: last observed value strictly before each test timestamp
            preds_time = np.full(len(test_pos), np.nan, dtype=float)
            for i, t_val in enumerate(te_t):
                if not isfinite(t_val):
                    continue
                pos = int(np.searchsorted(tr_t_s, t_val, side="left")) - 1
                if pos >= 0:
                    preds_time[i] = tr_y_s[pos]
            label_ts = "Projection temporelle (passé uniquement)"
        else:
            uniq_t, inv = np.unique(tr_t_s, return_inverse=True)
            uniq_y = (
                np.bincount(inv, weights=tr_y_s) / np.bincount(inv)
                if len(uniq_t) < len(tr_t_s)
                else tr_y_s
            )
            preds_time = np.interp(te_t, uniq_t, uniq_y, left=np.nan, right=np.nan)
            label_ts = "Interpolation temporelle"
        predictions["time_interpolation"] = (label_ts, preds_time)

    # Common intersection mask across all methods that predicted at least 1 row
    active_preds = {k: v for k, v in predictions.items() if bool(np.isfinite(v[1]).any())}
    common_mask = np.ones(len(test_pos), dtype=bool)
    for _, arr in active_preds.values():
        common_mask &= np.isfinite(arr)
    common_count = int(common_mask.sum())

    results: list[dict[str, Any]] = []
    for key, (label, arr) in predictions.items():
        est_mask = np.isfinite(arr)
        est_count = int(est_mask.sum())
        coverage = round((est_count / len(test_pos)) * 100.0, 1)
        mae = round(float(np.mean(np.abs(y_true[est_mask] - arr[est_mask]))), 4) if est_count > 0 else None
        common_mae = (
            round(float(np.mean(np.abs(y_true[common_mask] - arr[common_mask]))), 4)
            if common_count > 0 and key in active_preds
            else None
        )
        results.append(
            {
                "method": key,
                "label_fr": label,
                "tested_count": len(test_pos),
                "estimated_count": est_count,
                "coverage_percent": coverage,
                "mae": mae,
                "mae_formatted": _fmt_amount(mae, unit_label) if mae is not None else "—",
                "common_tested_count": common_count,
                "common_mae": common_mae,
                "common_mae_formatted": _fmt_amount(common_mae, unit_label) if common_mae is not None else "—",
            }
        )

    # Rank by common_mae when available, otherwise mae
    rankable = [r for r in results if (r["common_mae"] is not None or r["mae"] is not None)]
    rankable.sort(key=lambda r: (r["common_mae"] if r["common_mae"] is not None else r["mae"]))

    status = "clear_winner"
    recommended_method: str | None = None
    if not rankable:
        status = "insufficient_data"
        summary_fr = "Aucune méthode n'a pu estimer les valeurs masquées pendant le test."
    elif len(rankable) == 1:
        recommended_method = rankable[0]["method"]
        summary_fr = (
            f"Sur {len(test_pos)} valeurs masquées pendant le test, seule « {rankable[0]['label_fr']} » "
            f"est applicable (erreur absolue moyenne : {rankable[0]['mae_formatted']})."
        )
    else:
        best = rankable[0]
        second = rankable[1]
        best_err = best["common_mae"] if best["common_mae"] is not None else best["mae"]
        sec_err = second["common_mae"] if second["common_mae"] is not None else second["mae"]
        rel_gap = (
            (sec_err - best_err) / max(1e-9, sec_err)
            if (best_err is not None and sec_err is not None and sec_err > 0)
            else 0.0
        )
        if best_err == sec_err or rel_gap < 0.05:
            status = "tie"
            recommended_method = best["method"]
            summary_fr = (
                f"Résultats trop proches pour départager nettement « {best['label_fr']} » "
                f"({best['common_mae_formatted']}) et « {second['label_fr']} » ({second['common_mae_formatted']}) "
                f"sur les {common_count} observations communes testées."
            )
        else:
            recommended_method = best["method"]
            summary_fr = (
                f"Sur {common_count} observations communes masquées pendant le test, « {best['label_fr']} » "
                f"obtient la plus faible erreur absolue moyenne ({best['common_mae_formatted']}) "
                f"contre {second['common_mae_formatted']} pour « {second['label_fr']} »."
            )

    return {
        "target_column": target_col,
        "group_column": chosen_group,
        "unit": unit_label,
        "seed": int(seed),
        "forecast_mode": bool(forecast_mode),
        "status": status,
        "observed_count": n_obs,
        "tested_count": len(test_pos),
        "common_tested_count": common_count,
        "recommended_method": recommended_method,
        "excluded_leakage_columns": excluded_leakage,
        "methods": results,
        "disclaimer_fr": (
            f"Ces chiffres mesurent la performance sur {len(test_pos)} valeurs connues temporairement masquées "
            f"pendant le test (graine={seed}). Les données d'origine n'ont pas été modifiées."
        ),
        "summary_fr": summary_fr,
    }


# =============================================================================
# 5. TWO-SOURCE RECONCILIATION (e.g. SALES vs MOBILE MONEY PAYMENTS)
# =============================================================================

def _norm_ref(val: Any) -> str:
    if pd.isna(val):
        return ""
    s = str(val).strip()
    return re.sub(r"\s+", " ", s).upper()


def _norm_currency(val: Any) -> str:
    if pd.isna(val):
        return ""
    s = str(val).strip().upper()
    if s in {"FCFA", "F CFA", "CFA", "XOF"}:
        return "XOF"
    return s


def reconcile_sources(
    left_frame: pd.DataFrame,
    right_frame: pd.DataFrame,
    *,
    left_mapping: Mapping[str, str | None],
    right_mapping: Mapping[str, str | None],
    date_tolerance_days: int = 3,
    amount_tolerance: float = 0.0,
    left_label: str = "Source A (Ventes)",
    right_label: str = "Source B (Règlements)",
    unit: str = "",
) -> dict[str, Any]:
    """Reconcile two sources (e.g. sales vs Mobile Money) with strict anti-double-counting."""
    l_ref_col = left_mapping.get("reference")
    l_amt_col = left_mapping.get("amount")
    l_date_col = left_mapping.get("date")
    l_cur_col = left_mapping.get("currency")
    l_ent_col = left_mapping.get("entity")

    r_ref_col = right_mapping.get("reference")
    r_amt_col = right_mapping.get("amount")
    r_date_col = right_mapping.get("date")
    r_cur_col = right_mapping.get("currency")
    r_ent_col = right_mapping.get("entity")

    if not l_amt_col or l_amt_col not in left_frame.columns:
        raise ValueError("La colonne de montant est requise pour la source A.")
    if not r_amt_col or r_amt_col not in right_frame.columns:
        raise ValueError("La colonne de montant est requise pour la source B.")

    def _extract_rows(df: pd.DataFrame, ref_c: str | None, amt_c: str, date_c: str | None, cur_c: str | None, ent_c: str | None) -> list[dict[str, Any]]:
        amts = pd.to_numeric(df[amt_c], errors="coerce")
        dates = pd.to_datetime(df[date_c], errors="coerce") if (date_c and date_c in df.columns) else pd.Series(pd.NaT, index=df.index)
        rows: list[dict[str, Any]] = []
        for pos, idx in enumerate(df.index):
            amt_v = amts.iloc[pos]
            dt_v = dates.iloc[pos]
            rows.append(
                {
                    "row_index": int(idx),
                    "reference": _norm_ref(df[ref_c].iloc[pos]) if (ref_c and ref_c in df.columns) else "",
                    "amount": float(amt_v) if pd.notna(amt_v) and isfinite(float(amt_v)) else None,
                    "date": dt_v if pd.notna(dt_v) else None,
                    "date_str": str(dt_v.date()) if pd.notna(dt_v) else None,
                    "currency": _norm_currency(df[cur_c].iloc[pos]) if (cur_c and cur_c in df.columns) else "",
                    "entity": str(df[ent_c].iloc[pos]).strip() if (ent_c and ent_c in df.columns and pd.notna(df[ent_c].iloc[pos])) else "",
                }
            )
        return rows

    left_rows = _extract_rows(left_frame, l_ref_col, l_amt_col, l_date_col, l_cur_col, l_ent_col)
    right_rows = _extract_rows(right_frame, r_ref_col, r_amt_col, r_date_col, r_cur_col, r_ent_col)

    used_left: set[int] = set()
    used_right: set[int] = set()  # Strict invariant: a payment is NEVER counted twice

    confirmed: list[dict[str, Any]] = []
    partial_payments: list[dict[str, Any]] = []
    suggested_candidates: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []

    # Index right rows by normalized non-empty reference
    right_by_ref: dict[str, list[dict[str, Any]]] = {}
    for rr in right_rows:
        if rr["reference"]:
            right_by_ref.setdefault(rr["reference"], []).append(rr)

    left_by_ref: dict[str, list[dict[str, Any]]] = {}
    for lr in left_rows:
        if lr["reference"]:
            left_by_ref.setdefault(lr["reference"], []).append(lr)

    # Step 1: Exact reference matches (unique 1-to-1 OR 1-to-N multi-payments carrying the same reference)
    for ref, l_group in left_by_ref.items():
        if len(l_group) != 1:
            continue  # Multiple left rows share the same ref -> handled in ambiguity check
        lr = l_group[0]
        if lr["amount"] is None:
            continue
        r_candidates = [
            rr
            for rr in right_by_ref.get(ref, [])
            if rr["row_index"] not in used_right
            and rr["amount"] is not None
            and (not lr["currency"] or not rr["currency"] or lr["currency"] == rr["currency"])
        ]
        if not r_candidates:
            continue

        # 1a. Exact single match
        if len(r_candidates) == 1 and abs(lr["amount"] - r_candidates[0]["amount"]) <= amount_tolerance:
            rr = r_candidates[0]
            used_left.add(lr["row_index"])
            used_right.add(rr["row_index"])
            balance = round(lr["amount"] - rr["amount"], 2)
            confirmed.append(
                {
                    "status": "confirmed_exact",
                    "left_row": lr,
                    "right_rows": [rr],
                    "expected_amount": round(lr["amount"], 2),
                    "total_paid": round(rr["amount"], 2),
                    "balance": balance,
                    "reason_fr": f"Correspondance exacte et unique sur la référence « {ref} » et le montant ({_fmt_amount(rr['amount'], unit)}).",
                }
            )
            continue

        # 1b. Multi-payment or partial payment carrying the exact reference
        total_paid = round(sum(float(rr["amount"]) for rr in r_candidates), 2)
        balance = round(lr["amount"] - total_paid, 2)
        if abs(balance) <= amount_tolerance:
            used_left.add(lr["row_index"])
            for rr in r_candidates:
                used_right.add(rr["row_index"])
            confirmed.append(
                {
                    "status": "confirmed_multi_payment",
                    "left_row": lr,
                    "right_rows": r_candidates,
                    "expected_amount": round(lr["amount"], 2),
                    "total_paid": total_paid,
                    "balance": 0.0 if abs(balance) <= 1e-9 else balance,
                    "reason_fr": (
                        f"{len(r_candidates)} règlement(s) portant la référence « {ref} » totalisent "
                        f"{_fmt_amount(total_paid, unit)} pour un montant attendu de {_fmt_amount(lr['amount'], unit)} (solde : 0)."
                    ),
                }
            )
        elif 0 < total_paid < lr["amount"] - amount_tolerance:
            used_left.add(lr["row_index"])
            for rr in r_candidates:
                used_right.add(rr["row_index"])
            partial_payments.append(
                {
                    "status": "partial_payment",
                    "left_row": lr,
                    "right_rows": r_candidates,
                    "expected_amount": round(lr["amount"], 2),
                    "total_paid": total_paid,
                    "balance": balance,
                    "reason_fr": (
                        f"Règlement partiel sur la référence « {ref} » : {_fmt_amount(total_paid, unit)} réglé(s) "
                        f"sur {_fmt_amount(lr['amount'], unit)} (solde restant : {_fmt_amount(balance, unit)})."
                    ),
                }
            )

    # Step 2: Tolerance-based candidate matching for remaining unmatched rows
    rem_left = [lr for lr in left_rows if lr["row_index"] not in used_left and lr["amount"] is not None]
    rem_right = [rr for rr in right_rows if rr["row_index"] not in used_right and rr["amount"] is not None]

    left_to_rights: dict[int, list[dict[str, Any]]] = {lr["row_index"]: [] for lr in rem_left}
    right_to_lefts: dict[int, list[dict[str, Any]]] = {rr["row_index"]: [] for rr in rem_right}

    for lr in rem_left:
        for rr in rem_right:
            # Currency must match if present on both sides
            if lr["currency"] and rr["currency"] and lr["currency"] != rr["currency"]:
                continue
            # If both have non-empty DIFFERENT references, don't pair them
            if lr["reference"] and rr["reference"] and lr["reference"] != rr["reference"]:
                continue
            # Amount tolerance
            if abs(lr["amount"] - rr["amount"]) > amount_tolerance:
                continue
            # Date tolerance (if both dates exist)
            if lr["date"] is not None and rr["date"] is not None:
                day_diff = abs((lr["date"] - rr["date"]).days)
                if day_diff > date_tolerance_days:
                    continue
            # Entity disambiguation if both entities exist and differ -> skip
            if lr["entity"] and rr["entity"] and lr["entity"].lower() != rr["entity"].lower():
                continue

            left_to_rights[lr["row_index"]].append(rr)
            right_to_lefts[rr["row_index"]].append(lr)

    # Unique 1-to-1 tolerance matches -> suggested_candidates
    ambiguous_left_ids: set[int] = set()
    ambiguous_right_ids: set[int] = set()

    for lr in rem_left:
        l_idx = lr["row_index"]
        r_cands = left_to_rights[l_idx]
        if len(r_cands) == 1:
            rr = r_cands[0]
            r_idx = rr["row_index"]
            if len(right_to_lefts[r_idx]) == 1 and r_idx not in used_right:
                used_left.add(l_idx)
                used_right.add(r_idx)
                day_delta = (
                    abs((lr["date"] - rr["date"]).days)
                    if (lr["date"] is not None and rr["date"] is not None)
                    else None
                )
                amt_delta = round(lr["amount"] - rr["amount"], 2)
                suggested_candidates.append(
                    {
                        "status": "suggested_candidate",
                        "left_row": lr,
                        "right_rows": [rr],
                        "expected_amount": round(lr["amount"], 2),
                        "total_paid": round(rr["amount"], 2),
                        "balance": amt_delta,
                        "date_diff_days": day_delta,
                        "reason_fr": (
                            f"Candidat unique dans les tolérances (écart montant : {_fmt_amount(abs(amt_delta), unit)}"
                            + (f", écart date : {day_delta} jour(s)" if day_delta is not None else "")
                            + ")."
                        ),
                    }
                )

    # Ambiguous groups: right row matching >=2 left rows OR left row matching >=2 right rows
    for rr in rem_right:
        r_idx = rr["row_index"]
        if r_idx in used_right:
            continue
        l_cands = [lr for lr in right_to_lefts[r_idx] if lr["row_index"] not in used_left]
        if len(l_cands) >= 2:
            ambiguous_right_ids.add(r_idx)
            for lr in l_cands:
                ambiguous_left_ids.add(lr["row_index"])
            ambiguous.append(
                {
                    "status": "ambiguous",
                    "left_rows": l_cands,
                    "right_rows": [rr],
                    "reason_fr": (
                        f"Ambiguïté : le règlement ligne {r_idx + 1} ({_fmt_amount(rr['amount'], unit)}) "
                        f"correspond à {len(l_cands)} opération(s) côté {left_label} sans élément permettant de trancher."
                    ),
                }
            )

    for lr in rem_left:
        l_idx = lr["row_index"]
        if l_idx in used_left or l_idx in ambiguous_left_ids:
            continue
        r_cands = [rr for rr in left_to_rights[l_idx] if rr["row_index"] not in used_right and rr["row_index"] not in ambiguous_right_ids]
        if len(r_cands) >= 2:
            ambiguous_left_ids.add(l_idx)
            for rr in r_cands:
                ambiguous_right_ids.add(rr["row_index"])
            ambiguous.append(
                {
                    "status": "ambiguous",
                    "left_rows": [lr],
                    "right_rows": r_cands,
                    "reason_fr": (
                        f"Ambiguïté : l'opération ligne {l_idx + 1} ({_fmt_amount(lr['amount'], unit)}) "
                        f"correspond à {len(r_cands)} règlement(s) côté {right_label} sans référence discriminante."
                    ),
                }
            )

    # Step 3: Unmatched on each side
    unmatched_left = [
        lr for lr in left_rows if lr["row_index"] not in used_left and lr["row_index"] not in ambiguous_left_ids
    ]
    unmatched_right = [
        rr for rr in right_rows if rr["row_index"] not in used_right and rr["row_index"] not in ambiguous_right_ids
    ]

    # Strip non-JSON datetime objects before returning
    def _clean_row(r: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in r.items() if k != "date"}

    def _clean_group(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for it in items:
            c = dict(it)
            if "left_row" in c:
                c["left_row"] = _clean_row(c["left_row"])
            if "left_rows" in c:
                c["left_rows"] = [_clean_row(x) for x in c["left_rows"]]
            if "right_rows" in c:
                c["right_rows"] = [_clean_row(x) for x in c["right_rows"]]
            out.append(c)
        return out

    return {
        "left_label": left_label,
        "right_label": right_label,
        "unit": unit,
        "tolerances": {
            "date_tolerance_days": int(date_tolerance_days),
            "amount_tolerance": float(amount_tolerance),
        },
        "counts": {
            "confirmed": len(confirmed),
            "partial_payments": len(partial_payments),
            "suggested_candidates": len(suggested_candidates),
            "ambiguous": len(ambiguous),
            "unmatched_left": len(unmatched_left),
            "unmatched_right": len(unmatched_right),
        },
        "confirmed": _clean_group(confirmed),
        "partial_payments": _clean_group(partial_payments),
        "suggested_candidates": _clean_group(suggested_candidates),
        "ambiguous": _clean_group(ambiguous),
        "unmatched_left": [_clean_row(x) for x in unmatched_left],
        "unmatched_right": [_clean_row(x) for x in unmatched_right],
        "summary_fr": (
            f"Rapprochement terminé : {len(confirmed)} correspondance(s) confirmée(s), "
            f"{len(partial_payments)} règlement(s) partiel(s), {len(suggested_candidates)} candidat(s) unique(s), "
            f"{len(ambiguous)} cas ambigu(s), {len(unmatched_left)} non rapproché(s) côté {left_label} "
            f"et {len(unmatched_right)} côté {right_label}."
        ),
    }
