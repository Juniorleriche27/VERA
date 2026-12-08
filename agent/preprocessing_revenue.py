"""Functions 1, 2, 3 & Rule Drift Evaluation for VERA Data Preparation.

1. Row Granularity Diagnosis & Safe Aggregation (invoice vs invoice_line vs payment vs entity_date_observation).
2. Cross-Column Coherence Verification & Deterministic Formula Reconstruction.
3. Pre-Validation Business Impact Simulation using the exact same transformation engine as apply().
4. Workspace Rule Compatibility & Drift Evaluation.

Domain-agnostic by default (sales/invoices serve as a primary verification case, while
every rule, column mapping, unit, and tolerance is configurable).
"""
from __future__ import annotations

import hashlib
import json
from math import isfinite
import re
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd


_INVOICE_ID_RE = re.compile(
    r"(?:facture|invoice|commande|order|bon[_\s]|ticket|recu|reçu|receipt|bill|doc(?:ument)?|ref(?:erence|érence)?)",
    re.IGNORECASE,
)
_PAYMENT_COL_RE = re.compile(
    r"(?:paiement|payment|reglement|règlement|momo|mobile[_\s]?money|versement|encaissement|transaction|virement)",
    re.IGNORECASE,
)
_LINE_ITEM_RE = re.compile(
    r"(?:article|produit|product|item|sku|designation|désignation|libelle|libellé|ligne|line|service)",
    re.IGNORECASE,
)
_ENTITY_RE = re.compile(
    r"(?:client|customer|entite|entité|entity|compte|account|pays|country|magasin|store|boutique|fournisseur|supplier|patient)",
    re.IGNORECASE,
)
_QTY_RE = re.compile(r"(?:^qte$|^qté$|quantit|qty|nb[_\s]|nombre|units?)", re.IGNORECASE)
_UNIT_PRICE_RE = re.compile(r"(?:prix[_\s]?unit|unit[_\s]?price|^pu$|^p\.u\.?$|tarif[_\s]?unit|prix$)", re.IGNORECASE)
_DISCOUNT_RE = re.compile(r"(?:remise|discount|rabais|ristourne|reduction|réduction)", re.IGNORECASE)
_NET_AMOUNT_RE = re.compile(
    r"(?:montant[_\s]?net|net[_\s]?amount|total[_\s]?ttc|montant[_\s]?ttc|total[_\s]?net|chiffre|montant|total|amount|revenue|ca$)",
    re.IGNORECASE,
)
_TOTAL_HINT_RE = re.compile(r"(?:total|ttc|facture|invoice|global|commande)", re.IGNORECASE)


def _fmt_fr(value: Any, decimals: int = 2) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        return str(value)
    f = float(value)
    if not isfinite(f):
        return "—"
    if abs(f) >= 1000 and abs(f - round(f)) < 1e-6:
        return f"{f:,.0f}".replace(",", " ")
    if abs(f - round(f)) < 1e-9:
        return f"{int(round(f)):,}".replace(",", " ")
    return f"{f:,.{decimals}f}".replace(",", " ").replace(".", ",")


def _fmt_amount(value: Any, unit: str = "") -> str:
    txt = _fmt_fr(value)
    return f"{txt} {unit}".strip() if unit else txt


def _non_blank_mask(series: pd.Series) -> pd.Series:
    notna = series.notna()
    stripped = series.where(notna, "").astype(str).str.strip()
    return notna & (stripped != "")


def _detect_unit_hint(frame: pd.DataFrame, profile: Mapping[str, Any]) -> str:
    cols = list(profile.get("columns") or [])
    for c in cols:
        name = str(c.get("name") or "")
        low = name.lower()
        if "fcfa" in low or "xof" in low or "cfa" in low:
            return "F CFA"
        if "eur" in low or "€" in name:
            return "€"
        if "usd" in low or "$" in name:
            return "$"
    for col in frame.columns:
        low = str(col).lower()
        if low in {"devise", "currency", "monnaie"}:
            vals = frame[col].dropna().astype(str).str.strip()
            vals = vals[vals != ""]
            if not vals.empty and vals.nunique() == 1:
                v = vals.iloc[0]
                return "F CFA" if v.upper() in {"XOF", "FCFA", "CFA"} else v
    return ""


# =============================================================================
# 1. ROW GRANULARITY DIAGNOSIS & SAFE AGGREGATION
# =============================================================================

