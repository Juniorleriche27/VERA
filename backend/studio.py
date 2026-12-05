"""Direct deterministic Analytics Studio exposing VERA's 102 verified methods cleanly."""
from __future__ import annotations

from math import isfinite
from typing import Any, Mapping
from uuid import uuid4

import pandas as pd

from agent.analytics_executor import AnalyticsToolExecutor
from agent.data_binding import DataBindingError, DatasetBinder
from agent.knowlia_planner import _fmt_fr
from agent.tool_call_trace import ToolCallTrace
from backend.data_preparation import DatasetPreparationError, build_time_series
from verification.verifier import DeterministicVerifier


class StudioExecutionError(ValueError):
    """Raised when a direct Studio analysis cannot be executed safely."""


STUDIO_CATALOG: list[dict[str, Any]] = [
    # 1. Statistiques & Qualité
    {
        "tool": "descriptive_statistics",
        "family": "statistiques",
        "family_label": "Statistiques & Qualité",
        "label": "Statistiques descriptives",
        "summary": "Moyenne, médiane, écart-type, min, max et dispersion d'un indicateur.",
        "inputs": [{"key": "value_column", "label": "Colonne numérique", "role": "measure", "required": True}],
        "parameters": [],
    },
    {
        "tool": "outlier_diagnostic",
        "family": "statistiques",
        "family_label": "Statistiques & Qualité",
        "label": "Valeurs aberrantes (IQR)",
        "summary": "Détecte les montants anormalement hauts ou bas par la méthode robuste de Tukey.",
        "inputs": [{"key": "value_column", "label": "Colonne numérique", "role": "measure", "required": True}],
        "parameters": [],
    },
    {
        "tool": "data_quality_report",
        "family": "statistiques",
        "family_label": "Statistiques & Qualité",
        "label": "Audit complet de qualité",
        "summary": "Contrôle doublons, valeurs manquantes, types, constance et multicolinéarité.",
        "inputs": [],
        "parameters": [],
    },
    # 2. Tendances, Ruptures & Anomalies
    {
        "tool": "linear_trend",
        "family": "tendances",
        "family_label": "Tendances & Ruptures",
        "label": "Tendance temporelle",
        "summary": "Mesure la pente réelle d'évolution dans le temps et la force de la tendance (R²).",
        "inputs": [
            {"key": "time_column", "label": "Colonne date", "role": "time", "required": True},
            {"key": "value_column", "label": "Indicateur à suivre", "role": "measure", "required": True},
            {"key": "aggregation", "label": "Agrégation", "role": "select", "options": ["sum", "mean"], "default": "sum"},
        ],
        "parameters": [],
    },
    {
        "tool": "mean_shift_change_point",
        "family": "tendances",
        "family_label": "Tendances & Ruptures",
        "label": "Détection de rupture",
        "summary": "Identifie la date exacte où le niveau moyen de votre activité a basculé.",
        "inputs": [
            {"key": "time_column", "label": "Colonne date", "role": "time", "required": True},
            {"key": "value_column", "label": "Indicateur", "role": "measure", "required": True},
            {"key": "aggregation", "label": "Agrégation", "role": "select", "options": ["sum", "mean"], "default": "sum"},
        ],
        "parameters": [],
    },
    {
        "tool": "rolling_mad_anomaly",
        "family": "tendances",
        "family_label": "Tendances & Ruptures",
        "label": "Anomalies temporelles (MAD)",
        "summary": "Repère automatiquement les jours de pics ou chutes anormaux sans fuite de données.",
        "inputs": [
            {"key": "time_column", "label": "Colonne date", "role": "time", "required": True},
            {"key": "value_column", "label": "Indicateur", "role": "measure", "required": True},
            {"key": "aggregation", "label": "Agrégation", "role": "select", "options": ["sum", "mean"], "default": "sum"},
        ],
        "parameters": [{"key": "window", "label": "Fenêtre (périodes)", "type": "integer", "default": 7, "min": 3, "max": 30}],
    },
    # 3. Prévision & Projection
    {
        "tool": "automatic_forecast_with_intervals",
        "family": "prevision",
        "family_label": "Prévision & Projection",
        "label": "Prévision automatique + fourchette",
        "summary": "Compare plusieurs modèles par backtest sans fuite et projette avec intervalles conformaux.",
        "inputs": [
            {"key": "time_column", "label": "Colonne date", "role": "time", "required": True},
            {"key": "value_column", "label": "Indicateur à prévoir", "role": "measure", "required": True},
            {"key": "aggregation", "label": "Agrégation", "role": "select", "options": ["sum", "mean"], "default": "sum"},
        ],
        "parameters": [{"key": "horizon", "label": "Horizon (périodes)", "type": "integer", "default": 7, "min": 1, "max": 30}],
    },
    # 4. Comparaison de groupes
    {
        "tool": "one_way_anova",
        "family": "comparaison",
        "family_label": "Comparaison de groupes",
        "label": "Comparaison de moyennes (ANOVA)",
        "summary": "Vérifie si les différences moyennes entre canaux, produits ou régions sont réelles.",
        "inputs": [
            {"key": "grouping_column", "label": "Colonne de groupe", "role": "dimension", "required": True},
            {"key": "value_column", "label": "Indicateur", "role": "measure", "required": True},
        ],
        "parameters": [],
    },
    {
        "tool": "kruskal_wallis_test",
        "family": "comparaison",
        "family_label": "Comparaison de groupes",
        "label": "Comparaison robuste (Kruskal-Wallis)",
        "summary": "Compare les médianes/rangs entre groupes même en présence de valeurs extrêmes.",
        "inputs": [
            {"key": "grouping_column", "label": "Colonne de groupe", "role": "dimension", "required": True},
            {"key": "value_column", "label": "Indicateur", "role": "measure", "required": True},
        ],
        "parameters": [],
    },
    {
        "tool": "mann_whitney_u_test",
        "family": "comparaison",
        "family_label": "Comparaison de groupes",
        "label": "Comparaison 2 groupes (Mann-Whitney)",
        "summary": "Compare deux groupes précis sans supposer une distribution normale.",
        "inputs": [
            {"key": "grouping_column", "label": "Colonne de groupe", "role": "dimension", "required": True},
            {"key": "value_column", "label": "Indicateur", "role": "measure", "required": True},
            {"key": "group_a", "label": "Groupe A (optionnel si 2 groupes)", "role": "text", "required": False},
            {"key": "group_b", "label": "Groupe B (optionnel si 2 groupes)", "role": "text", "required": False},
        ],
        "parameters": [],
    },
    # 5. Corrélation & Économétrie
    {
        "tool": "pearson_correlation",
        "family": "econometrie",
        "family_label": "Corrélation & Économétrie",
        "label": "Corrélation linéaire (Pearson)",
        "summary": "Mesure l'intensité du lien linéaire entre deux indicateurs (ex. budget pub vs ventes).",
        "inputs": [
            {"key": "x_column", "label": "Variable X", "role": "measure", "required": True},
            {"key": "y_column", "label": "Variable Y", "role": "measure", "required": True},
        ],
        "parameters": [],
    },
    {
        "tool": "ordinary_least_squares_inference",
        "family": "econometrie",
        "family_label": "Corrélation & Économétrie",
        "label": "Régression économétrique (OLS)",
        "summary": "Quantifie l'effet marginal de facteurs explicatifs sur une variable cible avec IC et p-values.",
        "inputs": [
            {"key": "target_column", "label": "Variable à expliquer (Y)", "role": "measure", "required": True},
            {"key": "feature_columns", "label": "Variables explicatives (X)", "role": "measure_multi", "required": True},
        ],
        "parameters": [],
    },
    # 6. Impact Causal & Risque
    {
        "tool": "bayesian_structural_causal_impact",
        "family": "causal",
        "family_label": "Impact Causal & Risque",
        "label": "Impact causal d'une action / promo",
        "summary": "Estime le gain réel après une date d'intervention par scénario contrefactuel bayésien.",
        "inputs": [
            {"key": "time_column", "label": "Colonne date", "role": "time", "required": True},
            {"key": "value_column", "label": "Indicateur suivi", "role": "measure", "required": True},
            {"key": "intervention_date", "label": "Date de début (AAAA-MM-JJ)", "role": "date_text", "required": True},
            {"key": "aggregation", "label": "Agrégation", "role": "select", "options": ["sum", "mean"], "default": "sum"},
        ],
        "parameters": [],
    },
    {
        "tool": "extreme_value_tail_risk",
        "family": "causal",
        "family_label": "Impact Causal & Risque",
        "label": "Risque de valeurs extrêmes (EVT)",
        "summary": "Modélise les chocs extrêmes (loi de Pareto généralisée) et niveaux de retour financiers.",
        "inputs": [{"key": "value_column", "label": "Indicateur numérique", "role": "measure", "required": True}],
        "parameters": [],
    },
]


