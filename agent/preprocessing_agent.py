"""Dedicated Preprocessing & Data Preparation Diagnostic Agent for VERA.

Inspects dataset structure, distributions, skewness, correlations, temporal continuity,
duplicates, missing values, outliers, and zero-value edge cases to generate a
scientifically justified, human-in-the-loop preprocessing plan.

Strictly read-only in Phase 1: never mutates the dataset silently; every action
is presented as an auditable proposal for explicit user approval or rejection.
"""
from __future__ import annotations

import hashlib
import json
from math import isfinite
import re
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd


from agent.preprocessing_revenue import (
    compute_business_kpis,
    compute_preview_token,
    detect_coherence_rule_suggestion,
    diagnose_granularity,
    evaluate_coherence_rule,
    evaluate_workspace_rules,
)


_ID_COL_RE = re.compile(
    r"(?:^id$|^id[_\s]|_id$|^code[_\s]|_code$|^ref[_\s]|_ref$|^num[_\s]|^numero[_\s]|^numéro[_\s])",
    re.IGNORECASE,
)
_ENTITY_COL_RE = re.compile(
    r"(?:client|customer|produit|product|commande|order|facture|invoice|user|utilisateur|"
    r"employe|employee|magasin|store|boutique|vendeur|seller|compte|account|patient|dossier)",
    re.IGNORECASE,
)
_UNIT_PRICE_RE = re.compile(r"(?:prix|price|tarif|cout|coût|cost)", re.IGNORECASE)


def _fmt_fr(value: Any, decimals: int = 2) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        return str(value)
    f = float(value)
    if not isfinite(f):
        return "—"
    if abs(f) >= 1000 and float(round(f, 0)).is_integer():
        return f"{f:,.0f}".replace(",", " ")
    if float(f).is_integer():
        return str(int(f))
    return f"{f:.{decimals}f}".replace(".", ",")