def diagnose_granularity(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    *,
    unit: str | None = None,
) -> dict[str, Any]:
    """Infer what a single row represents and detect repeated document-level totals."""
    row_count = int(len(frame))
    cols_meta = list(profile.get("columns") or [])
    unit_label = unit if unit is not None else _detect_unit_hint(frame, profile)

    col_roles = {str(c.get("name")): str(c.get("role") or "") for c in cols_meta}
    measure_cols = [
        str(c["name"]) for c in cols_meta if c.get("role") == "measure" and c["name"] in frame.columns
    ]
    time_cols = [
        str(c["name"]) for c in cols_meta if c.get("role") == "time" and c["name"] in frame.columns
    ]
    if not measure_cols:
        measure_cols = [str(c) for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])]

    invoice_candidates = [str(c) for c in frame.columns if _INVOICE_ID_RE.search(str(c))]
    item_candidates = [str(c) for c in frame.columns if _LINE_ITEM_RE.search(str(c))]
    payment_candidates = [str(c) for c in frame.columns if _PAYMENT_COL_RE.search(str(c))]
    entity_candidates = [
        str(c)
        for c in frame.columns
        if _ENTITY_RE.search(str(c)) and str(c) not in invoice_candidates and str(c) not in time_cols
    ]

    evidence: list[str] = []
    questions: list[dict[str, Any]] = []
    amount_analyses: list[dict[str, Any]] = []
    composite_keys: list[list[str]] = []

    proposed_granularity = "undetermined"
    granularity_label_fr = "Structure indéterminée"
    confidence = "low"
    primary_key: str | None = None

    # Check primary invoice/document key repetition
    for cand in invoice_candidates:
        mask = _non_blank_mask(frame[cand])
        n_valid = int(mask.sum())
        if n_valid == 0:
            continue
        keys = frame.loc[mask, cand].astype(str).str.strip()
        n_unique = int(keys.nunique())
        primary_key = cand
        if n_unique == n_valid and n_valid == row_count:
            proposed_granularity = "invoice"
            granularity_label_fr = "Une facture / un document par ligne"
            confidence = "high"
            evidence.append(
                f"La colonne « {cand} » identifie chaque ligne de façon unique ({n_unique} valeurs distinctes sur {row_count} lignes)."
            )
            break
        elif 1 <= n_unique < n_valid:
            avg_lines = round(n_valid / max(1, n_unique), 2)
            # Check composite key (invoice_key + item column)
            has_varying_items = False
            for item_col in item_candidates:
                if item_col == cand:
                    continue
                pair_unique = int(frame.loc[mask, [cand, item_col]].drop_duplicates().shape[0])
                if pair_unique > n_unique:
                    has_varying_items = True
                    if pair_unique == n_valid:
                        composite_keys.append([cand, item_col])
            proposed_granularity = "invoice_line"
            granularity_label_fr = "Un article / une ligne de facture par ligne"
            confidence = "high" if (has_varying_items or item_candidates) else "medium"
            evidence.append(
                f"La colonne « {cand} » se répète ({n_unique} document(s) distinct(s) pour {n_valid} lignes renseignées, soit {_fmt_fr(avg_lines)} ligne(s)/document)."
            )
            if composite_keys:
                evidence.append(
                    f"La clé composée ({' + '.join(composite_keys[0])}) identifie chaque ligne de manière unique."
                )
            elif item_candidates:
                evidence.append(
                    f"Présence de colonne(s) d'article : {', '.join(f'« {c} »' for c in item_candidates[:2])}."
                )
            break

    # If no invoice key decided granularity, check payment or entity+date observation
    if proposed_granularity == "undetermined":
        if payment_candidates:
            proposed_granularity = "payment"
            granularity_label_fr = "Un paiement / règlement par ligne"
            confidence = "medium"
            primary_key = payment_candidates[0]
            evidence.append(
                f"Présence d'indicateurs de règlement ({', '.join(f'« {c} »' for c in payment_candidates[:2])})."
            )
        elif time_cols and entity_candidates:
            t_col = time_cols[0]
            e_col = entity_candidates[0]
            pair_df = frame[[e_col, t_col]].dropna()
            if len(pair_df) > 0:
                pair_unique = int(pair_df.drop_duplicates().shape[0])
                if pair_unique / len(pair_df) >= 0.95:
                    proposed_granularity = "entity_date_observation"
                    granularity_label_fr = "Une observation par entité et par date"
                    confidence = "high"
                    composite_keys.append([e_col, t_col])
                    evidence.append(
                        f"La combinaison (« {e_col} », « {t_col} ») est unique sur {pair_unique}/{len(pair_df)} lignes."
                    )
        elif time_cols:
            t_col = time_cols[0]
            t_valid = pd.to_datetime(frame[t_col], errors="coerce").dropna()
            if len(t_valid) >= 3 and (t_valid.nunique() / len(t_valid)) >= 0.95:
                non_measure_varying = [
                    str(c)
                    for c in frame.columns
                    if str(c) != t_col and col_roles.get(str(c)) != "measure" and frame[c].dropna().nunique() > 1
                ]
                if not non_measure_varying:
                    proposed_granularity = "entity_date_observation"
                    granularity_label_fr = "Une observation temporelle par date"
                    confidence = "medium"
                    evidence.append(f"Dates uniques dans « {t_col} » sans dimension d'entité multiple.")

    if proposed_granularity == "undetermined":
        evidence.append(
            "Aucun identifiant de document ni couple (entité, date) univoque n'a été confirmé automatiquement."
        )

    # Analyze amount columns when an invoice/document key repeats
    if primary_key and proposed_granularity == "invoice_line":
        mask = _non_blank_mask(frame[primary_key])
        valid_df = frame.loc[mask].copy()
        valid_df["__doc_key__"] = valid_df[primary_key].astype(str).str.strip()
        multi_keys = valid_df["__doc_key__"].value_counts()
        multi_keys = multi_keys[multi_keys > 1].index

        for mcol in measure_cols:
            num = pd.to_numeric(valid_df[mcol], errors="coerce")
            if num.dropna().empty:
                continue
            tmp = pd.DataFrame({"__k__": valid_df["__doc_key__"], "__v__": num})
            multi_tmp = tmp[tmp["__k__"].isin(multi_keys)].dropna(subset=["__v__"])
            if multi_tmp.empty:
                continue

            grouped = multi_tmp.groupby("__k__")["__v__"]
            n_multi_groups = int(grouped.ngroups)
            constant_groups = int((grouped.nunique() == 1).sum())
            constant_ratio = constant_groups / max(1, n_multi_groups)

            raw_sum = float(pd.to_numeric(frame[mcol], errors="coerce").sum(min_count=1) or 0.0)
            per_doc_first = tmp.dropna(subset=["__v__"]).groupby("__k__")["__v__"].first()
            dedup_sum = float(per_doc_first.sum())

            # Detect whether all values are repeated identically within each multi-line document
            is_likely_repeated_total = constant_ratio >= 0.95 and (
                bool(_TOTAL_HINT_RE.search(mcol)) or len(item_candidates) > 0
            )
            # Even if constant across lines (e.g. 3 items all costing 10 000!), ask user to confirm!
            if constant_ratio >= 0.95:
                suggested_scope = "invoice_total" if bool(_TOTAL_HINT_RE.search(mcol)) else "ambiguous"
                amount_analyses.append(
                    {
                        "column": mcol,
                        "suggested_scope": suggested_scope,
                        "constant_within_group_ratio": round(constant_ratio, 3),
                        "raw_sum": round(raw_sum, 2),
                        "per_document_sum": round(dedup_sum, 2),
                        "overcount_delta": round(raw_sum - dedup_sum, 2),
                        "has_internal_conflicts": False,
                        "needs_confirmation": True,
                        "note_fr": (
                            f"« {mcol} » a une valeur identique sur chaque ligne d'un même « {primary_key} » "
                            f"(somme brute : {_fmt_amount(raw_sum, unit_label)} vs total par document : {_fmt_amount(dedup_sum, unit_label)}). "
                            "Cela peut être un total de facture répété OU plusieurs articles ayant le même prix."
                        ),
                    }
                )
                questions.append(
                    {
                        "id": f"granularity-amount-{mcol}",
                        "column": mcol,
                        "document_key": primary_key,
                        "question_fr": (
                            f"Pour la colonne « {mcol} », le montant correspond-il au total de la facture "
                            "(répété sur chaque ligne) ou au montant propre à chaque article ?"
                        ),
                        "options": [
                            {
                                "key": "invoice_total",
                                "label": f"Total de la facture répété ({_fmt_amount(dedup_sum, unit_label)} au total)",
                                "recommended": bool(is_likely_repeated_total and _TOTAL_HINT_RE.search(mcol)),
                            },
                            {
                                "key": "line_item",
                                "label": f"Montant propre à chaque article ({_fmt_amount(raw_sum, unit_label)} au total)",
                                "recommended": not bool(_TOTAL_HINT_RE.search(mcol)),
                            },
                        ],
                    }
                )
            else:
                amount_analyses.append(
                    {
                        "column": mcol,
                        "suggested_scope": "line_item",
                        "constant_within_group_ratio": round(constant_ratio, 3),
                        "raw_sum": round(raw_sum, 2),
                        "per_document_sum": None,
                        "overcount_delta": 0.0,
                        "has_internal_conflicts": True,
                        "needs_confirmation": False,
                        "note_fr": (
                            f"« {mcol} » varie d'une ligne à l'autre au sein d'un même « {primary_key} » : "
                            f"il s'agit a priori d'un montant additionnable ligne par ligne ({_fmt_amount(raw_sum, unit_label)})."
                        ),
                    }
                )

    return {
        "proposed_granularity": proposed_granularity,
        "granularity_label_fr": granularity_label_fr,
        "confidence": confidence,
        "row_count": row_count,
        "primary_key": primary_key,
        "composite_keys": composite_keys,
        "unit": unit_label,
        "evidence_fr": evidence,
        "amount_analyses": amount_analyses,
        "questions": questions,
    }