def get_studio_catalog() -> dict[str, Any]:
    executor = AnalyticsToolExecutor()
    return {
        "total_engine_tools": executor.tool_count,
        "featured_tools": STUDIO_CATALOG,
        "all_engine_tools": [
            {
                "name": item["name"],
                "category": item.get("category", ""),
                "source": item.get("source", ""),
                "description": item.get("description", ""),
            }
            for item in executor.available_tools()
        ],
    }


def _extract_payload(tool: str, raw: Mapping[str, Any]) -> Mapping[str, Any]:
    if raw.get("status") == "success" and isinstance(raw.get("result"), Mapping):
        return raw["result"]
    return raw


def _build_studio_summary_and_chart(
    tool: str,
    payload: Mapping[str, Any],
    *,
    frame: pd.DataFrame,
    bindings: Mapping[str, Any],
    call_id: str,
    trace_hash: str,
) -> tuple[str, list[str], dict[str, Any] | None]:
    headline = f"Résultat vérifié · {tool}"
    bullets: list[str] = []
    chart: dict[str, Any] | None = None

    if tool == "descriptive_statistics":
        col = bindings.get("value_column", "indicateur")
        min_v = payload.get("minimum", payload.get("min"))
        max_v = payload.get("maximum", payload.get("max"))
        std_v = next(
            (
                payload[k]
                for k in ("std_population", "std_sample", "standard_deviation", "std_dev", "std")
                if payload.get(k) is not None
            ),
            None,
        )
        mean_v = payload.get("mean")
        med_v = payload.get("median")
        headline = f"Statistiques descriptives de « {col} »"
        bullets = [
            f"Moyenne : {_fmt_fr(mean_v)} · Médiane : {_fmt_fr(med_v)}",
            f"Minimum : {_fmt_fr(min_v)} · Maximum : {_fmt_fr(max_v)}",
            f"Écart-type : {_fmt_fr(std_v)} sur {_fmt_fr(payload.get('count'))} observations.",
        ]
        if all(isinstance(v, (int, float)) for v in (min_v, med_v, mean_v, max_v)):
            chart = {
                "chartType": "bar",
                "meta": {"title": headline, "description": "Synthèse statistique vérifiée.", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "metric",
                "series": [{"dataKey": "value", "label": col, "role": "mean"}],
                "data": [
                    {"metric": "Min", "value": float(min_v)},
                    {"metric": "Médiane", "value": float(med_v)},
                    {"metric": "Moyenne", "value": float(mean_v)},
                    {"metric": "Max", "value": float(max_v)},
                ],
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [],
            }

    elif tool == "outlier_diagnostic":
        col = bindings.get("value_column", "indicateur")
        cnt = int(payload.get("outlier_count") or 0)
        headline = f"{cnt} valeur(s) aberrante(s) détectée(s) sur « {col} »"
        bullets = [
            f"Fourchette normale (Tukey IQR) : [{_fmt_fr(payload.get('lower_fence'))} ; {_fmt_fr(payload.get('upper_fence'))}].",
            f"Taux d'anomalies : {_fmt_fr((payload.get('outlier_rate') or 0) * 100)} % (niveau de risque : {payload.get('risk_level', 'faible')}).",
        ]

    elif tool == "data_quality_report":
        issues = int(payload.get("issue_count") or 0)
        headline = f"Audit qualité : {issues} point(s) d'attention sur {payload.get('executed_check_count', 0)} contrôles"
        bullets = [
            f"Lignes : {payload.get('row_count')} · Colonnes : {payload.get('column_count')} ({payload.get('numeric_column_count')} numériques).",
            f"Statut global : {payload.get('quality_status', 'ok')} (risque : {payload.get('overall_risk_level', 'low')}).",
        ]

    elif tool == "linear_trend":
        slope = payload.get("slope")
        r2 = payload.get("r_squared")
        direction = "haussière" if (slope or 0) > 0 else "baissière" if (slope or 0) < 0 else "stable"
        headline = f"Tendance {direction} confirmée ({_fmt_fr(slope)} / période)"
        bullets = [
            f"Pente estimée : {_fmt_fr(slope)} par période.",
            f"Qualité d'ajustement R² : {_fmt_fr(r2)}.",
        ]
        # Enriched chart with REAL observed values + fitted line!
        t_col = bindings.get("time_column")
        v_col = bindings.get("value_column")
        agg = bindings.get("aggregation") or "sum"
        if t_col and v_col and t_col in frame.columns and v_col in frame.columns:
            view = build_time_series(frame, time_column=t_col, value_column=v_col, aggregation=agg)
            fitted = payload.get("fitted_values") or []
            rows = [
                {
                    "timestamp": ts.strftime("%Y-%m-%d"),
                    "observed": round(float(obs), 2),
                    "fitted": round(float(fit), 2),
                }
                for ts, obs, fit in zip(view.timestamps, view.values, fitted)
            ]
            chart = {
                "chartType": "line",
                "meta": {"title": f"Évolution réelle et tendance · {v_col}", "description": "Valeurs observées comparées à la droite de tendance vérifiée.", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "timestamp",
                "series": [
                    {"dataKey": "observed", "label": f"{v_col} (réel)", "role": "observed"},
                    {"dataKey": "fitted", "label": "Tendance linéaire", "role": "fitted"},
                ],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [],
            }

    elif tool == "mean_shift_change_point":
        if payload.get("detected") is True:
            ts = str(payload.get("change_timestamp") or "")[:10]
            cand = payload.get("strongest_candidate") or {}
            left, right = cand.get("left_mean"), cand.get("right_mean")
            headline = f"Rupture de moyenne détectée autour du {ts}"
            bullets = [
                f"Avant le {ts} : moyenne = {_fmt_fr(left)} · Après : moyenne = {_fmt_fr(right)}.",
            ]
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                chart = {
                    "chartType": "bar",
                    "meta": {"title": f"Rupture détectée autour du {ts}", "description": "Comparaison des moyennes avant et après la bascule.", "footer": f"{tool} · {trace_hash[:12]}"},
                    "xKey": "segment",
                    "series": [{"dataKey": "mean", "label": "Moyenne", "role": "mean"}],
                    "data": [
                        {"segment": "Avant rupture", "mean": round(float(left), 2)},
                        {"segment": "Après rupture", "mean": round(float(right), 2)},
                    ],
                    "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                    "annotations": [{"type": "change_point", "label": "Rupture", "value": ts}],
                    "bands": [],
                }
        else:
            headline = "Aucune rupture brutale détectée"
            bullets = ["Le niveau moyen n'a pas connu de bascule unique dépassant le seuil statistique."]

    elif tool == "rolling_mad_anomaly":
        cnt = int(payload.get("anomaly_count") or 0)
        headline = f"{cnt} anomalie(s) temporelle(s) détectée(s)"
        records = payload.get("records") or []
        bullets = [
            f"{cnt} observation(s) sortent de la norme glissante robuste (fenêtre = {payload.get('window')})."
        ]
        rows = [
            {
                "timestamp": str(r.get("timestamp") or "")[:10],
                "value": round(float(r["value"]), 2),
                "anomaly": round(float(r["value"]), 2) if (r.get("is_anomaly") or r.get("anomaly")) else None,
            }
            for r in records
            if isinstance(r.get("value"), (int, float))
        ]
        if rows:
            chart = {
                "chartType": "line",
                "meta": {"title": "Série observée et anomalies détectées", "description": "Détection sans fuite par écart absolu médian (MAD).", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "timestamp",
                "series": [
                    {"dataKey": "value", "label": "Valeur observée", "role": "observed"},
                    {"dataKey": "anomaly", "label": "Anomalie", "role": "anomaly"},
                ],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [],
            }

    elif tool == "automatic_forecast_with_intervals":
        model_name = payload.get("selected_model", "auto")
        intervals = payload.get("intervals") or []
        total_pred = sum(float(i.get("point_forecast", 0)) for i in intervals)
        headline = f"Prévision {len(intervals)} périodes · Modèle retenu : {model_name}"
        bullets = [
            f"Cumul prévu sur l'horizon : {_fmt_fr(total_pred)}.",
            f"Modèle sélectionné automatiquement par backtest sans fuite : {model_name} (couverture cible {_fmt_fr((payload.get('coverage') or 0.9) * 100)} %).",
        ]
        rows = [
            {
                "timestamp": str(item.get("timestamp") or "")[:10],
                "forecast": round(float(item["point_forecast"]), 2),
                "lower": round(float(item["lower_bound"]), 2),
                "upper": round(float(item["upper_bound"]), 2),
            }
            for item in intervals
        ]
        if rows:
            chart = {
                "chartType": "line",
                "meta": {"title": f"Prévision fiable ({model_name})", "description": "Prévision ponctuelle et intervalle conformal calibré.", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "timestamp",
                "series": [
                    {"dataKey": "forecast", "label": "Prévision", "role": "counterfactual"},
                    {"dataKey": "lower", "label": "Borne basse", "role": "interval_lower"},
                    {"dataKey": "upper", "label": "Borne haute", "role": "interval_upper"},
                ],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [{"lowerKey": "lower", "upperKey": "upper", "label": "Intervalle de confiance"}],
            }

    elif tool in {"one_way_anova", "kruskal_wallis_test"}:
        p = payload.get("p_value")
        stat_key = "mean" if tool == "one_way_anova" else "median"
        headline = (
            "Différence statistiquement confirmée entre les groupes"
            if isinstance(p, (int, float)) and p < 0.05
            else "Aucune différence statistiquement confirmée entre les groupes"
        )
        bullets = [f"p-value = {p:.5f}" if isinstance(p, (int, float)) else "Test exécuté."]
        groups = payload.get("group_statistics") or {}
        rows = [
            {"group": str(k), stat_key: round(float(v[stat_key]), 2)}
            for k, v in groups.items()
            if isinstance(v, Mapping) and isinstance(v.get(stat_key), (int, float))
        ]
        if rows:
            chart = {
                "chartType": "bar",
                "meta": {"title": f"Comparaison par groupe ({stat_key})", "description": headline, "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "group",
                "series": [{"dataKey": stat_key, "label": "Moyenne" if stat_key == "mean" else "Médiane", "role": stat_key}],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [],
            }

    elif tool == "mann_whitney_u_test":
        p = payload.get("p_value")
        a, b = payload.get("first_sample", "A"), payload.get("second_sample", "B")
        headline = (
            f"Écart confirmé entre « {a} » et « {b} »"
            if isinstance(p, (int, float)) and p < 0.05
            else f"Pas d'écart confirmé entre « {a} » et « {b} »"
        )
        bullets = [
            f"p-value = {p:.5f} · Taille d'effet rang-bisériale = {_fmt_fr(payload.get('rank_biserial_effect_size'))}."
            if isinstance(p, (int, float))
            else "Comparaison effectuée."
        ]

    elif tool == "pearson_correlation":
        r = payload.get("coefficient")
        x_col, y_col = bindings.get("x_column", "X"), bindings.get("y_column", "Y")
        strength = "forte" if abs(r or 0) >= 0.7 else "modérée" if abs(r or 0) >= 0.4 else "faible"
        direction = "positive" if (r or 0) >= 0 else "négative"
        headline = f"Corrélation {strength} et {direction} entre « {x_col} » et « {y_col} » (r = {_fmt_fr(r)})"
        bullets = [
            f"Coefficient de Pearson r = {_fmt_fr(r)} sur {_fmt_fr(payload.get('sample_size'))} paires.",
            "Rappel : une corrélation mesure un lien statistique, pas une causalité directe.",
        ]

    elif tool == "ordinary_least_squares_inference":
        r2 = payload.get("r_squared")
        adj_r2 = payload.get("adjusted_r_squared")
        target = payload.get("target_column", "Y")
        headline = f"Régression sur « {target} » · R² = {_fmt_fr((r2 or 0) * 100)} %"
        bullets = [f"R² ajusté : {_fmt_fr((adj_r2 or 0) * 100)} % sur {payload.get('sample_size')} observations."]
        coeffs = payload.get("coefficients") or {}
        rows = []
        for name, info in coeffs.items():
            if not isinstance(info, Mapping):
                continue
            val = info.get("coefficient")
            pv = info.get("p_value")
            if name != "intercept" and isinstance(val, (int, float)):
                sig = "significatif" if isinstance(pv, (int, float)) and pv < 0.05 else "non significatif"
                bullets.append(f"• {name} : effet marginal = {_fmt_fr(val)} ({sig}, p = {pv:.4f})." if isinstance(pv, (int, float)) else f"• {name} : {_fmt_fr(val)}.")
                rows.append({"variable": name, "coefficient": round(float(val), 4)})
        if rows:
            chart = {
                "chartType": "bar",
                "meta": {"title": f"Effets estimés sur {target}", "description": "Coefficients de régression OLS vérifiés.", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "variable",
                "series": [{"dataKey": "coefficient", "label": "Effet marginal", "role": "mean"}],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [],
            }

    elif tool == "bayesian_structural_causal_impact":
        effect = payload.get("absolute_effect")
        rel = payload.get("relative_effect_percent")
        bounds = payload.get("absolute_effect_interval") or [0, 0]
        headline = f"Impact causal estimé : {_fmt_fr(effect)} ({_fmt_fr(rel)} %)"
        bullets = [
            f"Intervalle crédible : [{_fmt_fr(bounds[0])} ; {_fmt_fr(bounds[1])}].",
            f"Total observé post-action : {_fmt_fr(payload.get('observed_post_total'))} vs scénario sans action : {_fmt_fr(payload.get('counterfactual_post_total'))}.",
        ]
        obs = payload.get("observed_post") or []
        cf = payload.get("counterfactual_post_mean") or []
        ints = payload.get("counterfactual_post_interval") or []
        if obs and len(obs) == len(cf) == len(ints):
            rows = [
                {
                    "post_period": idx,
                    "observed": round(float(o), 2),
                    "counterfactual": round(float(c), 2),
                    "counterfactual_lower": round(float(iv[0]), 2),
                    "counterfactual_upper": round(float(iv[1]), 2),
                }
                for idx, (o, c, iv) in enumerate(zip(obs, cf, ints), 1)
            ]
            chart = {
                "chartType": "line",
                "meta": {"title": "Impact causal vérifié", "description": "Réalisé vs scénario contrefactuel sans intervention.", "footer": f"{tool} · {trace_hash[:12]}"},
                "xKey": "post_period",
                "series": [
                    {"dataKey": "observed", "label": "Observé", "role": "observed"},
                    {"dataKey": "counterfactual", "label": "Sans action (estimé)", "role": "counterfactual"},
                    {"dataKey": "counterfactual_lower", "label": "Borne basse", "role": "interval_lower"},
                    {"dataKey": "counterfactual_upper", "label": "Borne haute", "role": "interval_upper"},
                ],
                "data": rows,
                "evidence": {"call_id": call_id, "trace_hash": trace_hash, "tool": tool},
                "annotations": [],
                "bands": [{"lowerKey": "counterfactual_lower", "upperKey": "counterfactual_upper", "label": "Zone crédible"}],
            }

    elif tool == "extreme_value_tail_risk":
        headline = f"Analyse de risque extrême (régime : {payload.get('tail_regime', 'n/a')})"
        bullets = [
            f"Seuil extrême retenu : {_fmt_fr(payload.get('threshold'))} ({payload.get('exceedance_count')} dépassements).",
            f"Paramètres loi de Pareto généralisée : shape = {_fmt_fr(payload.get('gpd_shape'))}, scale = {_fmt_fr(payload.get('gpd_scale'))}.",
        ]

    return headline, bullets, chart


def run_studio_tool(
    *,
    frame: pd.DataFrame,
    tool: str,
    bindings: Mapping[str, Any],
    parameters: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a single deterministic analytics tool directly with full verification and SHA-256 trace."""
    executor = AnalyticsToolExecutor()
    verifier = DeterministicVerifier()
    binder = DatasetBinder()
    params = dict(parameters or {})
    clean_bindings = {k: v for k, v in bindings.items() if v not in (None, "")}
    call_id = f"studio-{uuid4().hex[:10]}"

    trace = ToolCallTrace.planned(
        call_id=call_id,
        tool=tool,
        objective=f"Exécution directe Studio : {tool}",
        reason="Sélection directe par l'utilisateur dans le Studio d'analyses VERA.",
        parameters=params,
        bindings=clean_bindings,
    )

    dropped_rows = 0
    working_frame = frame
    # Transparently exclude rows missing required temporal/group/value cells in Studio
    required_cols = [
        clean_bindings.get(k)
        for k in ("time_column", "value_column", "grouping_column")
        if isinstance(clean_bindings.get(k), str) and clean_bindings.get(k) in frame.columns
    ]
    if required_cols and tool != "data_quality_report":
        filtered = frame.dropna(subset=required_cols)
        dropped_rows = int(len(frame) - len(filtered))
        if dropped_rows > 0:
            working_frame = filtered

    try:
        if tool == "data_quality_report":
            bound_kwargs: dict[str, Any] = {
                "data": {str(col): frame[col].tolist() for col in frame.columns}
            }
        elif tool == "outlier_diagnostic" or tool == "extreme_value_tail_risk":
            col = clean_bindings.get("value_column")
            if not col or col not in frame.columns:
                raise StudioExecutionError("Veuillez sélectionner une colonne numérique valide.")
            bound_kwargs = {"values": [float(x) for x in pd.to_numeric(frame[col], errors="coerce").dropna().tolist()]}
        elif tool in {"rolling_mad_anomaly", "automatic_forecast_with_intervals"}:
            t_col = clean_bindings.get("time_column")
            v_col = clean_bindings.get("value_column")
            agg = clean_bindings.get("aggregation") or "sum"
            if not t_col or not v_col:
                raise StudioExecutionError("Sélectionnez une colonne date et une colonne numérique.")
            view = build_time_series(working_frame, time_column=t_col, value_column=v_col, aggregation=agg)
            bound_kwargs = {
                "time": [t.isoformat() for t in view.timestamps],
                "values": list(view.values),
            }
        elif tool in {"pearson_correlation", "spearman_correlation"}:
            x_col = clean_bindings.get("x_column")
            y_col = clean_bindings.get("y_column")
            if not x_col or not y_col or x_col not in frame.columns or y_col not in frame.columns:
                raise StudioExecutionError("Sélectionnez deux colonnes numériques X et Y.")
            if x_col == y_col:
                raise StudioExecutionError(
                    "Veuillez sélectionner deux colonnes différentes pour Variable X et Variable Y."
                )
            x_num = pd.to_numeric(frame[x_col], errors="coerce")
            y_num = pd.to_numeric(frame[y_col], errors="coerce")
            valid_mask = x_num.notna() & y_num.notna()
            dropped_rows = int(len(frame) - int(valid_mask.sum()))
            bound_kwargs = {
                "x": [float(v) for v in x_num[valid_mask].tolist()],
                "y": [float(v) for v in y_num[valid_mask].tolist()],
            }
        elif tool == "mann_whitney_u_test":
            g_col = clean_bindings.get("grouping_column")
            v_col = clean_bindings.get("value_column")
            if not g_col or not v_col or g_col not in working_frame.columns or v_col not in working_frame.columns:
                raise StudioExecutionError("Sélectionnez une colonne de groupe et un indicateur numérique.")
            mw_bindings = dict(clean_bindings)
            if not mw_bindings.get("group_a") or not mw_bindings.get("group_b"):
                top_groups = (
                    working_frame[g_col]
                    .dropna()
                    .astype(str)
                    .str.strip()
                    .loc[lambda s: s != ""]
                    .value_counts()
                    .index.tolist()
                )
                if len(top_groups) < 2:
                    raise StudioExecutionError("La colonne choisie doit contenir au moins deux groupes distincts.")
                if len(top_groups) > 2:
                    mw_bindings["group_a"] = mw_bindings.get("group_a") or top_groups[0]
                    mw_bindings["group_b"] = (
                        mw_bindings.get("group_b")
                        or next((g for g in top_groups if g != mw_bindings["group_a"]), top_groups[1])
                    )
            mw_trace = ToolCallTrace.planned(
                call_id=call_id,
                tool=tool,
                objective=trace.objective,
                reason=trace.reason,
                parameters=params,
                bindings=mw_bindings,
            )
            bound = binder.bind(mw_trace, working_frame)
            bound_kwargs = dict(bound.bindings)
        elif tool in {"ordinary_least_squares", "ordinary_least_squares_inference"}:
            target = clean_bindings.get("target_column")
            features = clean_bindings.get("feature_columns")
            if not target or not isinstance(features, list) or not features:
                raise StudioExecutionError("Sélectionnez une variable cible (Y) et au moins une variable explicative (X).")
            needed = [target] + [f for f in features if f != target]
            if any(c not in frame.columns for c in needed):
                raise StudioExecutionError("Une ou plusieurs colonnes sélectionnées sont introuvables.")
            sub = frame[needed].dropna()
            dropped_rows = int(len(frame) - len(sub))
            bound_kwargs = {
                "data": {col: [float(v) for v in pd.to_numeric(sub[col], errors="coerce").tolist()] for col in needed},
                "target_column": target,
                "feature_columns": [f for f in features if f != target],
            }
        else:
            bound = binder.bind(trace, working_frame)
            bound_kwargs = dict(bound.bindings)

        running = trace.mark_running()
        result = executor.execute(tool, parameters=params, bindings=bound_kwargs)
        completed = running.complete(result)
        verified, report = verifier.verify(completed)
    except (StudioExecutionError, DataBindingError, DatasetPreparationError) as exc:
        raise StudioExecutionError(str(exc)) from exc
    except Exception as exc:
        raise StudioExecutionError(f"Impossible d'exécuter « {tool} » sur ces colonnes : {exc}") from exc

    payload = _extract_payload(tool, verified.deterministic_result or {})
    headline, bullets, chart = _build_studio_summary_and_chart(
        tool,
        payload,
        frame=working_frame,
        bindings=clean_bindings,
        call_id=verified.call_id,
        trace_hash=verified.trace_hash,
    )
    if dropped_rows > 0:
        bullets.append(
            f"Note : {dropped_rows} ligne(s) incomplète(s) ont été écartées avant le calcul."
        )

    return {
        "call_id": verified.call_id,
        "tool": tool,
        "verification_status": verified.verification_status.value,
        "trace_hash": verified.trace_hash,
        "headline_fr": headline,
        "findings_fr": bullets,
        "chart": chart,
        "report": report.as_dict(),
        "raw_result": payload,
    }