def _non_blank_key_series(series: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return (valid_mask, normalized_valid_keys) excluding NaN, empty, and whitespace-only keys."""
    notna = series.notna()
    stripped = series.where(notna, "").astype(str).str.strip()
    valid_mask = notna & (stripped != "")
    return valid_mask, stripped.loc[valid_mask]


def _key_duplicate_masks(series: pd.Series) -> dict[str, Any]:
    """Single source of truth for key-duplicate detection used by diagnose(), apply(), and metrics."""
    valid_mask, valid_keys = _non_blank_key_series(series)
    n_valid = int(valid_mask.sum())
    n_unique = int(valid_keys.nunique()) if n_valid > 0 else 0

    all_dup_mask = pd.Series(False, index=series.index, dtype=bool)
    drop_first_mask = pd.Series(False, index=series.index, dtype=bool)
    drop_last_mask = pd.Series(False, index=series.index, dtype=bool)

    if n_valid > 0:
        all_dup_mask.loc[valid_mask] = valid_keys.duplicated(keep=False)
        drop_first_mask.loc[valid_mask] = valid_keys.duplicated(keep="first")
        drop_last_mask.loc[valid_mask] = valid_keys.duplicated(keep="last")

    return {
        "valid_mask": valid_mask,
        "valid_count": n_valid,
        "missing_count": int((~valid_mask).sum()),
        "unique_count": n_unique,
        "uniqueness_ratio": (n_unique / n_valid) if n_valid > 0 else 0.0,
        "all_dup_mask": all_dup_mask,
        "drop_first_mask": drop_first_mask,
        "drop_last_mask": drop_last_mask,
        "flagged_rows": int(all_dup_mask.sum()),
        "removable_rows": int(drop_first_mask.sum()),
    }


def _is_continuous_time_series(frame: pd.DataFrame, profile: Mapping[str, Any]) -> bool:
    """Detect if the dataset tracks a single entity continuously over time (e.g. GDP/PIB, macro, sensor).

    Unique timestamps alone are not sufficient: independent transactions across different
    entities/customers/products or ambiguous structures must NOT be classified as continuous.
    """
    cols = list(profile.get("columns") or [])
    time_cols = [c["name"] for c in cols if c.get("role") == "time" and c["name"] in frame.columns]
    if not time_cols or len(frame) < 5:
        return False
    time_col = time_cols[0]
    t_series = pd.to_datetime(frame[time_col], errors="coerce").dropna()
    if len(t_series) < 5:
        return False
    if (t_series.nunique() / len(t_series)) < 0.95:
        return False

    # Check profile and frame columns to verify we follow a single entity (no varying entity/ID/dimension)
    col_roles = {str(c.get("name")): str(c.get("role") or "") for c in cols}
    col_uniques = {
        str(c.get("name")): c.get("unique_count")
        for c in cols
        if isinstance(c.get("unique_count"), int)
    }

    for col in frame.columns:
        cname = str(col)
        if cname == time_col:
            continue
        role = col_roles.get(cname, "")
        non_null = frame[col].dropna()
        n_unique = col_uniques.get(cname)
        if n_unique is None:
            n_unique = int(non_null.nunique()) if not non_null.empty else 0

        # Any identifier or entity column with >1 distinct values indicates multi-entity/transactional data
        if (_ID_COL_RE.search(cname) or _ENTITY_COL_RE.search(cname)) and n_unique > 1:
            return False

        # Any non-measure column (dimension / ignore / text) with >1 distinct values makes single-entity series ambiguous
        if role != "measure":
            if n_unique > 1:
                return False

    return True


def _knn_impute_column(frame: pd.DataFrame, target_col: str, k: int = 5) -> pd.Series:
    """Fast deterministic pure-NumPy batched KNN imputation on standardized numeric predictors."""
    target = pd.to_numeric(frame[target_col], errors="coerce")
    missing_mask = target.isna()
    if not bool(missing_mask.any()):
        return target

    num_cols = [
        c
        for c in frame.columns
        if c != target_col and pd.api.types.is_numeric_dtype(frame[c])
    ]
    if not num_cols:
        return target.fillna(float(target.median()))

    feat_df = frame[num_cols].apply(pd.to_numeric, errors="coerce")
    feat_df = feat_df.fillna(feat_df.median())
    valid_cols = [
        c for c in feat_df.columns if feat_df[c].notna().all() and float(feat_df[c].std() or 0) > 0
    ]
    if not valid_cols:
        return target.fillna(float(target.median()))

    mat = feat_df[valid_cols].to_numpy(dtype=float)
    means = mat.mean(axis=0)
    stds = mat.std(axis=0)
    stds[stds == 0] = 1.0
    mat_norm = (mat - means) / stds

    obs_mask = ~missing_mask.to_numpy()
    if int(obs_mask.sum()) < 2:
        return target.fillna(float(target.median()))

    obs_X = mat_norm[obs_mask]
    obs_y = target.to_numpy(dtype=float)[obs_mask]
    miss_X = mat_norm[~obs_mask]

    k_eff = min(max(1, int(k)), len(obs_y))
    # Cap reference pool deterministically if huge so pure-NumPy batched KNN stays <150ms
    if len(obs_X) > 4000:
        step = max(1, len(obs_X) // 4000)
        obs_X_ref = obs_X[::step]
        obs_y_ref = obs_y[::step]
    else:
        obs_X_ref = obs_X
        obs_y_ref = obs_y

    obs_sq = np.sum(obs_X_ref * obs_X_ref, axis=1)
    imputed_vals = np.empty(len(miss_X), dtype=float)
    chunk_size = 256
    for start in range(0, len(miss_X), chunk_size):
        end = min(start + chunk_size, len(miss_X))
        block = miss_X[start:end]
        block_sq = np.sum(block * block, axis=1, keepdims=True)
        dists = block_sq + obs_sq[None, :] - 2.0 * (block @ obs_X_ref.T)
        if k_eff == 1:
            nearest = np.argmin(dists, axis=1)
            imputed_vals[start:end] = obs_y_ref[nearest]
        else:
            part = np.argpartition(dists, kth=k_eff - 1, axis=1)[:, :k_eff]
            imputed_vals[start:end] = np.median(obs_y_ref[part], axis=1)

    result = target.copy()
    result.loc[missing_mask] = imputed_vals
    return result


def _snapshot_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    rows = int(len(frame))
    cols = int(len(frame.columns))
    total_cells = rows * cols
    missing_cells = int(frame.isna().sum().sum()) if total_cells else 0
    completeness = round(((total_cells - missing_cells) / total_cells) * 100.0, 2) if total_cells else 100.0
    exact_dups = int(frame.duplicated().sum()) if rows else 0
    key_dups = 0
    if rows >= 20:
        for col in frame.columns:
            if not _ID_COL_RE.search(str(col)):
                continue
            info = _key_duplicate_masks(frame[col])
            if info["valid_count"] >= 10:
                ratio = info["uniqueness_ratio"]
                if 0.90 <= ratio < 1.0:
                    key_dups = max(key_dups, info["removable_rows"])
    dup_rows = max(exact_dups, key_dups)
    score = 100
    score -= min(40, int((100.0 - completeness) * 1.5))
    if dup_rows > 0:
        score -= min(20, max(5, int((dup_rows / max(1, rows)) * 100)))
    score = max(10, min(100, score))
    return {
        "row_count": rows,
        "column_count": cols,
        "missing_cells": missing_cells,
        "completeness_percent": completeness,
        "duplicate_rows": dup_rows,
        "quality_score": score,
    }


def _best_numeric_correlation(
    frame: pd.DataFrame,
    target_col: str,
    numeric_cols: list[str],
) -> tuple[str | None, float]:
    others = [c for c in numeric_cols if c != target_col]
    if not others:
        return None, 0.0
    best_col: str | None = None
    best_abs_r = 0.0
    s_target = pd.to_numeric(frame[target_col], errors="coerce")
    for col in others:
        s_other = pd.to_numeric(frame[col], errors="coerce")
        valid = s_target.notna() & s_other.notna()
        if int(valid.sum()) < 10:
            continue
        r = s_target[valid].corr(s_other[valid])
        if pd.notna(r) and isfinite(float(r)) and abs(float(r)) > best_abs_r:
            best_abs_r = abs(float(r))
            best_col = col
    return best_col, round(best_abs_r, 2)


class PreprocessingAgent:
    """Specialized diagnostic agent proposing human-approved preprocessing strategies."""

    agent_name = "SANA — Agent de préparation et de contrôle des données"
    version = "1.0.0"

    def diagnose(
        self,
        frame: pd.DataFrame,
        profile: Mapping[str, Any],
        *,
        workspace_rules: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        row_count = int(len(frame))
        col_count = int(len(frame.columns))
        columns = list(profile.get("columns") or [])
        numeric_cols = [
            c["name"]
            for c in columns
            if c.get("role") == "measure"
            and c["name"] in frame.columns
            and not pd.api.types.is_bool_dtype(frame[c["name"]])
        ]
        is_time_series = _is_continuous_time_series(frame, profile)

        proposals: list[dict[str, Any]] = []
        proposal_idx = 1

        def add_proposal(item: dict[str, Any]) -> None:
            nonlocal proposal_idx
            item["id"] = f"prep-{proposal_idx:02d}"
            proposal_idx += 1
            proposals.append(item)

        # 1. Exact duplicate rows
        exact_dups = int(frame.duplicated().sum()) if row_count > 0 else 0
        if exact_dups > 0:
            rate_pct = round((exact_dups / max(1, row_count)) * 100.0, 2)
            add_proposal(
                {
                    "category": "duplicates",
                    "category_label": "Doublons exacts",
                    "column": None,
                    "severity": "high" if rate_pct >= 1.0 or exact_dups >= 10 else "medium",
                    "affected_rows": exact_dups,
                    "affected_percent": rate_pct,
                    "title": f"{exact_dups} ligne(s) strictement identique(s) détectée(s)",
                    "diagnosis_fr": (
                        f"{exact_dups} ligne(s) ({_fmt_fr(rate_pct)} % du fichier) sont des copies exactes "
                        "sur l'ensemble des colonnes, ce qui gonfle artificiellement les totaux."
                    ),
                    "recommended_method": "drop_exact_duplicates",
                    "rationale_fr": (
                        "La suppression des doublons exacts en conservant la première occurrence élimine "
                        "le double comptage sans perte d'information réelle."
                    ),
                    "options": [
                        {
                            "key": "drop_exact_duplicates",
                            "label": "Supprimer les doublons exacts (garder la 1re ligne)",
                            "pros_fr": "Élimine immédiatement les doubles comptages.",
                            "recommended": True,
                        },
                        {
                            "key": "keep_as_is",
                            "label": "Conserver tel quel (ne rien modifier)",
                            "pros_fr": "Utile si des lignes identiques représentent de vrais événements répétés.",
                            "recommended": False,
                        },
                    ],
                    "stats": {"exact_duplicates": exact_dups},
                }
            )

        # 2. Primary-key / identifier duplicates (e.g. ID_Commande)
        if row_count >= 20:
            for col in frame.columns:
                cname = str(col)
                if not _ID_COL_RE.search(cname):
                    continue
                if f"{cname}_doublon" in frame.columns:
                    continue
                key_info = _key_duplicate_masks(frame[col])
                n_valid = key_info["valid_count"]
                if n_valid < 10:
                    continue
                n_unique = key_info["unique_count"]
                ratio = key_info["uniqueness_ratio"]
                if 0.90 <= ratio < 1.0:
                    removable_rows = key_info["removable_rows"]
                    flagged_rows = key_info["flagged_rows"]
                    missing_keys = key_info["missing_count"]
                    rate_pct = round((removable_rows / max(1, row_count)) * 100.0, 2)
                    missing_note = (
                        f" Les {missing_keys} ligne(s) sans identifiant sont exclues de la détection et seront conservées intactes."
                        if missing_keys > 0
                        else ""
                    )
                    add_proposal(
                        {
                            "category": "duplicates",
                            "category_label": "Doublons d'identifiant",
                            "column": cname,
                            "severity": "high",
                            "affected_rows": removable_rows,
                            "affected_percent": rate_pct,
                            "title": f"{removable_rows} doublon(s) sur la clé « {cname} » ({flagged_rows} ligne(s) concernée(s))",
                            "diagnosis_fr": (
                                f"La colonne « {cname} » ressemble à un identifiant ({_fmt_fr(ratio * 100)} % "
                                f"de valeurs distinctes sur {n_valid} identifiants renseignés) : {flagged_rows} ligne(s) "
                                f"partagent un identifiant répété ({removable_rows} ligne(s) excédentaire(s) en cas de suppression).{missing_note}"
                            ),
                            "recommended_method": "flag_duplicate_key",
                            "rationale_fr": (
                                "L'unicité de cette colonne est supposée d'après son nom et son taux de valeurs distinctes : "
                                "un même identifiant (ex. numéro de commande) peut légitimement correspondre à plusieurs articles. "
                                f"« Conserver et signaler » marque les {flagged_rows} ligne(s) concernée(s) sans suppression, "
                                f"tandis que garder la 1re ou la dernière occurrence supprime {removable_rows} ligne(s)."
                            ),
                            "options": [
                                {
                                    "key": "flag_duplicate_key",
                                    "label": f"Conserver et signaler dans une colonne drapeau ({flagged_rows} ligne(s) marquée(s))",
                                    "pros_fr": "Aucune suppression — idéal tant que l'unicité de la clé n'est pas confirmée.",
                                    "recommended": True,
                                },
                                {
                                    "key": "deduplicate_key_keep_first",
                                    "label": f"Dédupliquer sur « {cname} » : garder la 1re occurrence ({removable_rows} ligne(s) supprimée(s))",
                                    "pros_fr": "Restaure l'unicité tout en conservant les lignes sans identifiant.",
                                    "recommended": False,
                                },
                                {
                                    "key": "deduplicate_key_keep_last",
                                    "label": f"Dédupliquer sur « {cname} » : garder la dernière occurrence ({removable_rows} ligne(s) supprimée(s))",
                                    "pros_fr": "Préférable si les lignes les plus récentes remplacent les anciennes.",
                                    "recommended": False,
                                },
                            ],
                            "stats": {
                                "unique_count": n_unique,
                                "duplicate_key_count": removable_rows,
                                "removable_rows": removable_rows,
                                "flagged_rows": flagged_rows,
                                "excluded_missing_keys": missing_keys,
                                "uniqueness_percent": round(ratio * 100.0, 2),
                            },
                        }
                    )

        # 3. Missing values (numeric & categorical, including completely empty measures)
        empty_measure_cols: list[str] = []
        for col_meta in columns:
            cname = str(col_meta.get("name") or "")
            if cname not in frame.columns or col_meta.get("role") == "ignore":
                continue
            series = frame[cname]
            role = str(col_meta.get("role") or "dimension")

            if role == "measure" and not pd.api.types.is_bool_dtype(series):
                blank_mask = series.isna() | (series.astype(str).str.strip() == "")
                numeric_series = pd.to_numeric(series, errors="coerce")
                non_null = numeric_series.dropna()
                missing_cnt = int(blank_mask.sum()) if non_null.empty else int(numeric_series.isna().sum())
                if missing_cnt <= 0:
                    continue
                rate_pct = round((missing_cnt / max(1, row_count)) * 100.0, 2)

                # Completely empty numeric/measure column (even if imported with text/object dtype)
                if non_null.empty and row_count > 0:
                    empty_measure_cols.append(cname)
                    add_proposal(
                        {
                            "category": "empty_measure",
                            "category_label": "Colonne numérique vide",
                            "column": cname,
                            "severity": "high",
                            "affected_rows": row_count,
                            "affected_percent": 100.0,
                            "title": f"La colonne « {cname} » est entièrement vide ({row_count} lignes, 100 %)",
                            "diagnosis_fr": (
                                f"La colonne « {cname} » est vide pour les {row_count} lignes (100 %). "
                                "Aucune valeur observée n'est disponible dans le fichier."
                            ),
                            "recommended_method": "keep_as_is",
                            "rationale_fr": (
                                "En l'absence totale de valeur observée, aucune imputation chiffrée ne peut être "
                                "calculée de manière fiable. Conservez cette colonne et complétez les valeurs "
                                "manquantes directement depuis votre source."
                            ),
                            "options": [
                                {
                                    "key": "keep_as_is",
                                    "label": "Conserver la colonne et compléter les valeurs depuis la source",
                                    "pros_fr": "Évite d'inventer des chiffres en l'absence totale de données observées.",
                                    "recommended": True,
                                },
                            ],
                            "stats": {
                                "missing_count": row_count,
                                "observed_count": 0,
                                "missing_percent": 100.0,
                            },
                        }
                    )
                    continue
            else:
                missing_cnt = int(series.isna().sum())
                if missing_cnt <= 0:
                    continue
                rate_pct = round((missing_cnt / max(1, row_count)) * 100.0, 2)

            if role == "measure" and not pd.api.types.is_bool_dtype(series) and not pd.to_numeric(series, errors="coerce").dropna().empty:
                non_null = pd.to_numeric(series, errors="coerce").dropna().astype(float)
                med_val = float(non_null.median())
                mean_val = float(non_null.mean())
                skew_raw = float(non_null.skew()) if len(non_null) >= 3 else 0.0
                skew_val = skew_raw if isfinite(skew_raw) else 0.0
                q1, q3 = float(non_null.quantile(0.25)), float(non_null.quantile(0.75))
                iqr = q3 - q1
                outlier_cnt = int(((non_null < q1 - 1.5 * iqr) | (non_null > q3 + 1.5 * iqr)).sum()) if iqr > 0 else 0
                best_corr_col, best_corr_r = _best_numeric_correlation(frame, cname, numeric_cols)

                # Decide recommended strategy scientifically (preferring median over mean by default)
                if is_time_series and rate_pct <= 25.0:
                    rec_method = "linear_interpolation"
                    rationale = (
                        f"Votre fichier présente une structure de série temporelle continue : "
                        f"l'interpolation linéaire préserve la continuité entre les périodes encadrantes "
                        f"(idéal pour des séries comme PIB, cours ou ventes agrégées). "
                        f"La médiane ({_fmt_fr(med_val)}) reste disponible en alternative robuste."
                    )
                elif best_corr_col and best_corr_r >= 0.45 and row_count <= 50_000:
                    rec_method = "knn_imputation"
                    rationale = (
                        f"« {cname} » est fortement corrélée à « {best_corr_col} » (|r| = {_fmt_fr(best_corr_r)}) : "
                        f"l'imputation par k plus proches voisins (KNN, k=5) exploite cette relation pour estimer "
                        f"chaque valeur manquante plus finement qu'une constante, tandis que la médiane "
                        f"({_fmt_fr(med_val)}) offre une alternative simple et robuste."
                    )
                else:
                    rec_method = "impute_median"
                    skew_note = (
                        f"distribution asymétrique (skewness = {_fmt_fr(skew_val)})"
                        if abs(skew_val) >= 0.5
                        else f"{outlier_cnt} valeur(s) extrême(s)"
                        if outlier_cnt > 0
                        else "meilleure robustesse statistique face aux valeurs extrêmes"
                    )
                    rationale = (
                        f"La médiane ({_fmt_fr(med_val)}) est recommandée plutôt que la moyenne ({_fmt_fr(mean_val)}) "
                        f"pour « {cname} » ({skew_note}). Elle préserve la tendance centrale sans être tirée par les extrêmes."
                    )

                options = [
                    {
                        "key": "impute_median",
                        "label": f"Remplacer par la médiane ({_fmt_fr(med_val)})",
                        "pros_fr": "Robuste aux valeurs aberrantes et aux distributions asymétriques.",
                        "recommended": rec_method == "impute_median",
                    },
                    {
                        "key": "knn_imputation",
                        "label": "Imputation par k plus proches voisins (KNN, k=5)",
                        "pros_fr": (
                            f"Utilise les variables corrélées (ex. « {best_corr_col} », |r| = {_fmt_fr(best_corr_r)}) pour estimer localement."
                            if best_corr_col
                            else "Estime chaque valeur manquante à partir des observations les plus similaires."
                        ),
                        "recommended": rec_method == "knn_imputation",
                    },
                    {
                        "key": "linear_interpolation",
                        "label": "Interpolation linéaire (séries temporelles / continues)",
                        "pros_fr": "Reconstruit les trous en suivant la progression chronologique (ex. PIB, courbes).",
                        "recommended": rec_method == "linear_interpolation",
                    },
                    {
                        "key": "impute_mean",
                        "label": f"Remplacer par la moyenne ({_fmt_fr(mean_val)})",
                        "pros_fr": "Conserve la moyenne globale (pertinent uniquement si distribution symétrique sans outliers).",
                        "recommended": rec_method == "impute_mean",
                    },
                    {
                        "key": "drop_rows",
                        "label": f"Supprimer les {missing_cnt} ligne(s) incomplète(s)",
                        "pros_fr": "Aucune valeur estimée (recommandé seulement si le taux de manque est faible).",
                        "recommended": False,
                    },
                ]

                add_proposal(
                    {
                        "category": "missing_numeric",
                        "category_label": "Valeurs manquantes (numérique)",
                        "column": cname,
                        "severity": "high" if rate_pct >= 5.0 else "medium",
                        "affected_rows": missing_cnt,
                        "affected_percent": rate_pct,
                        "title": f"{missing_cnt} valeur(s) manquante(s) dans « {cname} » ({_fmt_fr(rate_pct)} %)",
                        "diagnosis_fr": (
                            f"La variable numérique « {cname} » comporte {missing_cnt} cellule(s) vide(s) "
                            f"({_fmt_fr(rate_pct)} %). Médiane = {_fmt_fr(med_val)}, Moyenne = {_fmt_fr(mean_val)}, "
                            f"Asymétrie = {_fmt_fr(skew_val)}."
                        ),
                        "recommended_method": rec_method,
                        "rationale_fr": rationale,
                        "options": options,
                        "stats": {
                            "missing_count": missing_cnt,
                            "median": round(med_val, 3),
                            "mean": round(mean_val, 3),
                            "skewness": round(skew_val, 3),
                            "best_correlated_column": best_corr_col,
                            "best_correlation": best_corr_r,
                        },
                    }
                )
            else:
                non_null = series.dropna().astype(str).str.strip()
                non_null = non_null[non_null != ""]
                top_val = str(non_null.value_counts().index[0]) if not non_null.empty else "Inconnu"
                top_share = (
                    round((int(non_null.value_counts().iloc[0]) / len(non_null)) * 100.0, 1)
                    if not non_null.empty
                    else 0.0
                )
                rec_cat = "fill_unknown" if rate_pct >= 2.0 else "impute_mode"
                rationale = (
                    f"Avec {_fmt_fr(rate_pct)} % de cellules vides dans « {cname} », créer une catégorie explicite "
                    "« Non renseigné » évite de gonfler artificiellement la modalité majoritaire."
                    if rec_cat == "fill_unknown"
                    else f"Le taux de valeurs manquantes est très faible ({_fmt_fr(rate_pct)} %) : "
                    f"le remplacement par le mode (« {top_val} », {_fmt_fr(top_share)} % des cas) ou par "
                    "« Non renseigné » a un impact minimal sur la distribution."
                )
                add_proposal(
                    {
                        "category": "missing_categorical",
                        "category_label": "Valeurs manquantes (catégorie)",
                        "column": cname,
                        "severity": "medium" if rate_pct >= 1.0 else "info",
                        "affected_rows": missing_cnt,
                        "affected_percent": rate_pct,
                        "title": f"{missing_cnt} cellule(s) vide(s) dans « {cname} » ({_fmt_fr(rate_pct)} %)",
                        "diagnosis_fr": (
                            f"La dimension « {cname} » contient {missing_cnt} valeur(s) absente(s). "
                            f"Modalité la plus fréquente : « {top_val} » ({_fmt_fr(top_share)} %)."
                        ),
                        "recommended_method": rec_cat,
                        "rationale_fr": rationale,
                        "options": [
                            {
                                "key": "fill_unknown",
                                "label": "Remplacer par « Non renseigné »",
                                "pros_fr": "Préserve l'information de manque sans biaiser les autres catégories.",
                                "recommended": rec_cat == "fill_unknown",
                            },
                            {
                                "key": "impute_mode",
                                "label": f"Remplacer par le mode (« {top_val} »)",
                                "pros_fr": "Conserve exactement l'ensemble des catégories existantes.",
                                "recommended": rec_cat == "impute_mode",
                            },
                            {
                                "key": "drop_rows",
                                "label": f"Supprimer les {missing_cnt} ligne(s) incomplète(s)",
                                "pros_fr": "Écarte les lignes sans inventer de catégorie.",
                                "recommended": False,
                            },
                        ],
                        "stats": {
                            "missing_count": missing_cnt,
                            "mode": top_val,
                            "mode_share_percent": top_share,
                        },
                    }
                )

        # 4. Outliers & Edge values on numeric columns
        for cname in numeric_cols:
            if pd.api.types.is_bool_dtype(frame[cname]):
                continue
            non_null = pd.to_numeric(frame[cname], errors="coerce").dropna().astype(float)
            if len(non_null) < 20:
                continue
            q1 = float(non_null.quantile(0.25))
            q3 = float(non_null.quantile(0.75))
            iqr = q3 - q1
            if iqr > 0:
                low_fence = q1 - 1.5 * iqr
                high_fence = q3 + 1.5 * iqr
                low_out = int((non_null < low_fence).sum())
                high_out = int((non_null > high_fence).sum())
                total_out = low_out + high_out
                out_pct = round((total_out / len(non_null)) * 100.0, 2)
                neg_cnt = int((non_null < 0).sum())

                if total_out > 0 and (total_out >= 10 or out_pct >= 0.5) and f"{cname}_outlier" not in frame.columns:
                    extra_neg = (
                        f" (dont {neg_cnt} valeur(s) négative(s), ex. retours ou avoirs)"
                        if neg_cnt > 0
                        else ""
                    )
                    add_proposal(
                        {
                            "category": "outliers",
                            "category_label": "Valeurs aberrantes (IQR)",
                            "column": cname,
                            "severity": "medium" if out_pct >= 2.0 else "info",
                            "affected_rows": total_out,
                            "affected_percent": out_pct,
                            "title": f"{total_out} valeur(s) extrême(s) dans « {cname} » ({_fmt_fr(out_pct)} %)",
                            "diagnosis_fr": (
                                f"Selon la règle robuste de Tukey (IQR), {total_out} observation(s) sortent de "
                                f"l'intervalle [{_fmt_fr(low_fence)} ; {_fmt_fr(high_fence)}] "
                                f"(min = {_fmt_fr(float(non_null.min()))}, max = {_fmt_fr(float(non_null.max()))}){extra_neg}."
                            ),
                            "recommended_method": "flag_outliers",
                            "rationale_fr": (
                                "Dans des données métier (ventes, quantités, montants), les valeurs extrêmes "
                                "correspondent souvent à de vraies grosses commandes ou des retours. Les marquer "
                                "dans une colonne dédiée plutôt que les supprimer préserve la vérité comptable."
                            ),
                            "options": [
                                {
                                    "key": "flag_outliers",
                                    "label": f"Conserver et créer une colonne drapeau « {cname}_outlier »",
                                    "pros_fr": "Permet d'analyser avec ou sans extrêmes sans perdre de données réelles.",
                                    "recommended": True,
                                },
                                {
                                    "key": "winsorize_iqr",
                                    "label": f"Écrêter (Winsorisation) aux bornes [{_fmt_fr(low_fence)} ; {_fmt_fr(high_fence)}]",
                                    "pros_fr": "Réduit l'influence des pics extrêmes sur les régressions et moyennes.",
                                    "recommended": False,
                                },
                                {
                                    "key": "drop_outliers",
                                    "label": "Supprimer les lignes aberrantes",
                                    "pros_fr": "À réserver aux erreurs de saisie confirmées.",
                                    "recommended": False,
                                },
                            ],
                            "stats": {
                                "outlier_count": total_out,
                                "lower_fence": round(low_fence, 2),
                                "upper_fence": round(high_fence, 2),
                                "min": round(float(non_null.min()), 2),
                                "max": round(float(non_null.max()), 2),
                                "negative_count": neg_cnt,
                            },
                        }
                    )

            # Zero-value check on price / unit-cost columns (division-by-zero risk)
            if _UNIT_PRICE_RE.search(cname) and f"{cname}_est_zero" not in frame.columns:
                zero_cnt = int((non_null == 0).sum())
                if zero_cnt > 0:
                    z_pct = round((zero_cnt / len(non_null)) * 100.0, 2)
                    add_proposal(
                        {
                            "category": "domain_check",
                            "category_label": "Contrôle métier (valeurs nulles)",
                            "column": cname,
                            "severity": "info",
                            "affected_rows": zero_cnt,
                            "affected_percent": z_pct,
                            "title": f"{zero_cnt} ligne(s) à 0,00 dans « {cname} »",
                            "diagnosis_fr": (
                                f"« {cname} » contient {zero_cnt} valeur(s) exactement égale(s) à 0 ({_fmt_fr(z_pct)} %), "
                                "ce qui peut provoquer des divisions par zéro ou indiquer des articles offerts / anomalies de tarif."
                            ),
                            "recommended_method": "flag_zero_values",
                            "rationale_fr": (
                                "Marquer ces lignes permet de vérifier s'il s'agit de promotions légitimes (gratuités) "
                                "ou d'erreurs de catalogue avant tout calcul de marge ou de ratio."
                            ),
                            "options": [
                                {
                                    "key": "flag_zero_values",
                                    "label": "Conserver et signaler dans un rapport d'audit",
                                    "pros_fr": "Évite de supprimer des offres gratuites légitimes.",
                                    "recommended": True,
                                },
                                {
                                    "key": "replace_zero_with_median",
                                    "label": f"Remplacer les zéros par la médiane hors-zéro ({_fmt_fr(float(non_null[non_null > 0].median()))})",
                                    "pros_fr": "Corrige les prix manquants encodés en 0.",
                                    "recommended": False,
                                },
                                {
                                    "key": "drop_zero_rows",
                                    "label": f"Exclure les {zero_cnt} ligne(s) à 0",
                                    "pros_fr": "Élimine tout risque de division par zéro.",
                                    "recommended": False,
                                },
                            ],
                            "stats": {"zero_count": zero_cnt},
                        }
                    )

        # Sort by severity (high -> medium -> info)
        sev_order = {"high": 0, "medium": 1, "info": 2}
        proposals.sort(key=lambda p: (sev_order.get(p["severity"], 3), -p["affected_rows"]))

        high_count = sum(1 for p in proposals if p["severity"] == "high")
        medium_count = sum(1 for p in proposals if p["severity"] == "medium")
        info_count = sum(1 for p in proposals if p["severity"] == "info")

        empty_alert = ""
        if empty_measure_cols:
            cols_txt = ", ".join(f"« {c} »" for c in empty_measure_cols)
            empty_alert = f" Alerte : colonne(s) numérique(s) entièrement vide(s) ({cols_txt}) à compléter depuis la source."

        summary_fr = (
            "Votre jeu de données est déjà très propre : aucune anomalie majeure de pré-traitement détectée."
            if not proposals
            else (
                f"SANA a détecté {len(proposals)} point(s) d'amélioration "
                f"({high_count} prioritaire(s), {medium_count} modéré(s), {info_count} contrôle(s) métier).{empty_alert} "
                "Examinez chaque proposition ci-dessous et approuvez ou ajustez la méthode souhaitée."
            )
        )

        granularity_diag = diagnose_granularity(frame, profile)
        coherence_suggestion = detect_coherence_rule_suggestion(frame, profile)
        rules_eval = (
            evaluate_workspace_rules(frame, profile, workspace_rules)
            if workspace_rules is not None
            else {"recognized": [], "suspended": [], "recognized_count": 0, "suspended_count": 0}
        )

        return {
            "agent": self.agent_name,
            "version": self.version,
            "mode": "human_in_the_loop",
            "dataset_structure": {
                "row_count": row_count,
                "column_count": col_count,
                "is_continuous_time_series": is_time_series,
                "numeric_column_count": len(numeric_cols),
            },
            "granularity": granularity_diag,
            "coherence_suggestion": coherence_suggestion,
            "workspace_rules": rules_eval,
            "counts": {
                "total": len(proposals),
                "high": high_count,
                "medium": medium_count,
                "info": info_count,
            },
            "summary_fr": summary_fr,
            "proposals": proposals,
        }

    def simulate(
        self,
        frame: pd.DataFrame,
        profile: Mapping[str, Any],
        actions: Sequence[Mapping[str, Any]],
        *,
        granularity_config: Mapping[str, Any] | None = None,
        coherence_rule: Mapping[str, Any] | None = None,
        rule_versions_used: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Simulate the exact ordered plan using apply() without mutating the source DataFrame."""
        _, report = self.apply(
            frame,
            profile,
            actions,
            granularity_config=granularity_config,
            coherence_rule=coherence_rule,
            rule_versions_used=rule_versions_used,
        )
        before_kpis = {k["key"]: k for k in report["business_kpis_before"]}
        kpi_deltas: list[dict[str, Any]] = []
        for after_kpi in report["business_kpis_after"]:
            b = before_kpis.get(after_kpi["key"])
            b_val = b["value"] if b else None
            a_val = after_kpi["value"]
            delta = (
                round(float(a_val) - float(b_val), 2)
                if isinstance(b_val, (int, float)) and isinstance(a_val, (int, float))
                else 0.0
            )
            kpi_deltas.append(
                {
                    "key": after_kpi["key"],
                    "label": after_kpi["label"],
                    "before_value": b_val,
                    "before_formatted": b["formatted"] if b else "—",
                    "after_value": a_val,
                    "after_formatted": after_kpi["formatted"],
                    "delta": delta,
                    "unit": after_kpi.get("unit", ""),
                    "formula_fr": after_kpi["formula_fr"],
                    "aggregation_level_fr": after_kpi["aggregation_level_fr"],
                }
            )
        total_cells_changed = sum(int(s.get("cells_changed", 0)) for s in report["steps"])
        rows_delta = int(report["after"]["row_count"]) - int(report["before"]["row_count"])
        return {
            "mode": "simulation",
            "preview_token": report["preview_token"],
            "before": report["before"],
            "after": report["after"],
            "rows_delta": rows_delta,
            "total_cells_changed": total_cells_changed,
            "steps": report["steps"],
            "business_kpis_before": report["business_kpis_before"],
            "business_kpis_after": report["business_kpis_after"],
            "kpi_deltas": kpi_deltas,
            "rule_versions_used": report["rule_versions_used"],
            "summary_fr": (
                f"Simulation terminée ({len(report['steps'])} action(s)) : "
                f"{report['before']['row_count']} → {report['after']['row_count']} ligne(s), "
                f"{total_cells_changed} cellule(s) modifiée(s) ou marquée(s). "
                "Aucune modification n'a encore été enregistrée."
            ),
        }

    def apply(
        self,
        frame: pd.DataFrame,
        profile: Mapping[str, Any],
        actions: Sequence[Mapping[str, Any]],
        *,
        granularity_config: Mapping[str, Any] | None = None,
        coherence_rule: Mapping[str, Any] | None = None,
        rule_versions_used: Sequence[Mapping[str, Any]] | None = None,
        expected_preview_token: str | None = None,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        """Deterministically execute an explicitly user-approved preprocessing plan."""
        preview_token = compute_preview_token(
            frame, actions, granularity_config=granularity_config, coherence_rule=coherence_rule
        )
        preview_recomputed = bool(expected_preview_token and expected_preview_token != preview_token)
        before = _snapshot_metrics(frame)
        business_kpis_before = compute_business_kpis(frame, profile, granularity_config=granularity_config)
        df = frame.copy(deep=True)
        cols_meta = profile.get("columns") or []
        time_col = next(
            (c["name"] for c in cols_meta if c.get("role") == "time" and c["name"] in df.columns),
            None,
        )

        steps: list[dict[str, Any]] = []

        for raw_act in actions:
            method = str(raw_act.get("method") or "").strip()
            col = raw_act.get("column")
            col_name = str(col) if col is not None and str(col).strip() else None
            if not method or method == "keep_as_is":
                continue

            rows_before = int(len(df))
            cells_changed = 0
            summary_fr = ""
            provenance = "structural"

            if method == "reconstruct_by_formula":
                rule_cfg = raw_act.get("rule") or coherence_rule
                if isinstance(rule_cfg, Mapping):
                    eval_res = evaluate_coherence_rule(df, rule_cfg)
                    recs = eval_res["reconstructions"]
                    applied_recs = 0
                    for rec in recs:
                        tcol = rec["target_column"]
                        ridx = rec["row_index"]
                        if tcol in df.columns and ridx in df.index:
                            if not pd.api.types.is_numeric_dtype(df[tcol]):
                                df[tcol] = pd.to_numeric(df[tcol], errors="coerce")
                            df.at[ridx, tcol] = float(rec["proposed_value"])
                            applied_recs += 1
                    cells_changed = applied_recs
                    provenance = "formula"
                    und_n = eval_res["undetermined_count"]
                    extra_und = f" ({und_n} ligne(s) indéterminée(s) conservée(s) vide(s))" if und_n > 0 else ""
                    summary_fr = (
                        f"{applied_recs} valeur(s) reconstruite(s) par formule déterministe "
                        f"({eval_res['formula_fr']}){extra_und}."
                    )

            elif method == "drop_exact_duplicates":
                df = df.drop_duplicates(keep="first").reset_index(drop=True)
                removed = rows_before - int(len(df))
                summary_fr = f"{removed} doublon(s) exact(s) supprimé(s)."

            elif method in {"deduplicate_key_keep_first", "deduplicate_key_keep_last"} and col_name in df.columns:
                keep_mode = "first" if method.endswith("first") else "last"
                key_info = _key_duplicate_masks(df[col_name])
                drop_mask = key_info["drop_first_mask"] if keep_mode == "first" else key_info["drop_last_mask"]
                df = df.loc[~drop_mask].reset_index(drop=True)
                removed = rows_before - int(len(df))
                missing_preserved = key_info["missing_count"]
                extra_missing = (
                    f" ({missing_preserved} ligne(s) sans identifiant conservée(s))"
                    if missing_preserved > 0
                    else ""
                )
                summary_fr = (
                    f"{removed} doublon(s) supprimé(s) sur « {col_name} » "
                    f"(conservation : {keep_mode}){extra_missing}."
                )

            elif method == "flag_duplicate_key" and col_name in df.columns:
                flag_col = f"{col_name}_doublon"
                key_info = _key_duplicate_masks(df[col_name])
                df[flag_col] = key_info["all_dup_mask"]
                flagged = int(df[flag_col].sum())
                cells_changed = flagged
                summary_fr = f"Colonne drapeau « {flag_col} » ajoutée ({flagged} ligne(s) marquée(s))."

            elif method == "impute_median" and col_name in df.columns:
                series = pd.to_numeric(df[col_name], errors="coerce")
                missing_n = int(series.isna().sum())
                if missing_n > 0 and series.notna().any():
                    med = float(series.median())
                    df[col_name] = series.fillna(med)
                    cells_changed = missing_n
                    summary_fr = f"{missing_n} valeur(s) manquante(s) de « {col_name} » remplacée(s) par la médiane ({_fmt_fr(med)})."

            elif method == "impute_mean" and col_name in df.columns:
                series = pd.to_numeric(df[col_name], errors="coerce")
                missing_n = int(series.isna().sum())
                if missing_n > 0 and series.notna().any():
                    mean_v = float(series.mean())
                    df[col_name] = series.fillna(mean_v)
                    cells_changed = missing_n
                    summary_fr = f"{missing_n} valeur(s) manquante(s) de « {col_name} » remplacée(s) par la moyenne ({_fmt_fr(mean_v)})."

            elif method == "linear_interpolation" and col_name in df.columns:
                series = pd.to_numeric(df[col_name], errors="coerce")
                missing_before = int(series.isna().sum())
                if missing_before > 0 and int(series.notna().sum()) >= 2:
                    result = series.copy()
                    if time_col and time_col in df.columns:
                        ts = pd.to_datetime(df[time_col], errors="coerce")
                        valid_obs = series.notna() & ts.notna()
                        if int(valid_obs.sum()) >= 2:
                            obs_t = ts.loc[valid_obs].astype("int64").to_numpy(dtype=np.float64)
                            obs_y = series.loc[valid_obs].to_numpy(dtype=np.float64)
                            order = np.argsort(obs_t, kind="mergesort")
                            obs_t_sorted = obs_t[order]
                            obs_y_sorted = obs_y[order]
                            uniq_t, inv = np.unique(obs_t_sorted, return_inverse=True)
                            if len(uniq_t) < len(obs_t_sorted):
                                uniq_y = np.bincount(inv, weights=obs_y_sorted) / np.bincount(inv)
                            else:
                                uniq_y = obs_y_sorted
                            to_fill = series.isna() & ts.notna()
                            if bool(to_fill.any()) and len(uniq_t) >= 2:
                                miss_t = ts.loc[to_fill].astype("int64").to_numpy(dtype=np.float64)
                                interp_vals = np.interp(
                                    miss_t, uniq_t, uniq_y, left=np.nan, right=np.nan
                                )
                                result.loc[to_fill] = interp_vals
                    else:
                        result = series.interpolate(method="linear", limit_area="inside")

                    df[col_name] = result
                    remaining_missing = int(result.isna().sum())
                    filled_n = missing_before - remaining_missing
                    cells_changed = filled_n
                    extra_rem = (
                        f" ({remaining_missing} valeur(s) hors bornes restée(s) manquante(s))"
                        if remaining_missing > 0
                        else ""
                    )
                    summary_fr = (
                        f"{filled_n} valeur(s) manquante(s) de « {col_name} » reconstruite(s) "
                        f"par interpolation temporelle{extra_rem}."
                    )

            elif method == "knn_imputation" and col_name in df.columns:
                missing_n = int(pd.to_numeric(df[col_name], errors="coerce").isna().sum())
                if missing_n > 0:
                    df[col_name] = _knn_impute_column(df, col_name, k=5)
                    cells_changed = missing_n
                    summary_fr = f"{missing_n} valeur(s) manquante(s) de « {col_name} » imputée(s) par KNN (k=5)."

            elif method == "fill_unknown" and col_name in df.columns:
                missing_n = int(df[col_name].isna().sum())
                if missing_n > 0:
                    df[col_name] = df[col_name].fillna("Non renseigné")
                    cells_changed = missing_n
                    summary_fr = f"{missing_n} cellule(s) vide(s) de « {col_name} » remplacée(s) par « Non renseigné »."

            elif method == "impute_mode" and col_name in df.columns:
                missing_n = int(df[col_name].isna().sum())
                non_null = df[col_name].dropna()
                if missing_n > 0 and not non_null.empty:
                    mode_val = non_null.mode().iloc[0]
                    df[col_name] = df[col_name].fillna(mode_val)
                    cells_changed = missing_n
                    summary_fr = f"{missing_n} cellule(s) vide(s) de « {col_name} » remplacée(s) par le mode (« {mode_val} »)."

            elif method == "drop_rows" and col_name in df.columns:
                df = df.dropna(subset=[col_name]).reset_index(drop=True)
                removed = rows_before - int(len(df))
                summary_fr = f"{removed} ligne(s) incomplète(s) supprimée(s) sur « {col_name} »."

            elif method in {"flag_outliers", "winsorize_iqr", "drop_outliers"} and col_name in df.columns:
                series = pd.to_numeric(df[col_name], errors="coerce")
                nn = series.dropna()
                if len(nn) >= 4:
                    q1, q3 = float(nn.quantile(0.25)), float(nn.quantile(0.75))
                    iqr = q3 - q1
                    low_f, high_f = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                    out_mask = (series < low_f) | (series > high_f)
                    out_n = int(out_mask.sum())
                    if method == "flag_outliers":
                        flag_col = f"{col_name}_outlier"
                        df[flag_col] = out_mask.fillna(False)
                        cells_changed = out_n
                        summary_fr = f"Colonne drapeau « {flag_col} » ajoutée ({out_n} observation(s) extrême(s) marquée(s))."
                    elif method == "winsorize_iqr":
                        df[col_name] = series.clip(lower=low_f, upper=high_f)
                        cells_changed = out_n
                        summary_fr = f"{out_n} valeur(s) extrême(s) de « {col_name} » écrêtée(s) aux bornes [{_fmt_fr(low_f)} ; {_fmt_fr(high_f)}]."
                    else:
                        df = df.loc[~out_mask.fillna(False)].reset_index(drop=True)
                        removed = rows_before - int(len(df))
                        summary_fr = f"{removed} ligne(s) aberrante(s) exclue(s) sur « {col_name} »."

            elif method in {"flag_zero_values", "replace_zero_with_median", "drop_zero_rows"} and col_name in df.columns:
                series = pd.to_numeric(df[col_name], errors="coerce")
                zero_mask = series == 0
                zero_n = int(zero_mask.sum())
                if zero_n > 0:
                    if method == "flag_zero_values":
                        flag_col = f"{col_name}_est_zero"
                        df[flag_col] = zero_mask.fillna(False)
                        cells_changed = zero_n
                        summary_fr = f"Colonne drapeau « {flag_col} » ajoutée ({zero_n} ligne(s) à 0,00 signalée(s))."
                    elif method == "replace_zero_with_median":
                        pos = series[series > 0]
                        if not pos.empty:
                            med_pos = float(pos.median())
                            df.loc[zero_mask, col_name] = med_pos
                            cells_changed = zero_n
                            summary_fr = f"{zero_n} valeur(s) à 0,00 dans « {col_name} » remplacée(s) par la médiane hors-zéro ({_fmt_fr(med_pos)})."
                    else:
                        df = df.loc[~zero_mask.fillna(False)].reset_index(drop=True)
                        removed = rows_before - int(len(df))
                        summary_fr = f"{removed} ligne(s) à 0,00 exclue(s) sur « {col_name} »."

            if summary_fr:
                if method in {
                    "impute_median",
                    "impute_mean",
                    "linear_interpolation",
                    "knn_imputation",
                    "impute_mode",
                    "replace_zero_with_median",
                }:
                    provenance = "statistical"
                steps.append(
                    {
                        "column": col_name,
                        "method": method,
                        "provenance": provenance,
                        "rows_before": rows_before,
                        "rows_after": int(len(df)),
                        "cells_changed": cells_changed,
                        "summary_fr": summary_fr,
                    }
                )

        after = _snapshot_metrics(df)
        business_kpis_after = compute_business_kpis(df, profile, granularity_config=granularity_config)
        versions_log = [dict(rv) for rv in (rule_versions_used or [])]
        digest_input = json.dumps(
            {
                "before": before,
                "after": after,
                "steps": steps,
                "rule_versions_used": versions_log,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
        pipeline_hash = hashlib.sha256(digest_input).hexdigest()

        return df, {
            "agent": self.agent_name,
            "version": self.version,
            "pipeline_hash": pipeline_hash,
            "preview_token": preview_token,
            "preview_recomputed": preview_recomputed,
            "before": before,
            "after": after,
            "business_kpis_before": business_kpis_before,
            "business_kpis_after": business_kpis_after,
            "rule_versions_used": versions_log,
            "steps": steps,
            "applied_count": len(steps),
        }