def compute_granularity_summary(
    frame: pd.DataFrame,
    *,
    granularity: str,
    amount_column: str,
    amount_scope: str,  # "invoice_total" | "line_item"
    document_key: str | None = None,
    unit: str = "",
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    """Compute validated total according to user-confirmed granularity, flagging internal conflicts."""
    if amount_column not in frame.columns:
        raise ValueError(f"Colonne de montant introuvable : {amount_column}")

    series = pd.to_numeric(frame[amount_column], errors="coerce")
    raw_sum = float(series.sum(min_count=1) or 0.0)
    row_count = int(len(frame))
    conflicts: list[dict[str, Any]] = []

    if amount_scope == "invoice_total":
        if not document_key or document_key not in frame.columns:
            raise ValueError("Une colonne d'identifiant de facture/document est requise pour agréger par facture.")
        mask = _non_blank_mask(frame[document_key])
        valid_df = pd.DataFrame(
            {
                "__idx__": frame.index[mask],
                "__key__": frame.loc[mask, document_key].astype(str).str.strip(),
                "__val__": series.loc[mask],
            }
        )
        missing_key_sum = (
            float(series.loc[~mask].dropna().sum()) if bool((~mask).any()) else 0.0
        )

        doc_totals: list[float] = []
        for doc_id, grp in valid_df.groupby("__key__", sort=False):
            vals = grp["__val__"].dropna()
            if vals.empty:
                continue
            vmin, vmax = float(vals.min()), float(vals.max())
            if abs(vmax - vmin) > tolerance:
                conflicts.append(
                    {
                        "document_id": str(doc_id),
                        "values": [round(float(v), 2) for v in vals.unique().tolist()],
                        "row_indices": [int(i) for i in grp["__idx__"].tolist()],
                        "detail_fr": (
                            f"Conflit sur « {doc_id} » : plusieurs totaux différents apparaissent "
                            f"({', '.join(_fmt_amount(v, unit) for v in vals.unique().tolist())})."
                        ),
                    }
                )
            else:
                doc_totals.append(float(vals.iloc[0]))

        invoice_count = int(valid_df["__key__"].nunique())
        validated_total = round(float(sum(doc_totals)) + missing_key_sum, 2)
        overcount_delta = round(raw_sum - validated_total, 2)

        if conflicts:
            explanation_fr = (
                f"Attention : {len(conflicts)} document(s) présentent des totaux contradictoires dans « {amount_column} ». "
                f"Les {len(doc_totals)} document(s) cohérent(s) totalisent {_fmt_amount(validated_total, unit)} "
                f"(somme brute de toutes les lignes : {_fmt_amount(raw_sum, unit)})."
            )
        else:
            explanation_fr = (
                f"Total vérifié par {document_key} : {_fmt_amount(validated_total, unit)} sur {invoice_count} document(s) "
                f"({row_count} lignes conservées). La somme brute de toutes les lignes donne {_fmt_amount(raw_sum, unit)} "
                f"car le montant de chaque document est répété sur ses lignes d'articles "
                f"(sur-comptage évité : {_fmt_amount(overcount_delta, unit)})."
            )
        formula_fr = f"Somme des valeurs uniques de « {amount_column} » par « {document_key} » (sans supprimer les lignes d'articles)"
        aggregation_level_fr = f"Par document ({document_key})"
    else:
        validated_total = round(raw_sum, 2)
        overcount_delta = 0.0
        invoice_count = (
            int(frame.loc[_non_blank_mask(frame[document_key]), document_key].astype(str).str.strip().nunique())
            if document_key and document_key in frame.columns
            else row_count
        )
        explanation_fr = (
            f"Total vérifié ligne par ligne : {_fmt_amount(validated_total, unit)} sur {row_count} ligne(s). "
            "Chaque ligne représente un montant propre et toutes les lignes sont comptées."
        )
        formula_fr = f"Somme ligne par ligne de « {amount_column} »"
        aggregation_level_fr = "Par ligne (article / opération)"

    return {
        "granularity": granularity,
        "amount_column": amount_column,
        "amount_scope": amount_scope,
        "document_key": document_key,
        "unit": unit,
        "row_count": row_count,
        "invoice_count": invoice_count,
        "validated_total": validated_total,
        "raw_sum": round(raw_sum, 2),
        "overcount_delta": overcount_delta,
        "conflicts": conflicts,
        "has_conflicts": len(conflicts) > 0,
        "formula_fr": formula_fr,
        "aggregation_level_fr": aggregation_level_fr,
        "explanation_fr": explanation_fr,
    }


# =============================================================================
# 2. CROSS-COLUMN COHERENCE VERIFICATION & FORMULA RECONSTRUCTION
# =============================================================================

def detect_coherence_rule_suggestion(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Auto-detect candidate columns for qty * unit_price - discount = net."""
    cols = [str(c) for c in frame.columns]
    qty_col = next((c for c in cols if _QTY_RE.search(c)), None)
    unit_price_col = next((c for c in cols if _UNIT_PRICE_RE.search(c) and c != qty_col), None)
    discount_col = next((c for c in cols if _DISCOUNT_RE.search(c) and c not in {qty_col, unit_price_col}), None)
    net_col = next(
        (c for c in cols if _NET_AMOUNT_RE.search(c) and c not in {qty_col, unit_price_col, discount_col}),
        None,
    )
    if not (qty_col and unit_price_col and net_col):
        return None

    discount_unit = "amount"
    if discount_col:
        low = discount_col.lower()
        vals = pd.to_numeric(frame[discount_col], errors="coerce").dropna()
        pos_vals = vals[vals > 0]
        q = pd.to_numeric(frame[qty_col], errors="coerce")
        p = pd.to_numeric(frame[unit_price_col], errors="coerce")
        d = pd.to_numeric(frame[discount_col], errors="coerce")
        n = pd.to_numeric(frame[net_col], errors="coerce")
        valid = q.notna() & p.notna() & d.notna() & n.notna() & (d > 0)
        if bool(valid.any()):
            err_amt = float((n[valid] - (q[valid] * p[valid] - d[valid])).abs().mean())
            err_pct = float((n[valid] - (q[valid] * p[valid] * (1.0 - d[valid] / 100.0))).abs().mean())
            err_ratio = float((n[valid] - (q[valid] * p[valid] * (1.0 - d[valid]))).abs().mean())
            best_kind = min(
                [("amount", err_amt), ("percent", err_pct), ("ratio", err_ratio)],
                key=lambda x: x[1],
            )[0]
            discount_unit = best_kind
        elif "%" in discount_col or "pct" in low or "taux" in low or "pourcent" in low:
            discount_unit = "ratio" if (not pos_vals.empty and float(pos_vals.max()) <= 1.0) else "percent"

    return {
        "rule_type": "line_net_amount",
        "qty_col": qty_col,
        "unit_price_col": unit_price_col,
        "discount_col": discount_col,
        "discount_unit": discount_unit,
        "net_col": net_col,
        "tolerance": 0.01,
        "unit": _detect_unit_hint(frame, profile),
    }


def evaluate_coherence_rule(
    frame: pd.DataFrame,
    rule: Mapping[str, Any],
) -> dict[str, Any]:
    """Verify qty * unit_price (- discount) = net across rows and identify deterministic reconstructions."""
    qty_col = str(rule.get("qty_col") or "")
    unit_price_col = str(rule.get("unit_price_col") or "")
    discount_col = str(rule.get("discount_col") or "").strip() or None
    discount_unit = str(rule.get("discount_unit") or "amount")
    if discount_unit not in {"amount", "percent", "ratio"}:
        discount_unit = "amount"
    net_col = str(rule.get("net_col") or "")
    tolerance = float(rule.get("tolerance", 0.01))
    unit = str(rule.get("unit") or "")

    for required in (qty_col, unit_price_col, net_col):
        if required not in frame.columns:
            raise ValueError(f"Colonne requise introuvable pour la règle de cohérence : {required}")
    if discount_col and discount_col not in frame.columns:
        raise ValueError(f"Colonne de remise introuvable : {discount_col}")

    q_s = pd.to_numeric(frame[qty_col], errors="coerce")
    p_s = pd.to_numeric(frame[unit_price_col], errors="coerce")
    d_s = pd.to_numeric(frame[discount_col], errors="coerce") if discount_col else pd.Series(0.0, index=frame.index)
    n_s = pd.to_numeric(frame[net_col], errors="coerce")

    # Smart Excel percentage auto-calibration: if user chose "percent" but all positive
    # discounts are in (0, 1] and 1 - d fits observed rows strictly better than 1 - d/100,
    # treat as Excel decimal ratio (e.g. 0.10 = 10 %).
    auto_ratio_note = ""
    if discount_col and discount_unit == "percent":
        pos_d = d_s.dropna()
        pos_d = pos_d[pos_d > 0]
        if not pos_d.empty and float(pos_d.max()) <= 1.0:
            valid = q_s.notna() & p_s.notna() & d_s.notna() & n_s.notna() & (d_s > 0)
            if bool(valid.any()):
                err_pct = float((n_s[valid] - (q_s[valid] * p_s[valid] * (1.0 - d_s[valid] / 100.0))).abs().mean())
                err_ratio = float((n_s[valid] - (q_s[valid] * p_s[valid] * (1.0 - d_s[valid]))).abs().mean())
                if err_ratio < err_pct:
                    discount_unit = "ratio"
                    auto_ratio_note = " (format décimal Excel 0–1 détecté automatiquement)"

    formula_label = (
        f"« {qty_col} » × « {unit_price_col} » × (1 − « {discount_col} ») = « {net_col} »{auto_ratio_note}"
        if discount_col and discount_unit == "ratio"
        else f"« {qty_col} » × « {unit_price_col} » × (1 − « {discount_col} » / 100) = « {net_col} »"
        if discount_col and discount_unit == "percent"
        else f"« {qty_col} » × « {unit_price_col} » − « {discount_col} » = « {net_col} »"
        if discount_col
        else f"« {qty_col} » × « {unit_price_col} » = « {net_col} »"
    )

    inconsistencies: list[dict[str, Any]] = []
    reconstructions: list[dict[str, Any]] = []
    undetermined_rows: list[dict[str, Any]] = []
    consistent_count = 0

    for idx in frame.index:
        qv = q_s.loc[idx]
        pv = p_s.loc[idx]
        dv = d_s.loc[idx] if discount_col else 0.0
        nv = n_s.loc[idx]

        missing_cols: list[str] = []
        if pd.isna(qv):
            missing_cols.append(qty_col)
        if pd.isna(pv):
            missing_cols.append(unit_price_col)
        if discount_col and pd.isna(dv):
            missing_cols.append(discount_col)
        if pd.isna(nv):
            missing_cols.append(net_col)

        if len(missing_cols) == 0:
            qf, pf, df_val, nf = float(qv), float(pv), float(dv), float(nv)
            if discount_col and discount_unit == "ratio":
                expected = qf * pf * (1.0 - df_val)
            elif discount_col and discount_unit == "percent":
                expected = qf * pf * (1.0 - df_val / 100.0)
            else:
                expected = qf * pf - df_val
            delta = nf - expected
            if abs(delta) > tolerance:
                inconsistencies.append(
                    {
                        "row_index": int(idx),
                        "observed": round(nf, 4),
                        "expected": round(expected, 4),
                        "delta": round(delta, 4),
                        "abs_delta": round(abs(delta), 4),
                        "unit": unit,
                        "detail_fr": (
                            f"Ligne {int(idx) + 1} : observé {_fmt_amount(nf, unit)}, "
                            f"attendu {_fmt_amount(expected, unit)} "
                            f"(écart : {'+' if delta > 0 else ''}{_fmt_amount(delta, unit)})."
                        ),
                    }
                )
            else:
                consistent_count += 1
        elif len(missing_cols) == 1:
            target = missing_cols[0]
            proposed: float | None = None
            if target == net_col:
                qf, pf, df_val = float(qv), float(pv), float(dv)
                if discount_col and discount_unit == "ratio":
                    proposed = qf * pf * (1.0 - df_val)
                elif discount_col and discount_unit == "percent":
                    proposed = qf * pf * (1.0 - df_val / 100.0)
                else:
                    proposed = qf * pf - df_val
            elif target == qty_col:
                pf, df_val, nf = float(pv), float(dv), float(nv)
                if discount_col and discount_unit == "ratio":
                    denom = pf * (1.0 - df_val)
                    if abs(denom) > 1e-12:
                        proposed = nf / denom
                elif discount_col and discount_unit == "percent":
                    denom = pf * (1.0 - df_val / 100.0)
                    if abs(denom) > 1e-12:
                        proposed = nf / denom
                else:
                    if abs(pf) > 1e-12:
                        proposed = (nf + df_val) / pf
            elif target == unit_price_col:
                qf, df_val, nf = float(qv), float(dv), float(nv)
                if discount_col and discount_unit == "ratio":
                    denom = qf * (1.0 - df_val)
                    if abs(denom) > 1e-12:
                        proposed = nf / denom
                elif discount_col and discount_unit == "percent":
                    denom = qf * (1.0 - df_val / 100.0)
                    if abs(denom) > 1e-12:
                        proposed = nf / denom
                else:
                    if abs(qf) > 1e-12:
                        proposed = (nf + df_val) / qf
            elif discount_col and target == discount_col:
                qf, pf, nf = float(qv), float(pv), float(nv)
                gross = qf * pf
                if discount_unit == "ratio":
                    if abs(gross) > 1e-12:
                        proposed = 1.0 - (nf / gross)
                elif discount_unit == "percent":
                    if abs(gross) > 1e-12:
                        proposed = (1.0 - (nf / gross)) * 100.0
                else:
                    proposed = gross - nf

            if proposed is not None and isfinite(proposed):
                reconstructions.append(
                    {
                        "row_index": int(idx),
                        "target_column": target,
                        "proposed_value": round(proposed, 4),
                        "unit": "%" if (target == discount_col and discount_unit == "percent") else unit,
                        "provenance": "formula",
                        "formula_fr": formula_label,
                        "detail_fr": (
                            f"Ligne {int(idx) + 1} : « {target} » vide → valeur déduite par formule : "
                            f"{_fmt_amount(proposed, '%' if (target == discount_col and discount_unit == 'percent') else unit)}."
                        ),
                    }
                )
            else:
                undetermined_rows.append(
                    {
                        "row_index": int(idx),
                        "missing_columns": missing_cols,
                        "reason_fr": f"Ligne {int(idx) + 1} : calcul indéterminé (division par zéro impossible pour déduire « {target} »).",
                    }
                )
        else:
            undetermined_rows.append(
                {
                    "row_index": int(idx),
                    "missing_columns": missing_cols,
                    "reason_fr": (
                        f"Ligne {int(idx) + 1} : calcul indéterminé car plusieurs composantes manquent "
                        f"({', '.join(f'« {c} »' for c in missing_cols)})."
                    ),
                }
            )

    summary_fr = (
        f"Règle vérifiée ({formula_label}, tolérance {_fmt_fr(tolerance)}) : "
        f"{consistent_count} ligne(s) cohérente(s), {len(inconsistencies)} incohérence(s), "
        f"{len(reconstructions)} valeur(s) reconstructible(s) par formule, "
        f"{len(undetermined_rows)} ligne(s) indéterminée(s)."
    )

    return {
        "rule": {
            "rule_type": "line_net_amount",
            "qty_col": qty_col,
            "unit_price_col": unit_price_col,
            "discount_col": discount_col,
            "discount_unit": discount_unit,
            "net_col": net_col,
            "tolerance": tolerance,
            "unit": unit,
        },
        "formula_fr": formula_label,
        "consistent_count": consistent_count,
        "inconsistency_count": len(inconsistencies),
        "reconstruction_count": len(reconstructions),
        "undetermined_count": len(undetermined_rows),
        "inconsistencies": inconsistencies[:100],
        "reconstructions": reconstructions[:200],
        "undetermined_rows": undetermined_rows[:100],
        "summary_fr": summary_fr,
    }


# =============================================================================
# 3. PRE-VALIDATION BUSINESS IMPACT SIMULATION
# =============================================================================

def _compute_dataset_fingerprint(frame: pd.DataFrame) -> str:
    h = hashlib.sha256()
    h.update(f"{len(frame)}:{list(frame.columns)}".encode("utf-8"))
    try:
        row_hashes = pd.util.hash_pandas_object(frame, index=True).to_numpy()
        h.update(row_hashes.tobytes())
    except Exception:
        h.update(frame.to_json(orient="split", date_format="iso").encode("utf-8"))
    return h.hexdigest()


def compute_preview_token(
    frame: pd.DataFrame,
    actions: Sequence[Mapping[str, Any]],
    granularity_config: Mapping[str, Any] | None = None,
    coherence_rule: Mapping[str, Any] | None = None,
) -> str:
    payload = {
        "data_fp": _compute_dataset_fingerprint(frame),
        "actions": list(actions),
        "granularity_config": dict(granularity_config) if granularity_config else None,
        "coherence_rule": dict(coherence_rule) if coherence_rule else None,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_business_kpis(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    *,
    granularity_config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Compute transparent business KPIs with explicit formula and aggregation level."""
    kpis: list[dict[str, Any]] = []
    unit = str((granularity_config or {}).get("unit") or _detect_unit_hint(frame, profile))

    # 1. Primary monetary / revenue KPI
    amount_col = (granularity_config or {}).get("amount_column")
    amount_scope = str((granularity_config or {}).get("amount_scope") or "line_item")
    doc_key = (granularity_config or {}).get("document_key")
    granularity = str((granularity_config or {}).get("granularity") or "line_item")

    if not amount_col or amount_col not in frame.columns:
        cols_meta = list(profile.get("columns") or [])
        measures = [str(c["name"]) for c in cols_meta if c.get("role") == "measure" and c["name"] in frame.columns]
        amount_col = next((c for c in measures if _NET_AMOUNT_RE.search(c)), measures[0] if measures else None)

    if amount_col and amount_col in frame.columns:
        if amount_scope == "invoice_total" and doc_key and doc_key in frame.columns:
            gs = compute_granularity_summary(
                frame,
                granularity=granularity,
                amount_column=amount_col,
                amount_scope="invoice_total",
                document_key=doc_key,
                unit=unit,
            )
            kpis.append(
                {
                    "key": "revenue",
                    "label": f"Total vérifié ({amount_col})",
                    "value": gs["validated_total"],
                    "formatted": _fmt_amount(gs["validated_total"], unit),
                    "unit": unit,
                    "formula_fr": gs["formula_fr"],
                    "aggregation_level_fr": gs["aggregation_level_fr"],
                }
            )
        else:
            val = round(float(pd.to_numeric(frame[amount_col], errors="coerce").sum(min_count=1) or 0.0), 2)
            kpis.append(
                {
                    "key": "revenue",
                    "label": f"Total ({amount_col})",
                    "value": val,
                    "formatted": _fmt_amount(val, unit),
                    "unit": unit,
                    "formula_fr": f"Somme ligne par ligne de « {amount_col} »",
                    "aggregation_level_fr": "Par ligne",
                }
            )

    # 2. Row count
    kpis.append(
        {
            "key": "row_count",
            "label": "Nombre de lignes",
            "value": int(len(frame)),
            "formatted": _fmt_fr(len(frame), 0),
            "unit": "",
            "formula_fr": "Nombre total d'enregistrements dans le tableau",
            "aggregation_level_fr": "Tableau complet",
        }
    )

    # 3. Document / invoice count (if document key detected or configured)
    inv_col = doc_key if (doc_key and doc_key in frame.columns) else next(
        (str(c) for c in frame.columns if _INVOICE_ID_RE.search(str(c))),
        None,
    )
    if inv_col:
        valid_inv = frame.loc[_non_blank_mask(frame[inv_col]), inv_col].astype(str).str.strip()
        n_inv = int(valid_inv.nunique())
        kpis.append(
            {
                "key": "invoice_count",
                "label": f"Nombre de documents ({inv_col})",
                "value": n_inv,
                "formatted": _fmt_fr(n_inv, 0),
                "unit": "",
                "formula_fr": f"Nombre de valeurs distinctes non vides de « {inv_col} »",
                "aggregation_level_fr": f"Par {inv_col}",
            }
        )

    # 4. Entity / client count
    ent_col = next(
        (str(c) for c in frame.columns if _ENTITY_RE.search(str(c)) and str(c) != inv_col),
        None,
    )
    if ent_col:
        valid_ent = frame.loc[_non_blank_mask(frame[ent_col]), ent_col].astype(str).str.strip()
        n_ent = int(valid_ent.nunique())
        kpis.append(
            {
                "key": "entity_count",
                "label": f"Entités uniques ({ent_col})",
                "value": n_ent,
                "formatted": _fmt_fr(n_ent, 0),
                "unit": "",
                "formula_fr": f"Nombre de valeurs distinctes non vides de « {ent_col} »",
                "aggregation_level_fr": f"Par {ent_col}",
            }
        )

    return kpis


# =============================================================================
# 6 (HELPER). WORKSPACE RULE DRIFT & COMPATIBILITY EVALUATION
# =============================================================================

def evaluate_workspace_rules(
    frame: pd.DataFrame,
    profile: Mapping[str, Any],
    rules: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Evaluate saved workspace rules against an incoming dataset, suspending any drifted rule."""
    recognized: list[dict[str, Any]] = []
    suspended: list[dict[str, Any]] = []
    col_set = set(str(c) for c in frame.columns)
    col_roles = {str(c.get("name")): str(c.get("role") or "") for c in (profile.get("columns") or [])}

    for rule in rules:
        if not rule.get("active", True):
            continue
        cfg = dict(rule.get("config") or {})
        rule_type = str(rule.get("rule_type") or "")
        reasons: list[str] = []

        # Collect referenced columns depending on rule type
        required_cols: list[str] = []
        numeric_expected_cols: list[str] = []
        if rule_type == "granularity":
            if cfg.get("amount_column"):
                required_cols.append(str(cfg["amount_column"]))
                numeric_expected_cols.append(str(cfg["amount_column"]))
            if cfg.get("document_key"):
                required_cols.append(str(cfg["document_key"]))
        elif rule_type == "coherence":
            for k in ("qty_col", "unit_price_col", "net_col"):
                if cfg.get(k):
                    required_cols.append(str(cfg[k]))
                    numeric_expected_cols.append(str(cfg[k]))
            if cfg.get("discount_col"):
                required_cols.append(str(cfg["discount_col"]))
                numeric_expected_cols.append(str(cfg["discount_col"]))
        elif rule_type == "column_roles":
            for c_name in (cfg.get("roles") or {}).keys():
                required_cols.append(str(c_name))
        elif rule_type == "composite_key":
            for c_name in cfg.get("columns") or []:
                required_cols.append(str(c_name))

        # 1. Missing columns check
        missing_cols = [c for c in required_cols if c not in col_set]
        if missing_cols:
            reasons.append(
                f"Colonne(s) attendue(s) absente(s) du nouveau fichier : {', '.join(f'« {c} »' for c in missing_cols)}."
            )

        # 2. Type drift check on expected numeric columns
        if not missing_cols:
            for c in numeric_expected_cols:
                series = frame[c]
                non_blank = _non_blank_mask(series)
                if bool(non_blank.any()):
                    coerced = pd.to_numeric(series.loc[non_blank], errors="coerce")
                    if float(coerced.notna().mean()) < 0.8 and col_roles.get(c) != "measure":
                        reasons.append(
                            f"La colonne « {c} » a changé de type (valeurs majoritairement non numériques)."
                        )

        # 3. Hypothesis contradiction check (e.g., invoice_total rule with conflicting totals per invoice)
        if not reasons and rule_type == "granularity" and cfg.get("amount_scope") == "invoice_total":
            amt_col = cfg.get("amount_column")
            doc_key = cfg.get("document_key")
            if amt_col and doc_key:
                gs = compute_granularity_summary(
                    frame,
                    granularity=str(cfg.get("granularity") or "invoice_line"),
                    amount_column=str(amt_col),
                    amount_scope="invoice_total",
                    document_key=str(doc_key),
                    unit=str(cfg.get("unit") or ""),
                )
                if gs["has_conflicts"]:
                    reasons.append(
                        f"Les données contredisent la règle enregistrée : {len(gs['conflicts'])} document(s) "
                        f"présentent des totaux différents dans « {amt_col} »."
                    )

        entry = {
            "rule_id": rule["rule_id"],
            "name": rule["name"],
            "rule_type": rule_type,
            "file_type": rule.get("file_type"),
            "version": int(rule.get("current_version", 1)),
            "config": cfg,
        }
        if reasons:
            entry["status"] = "suspended"
            entry["drift_reasons_fr"] = reasons
            entry["message_fr"] = (
                f"Règle « {rule['name']} » (v{entry['version']}) suspendue : "
                + " ".join(reasons)
                + " Confirmation requise avant réactivation."
            )
            suspended.append(entry)
        else:
            entry["status"] = "recognized"
            entry["message_fr"] = f"Règle « {rule['name']} » (v{entry['version']}) reconnue et prête à être appliquée."
            recognized.append(entry)

    return {
        "recognized": recognized,
        "suspended": suspended,
        "recognized_count": len(recognized),
        "suspended_count": len(suspended),
    }
