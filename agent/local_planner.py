"""Deterministic local analytical planner used when Knowlia is not yet configured.

Never fabricates numbers: emits standard planned ToolCallTrace objects executed
by VERA's deterministic 102-tool engine and verified by DeterministicVerifier.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from agent.meta_planner import MetaPlanningResult
from agent.tool_call_trace import ToolCallTrace
from agent.tool_catalog_selector import ToolCatalogSelector, _normalize


_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _find_mentioned_column(
    question_norm: str,
    columns: Sequence[Mapping[str, Any]],
    role: str,
) -> str | None:
    candidates = [c for c in columns if c.get("role") == role and c.get("name")]
    if not candidates:
        return None
    for col in candidates:
        name = str(col["name"])
        if _normalize(name) in question_norm or name.lower() in question_norm:
            return name
    if role == "measure":
        for hint in ("ventes", "sales", "chiffre", "revenue", "montant", "benefice", "profit", "budget", "commandes"):
            for col in candidates:
                if hint in _normalize(str(col["name"])):
                    return str(col["name"])
    if role == "dimension":
        low_card = [
            c
            for c in candidates
            if 2 <= int(c.get("unique_count") or 2) <= 50
        ]
        pool = low_card if low_card else candidates
        for hint in ("canal", "channel", "categorie", "segment", "pays", "region", "statut", "produit", "product"):
            for col in pool:
                if hint in _normalize(str(col["name"])):
                    return str(col["name"])
        return str(pool[0]["name"])
    return str(candidates[0]["name"])


class LocalIntentPlanner:
    """Deterministic PlanningProvider using safe schema metadata + question intents."""

    provider = "local_deterministic"

    def plan(
        self,
        question: str,
        *,
        dataset_context: Mapping[str, Any],
        tool_catalog: Sequence[Mapping[str, Any]],
    ) -> MetaPlanningResult:
        q_norm = _normalize(question)
        columns = [
            c for c in (dataset_context.get("columns") or ()) if isinstance(c, Mapping)
        ]
        available = {str(item.get("name")) for item in tool_catalog if item.get("name")}
        roles = {str(c.get("role", "")) for c in columns}
        row_count = int(dataset_context.get("row_count") or 0)

        time_col = _find_mentioned_column(q_norm, columns, "time")
        metric_col = _find_mentioned_column(q_norm, columns, "measure")
        group_col = _find_mentioned_column(q_norm, columns, "dimension")

        time_meta = next((c for c in columns if c.get("name") == time_col), None)
        needs_agg = bool(
            time_meta
            and isinstance(time_meta.get("unique_count"), int)
            and row_count > int(time_meta["unique_count"])
        )
        time_bindings = (
            {"time_column": time_col, "value_column": metric_col, "aggregation": "sum"}
            if needs_agg
            else {"time_column": time_col, "value_column": metric_col}
        )

        intents = set(ToolCatalogSelector._investigation_intents(q_norm, roles))
        if group_col and (
            _normalize(group_col) in q_norm
            or any(w in q_norm for w in ("par categorie", "par segment", "par pays", "par canal", "par produit", "par region"))
        ):
            intents.add("groups")
        date_match = _ISO_DATE_RE.search(question)
        traces: list[ToolCallTrace] = []

        def add(tool: str, objective: str, reason: str, bindings: dict[str, Any]) -> None:
            if len(traces) >= 4 or tool not in available:
                return
            traces.append(
                ToolCallTrace.planned(
                    call_id=f"vera-{len(traces) + 1}",
                    tool=tool,
                    objective=objective,
                    reason=reason,
                    parameters={},
                    bindings=bindings,
                    source_call_ids=(),
                )
            )

        if "temporal" in intents and time_col and metric_col:
            add(
                "linear_trend",
                f"Mesurer la tendance de {metric_col} dans le temps.",
                "Analyse de l'évolution temporelle demandée.",
                dict(time_bindings),
            )

        if "change" in intents and time_col and metric_col:
            add(
                "mean_shift_change_point",
                f"Identifier une rupture de niveau sur {metric_col}.",
                "Détection de changement de régime temporel.",
                dict(time_bindings),
            )

        if "groups" in intents and group_col and metric_col:
            add(
                "one_way_anova",
                f"Comparer les moyennes de {metric_col} selon {group_col}.",
                "Test statistique d'écart entre segments.",
                {"grouping_column": group_col, "value_column": metric_col},
            )

        if "causal" in intents and time_col and metric_col and date_match:
            causal_bindings = dict(time_bindings)
            causal_bindings["intervention_date"] = date_match.group(1)
            add(
                "bayesian_structural_causal_impact",
                f"Estimer l'impact à partir du {date_match.group(1)} sur {metric_col}.",
                "Analyse contrefactuelle bayésienne autour de la date indiquée.",
                causal_bindings,
            )

        # Correlation / relationship intent
        if any(w in q_norm for w in ("correlation", "correlations", "correl", "lien entre", "relation entre")):
            measure_cols = [str(c["name"]) for c in columns if c.get("role") == "measure" and c.get("name")]
            mentioned_measures = [
                m for m in measure_cols if _normalize(m) in q_norm or m.lower() in q_norm
            ]
            chosen_measures = mentioned_measures if len(mentioned_measures) >= 2 else measure_cols[:2]
            if len(chosen_measures) >= 2:
                corr_tool = (
                    "pearson_correlation"
                    if "pearson_correlation" in available
                    else "spearman_correlation"
                    if "spearman_correlation" in available
                    else ""
                )
                if corr_tool:
                    add(
                        corr_tool,
                        f"Mesurer la corrélation entre {chosen_measures[0]} et {chosen_measures[1]}.",
                        "Analyse de liaison statistique demandée par l'utilisateur.",
                        {"x_column": chosen_measures[0], "y_column": chosen_measures[1]},
                    )
                    if len(chosen_measures) >= 3:
                        add(
                            corr_tool,
                            f"Mesurer la corrélation entre {chosen_measures[1]} et {chosen_measures[2]}.",
                            "Analyse complémentaire sur la troisième variable mentionnée.",
                            {"x_column": chosen_measures[1], "y_column": chosen_measures[2]},
                        )

        # Fallback if the user asked a general/exploratory question
        if not traces:
            if time_col and metric_col and "linear_trend" in available:
                add(
                    "linear_trend",
                    f"Analyser la tendance générale de {metric_col}.",
                    "Vue temporelle principale du jeu de données.",
                    dict(time_bindings),
                )
            if group_col and metric_col and "one_way_anova" in available:
                add(
                    "one_way_anova",
                    f"Comparer {metric_col} par {group_col}.",
                    "Comparaison statistique des groupes principaux.",
                    {"grouping_column": group_col, "value_column": metric_col},
                )
            if not traces and metric_col and "descriptive_statistics" in available:
                add(
                    "descriptive_statistics",
                    f"Calculer les statistiques descriptives de {metric_col}.",
                    "Synthèse numérique de base.",
                    {"value_column": metric_col},
                )

        return MetaPlanningResult(
            traces=tuple(traces),
            assistant_content="Plan analytique vérifié prêt.",
            finish_reason="stop",
            model="vera-deterministic-planner",
            usage={},
            planning_turns=1,
        )
