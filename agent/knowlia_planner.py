"""Knowlia-backed analytics planner and verified-evidence French business narrator.

Privacy & anti-hallucination guarantees:
- Raw dataset rows are NEVER sent to Knowlia.
- Knowlia receives ONLY safe typed schema metadata and the user question during planning.
- Every tool call returned by Knowlia is strictly validated against VERA's tool catalog
  and semantic contracts before any local deterministic execution.
- During narration, Knowlia receives ONLY the verified deterministic summary (never raw rows)
  with web_access forced to "off". A deterministic French fallback guarantees zero downtime.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Mapping, Sequence

import httpx

from agent.meta_planner import (
    MetaModelConfigurationError,
    MetaModelError,
    MetaPlanningResult,
    _normalized_catalog,
    _required_text,
    _safe_dataset_context,
    _validate_bindings,
    _validate_semantic_tool_contract,
    build_meta_tools,
)
from agent.tool_call_trace import ToolCallTrace


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise MetaModelError("Knowlia returned an empty planning response.")
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MetaModelError("Knowlia returned invalid JSON for the analysis plan.") from exc
    if not isinstance(parsed, dict):
        raise MetaModelError("Knowlia analysis plan must be a JSON object.")
    return parsed


class KnowliaClient:
    """Thin HTTP client for Knowlia's POST /public/v1/generate endpoint."""

    DEFAULT_BASE_URL = "https://knowlia.koryxa.fr"
    DEFAULT_TENANT_ID = "vera"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        tenant_id: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 45.0,
        http_client: Any | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("KNOWLIA_BASE_URL") or self.DEFAULT_BASE_URL
        ).strip().rstrip("/")
        self.api_key = (api_key or os.environ.get("KNOWLIA_API_KEY") or "").strip()
        self.tenant_id = (
            tenant_id or os.environ.get("KNOWLIA_TENANT_ID") or self.DEFAULT_TENANT_ID
        ).strip()
        self.model = (model or os.environ.get("KNOWLIA_MODEL") or "").strip() or None
        self.timeout_seconds = float(timeout_seconds)
        self._http_client = http_client

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def generate(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float = 0.1,
        max_tokens: int = 1200,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.configured and self._http_client is None:
            raise MetaModelConfigurationError(
                "KNOWLIA_API_KEY is required to call Knowlia."
            )
        payload: dict[str, Any] = {
            "tenant_id": self.tenant_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "web_access": "off",
            "metadata": metadata or {"source": "vera-v1"},
        }
        if self.model:
            payload["model"] = self.model
        headers = {
            "X-Knowlia-Api-Key": self.api_key,
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/public/v1/generate"
        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
        except Exception as exc:
            raise MetaModelError("Knowlia planning request failed.") from exc

        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
        if not isinstance(data, dict) or not isinstance(data.get("content"), str):
            raise MetaModelError("Knowlia returned an unexpected response payload.")
        return data


class KnowliaPlanner:
    """VERA PlanningProvider powered by Knowlia (/public/v1/generate, web_access='off')."""

    provider = "knowlia"

    def __init__(
        self,
        *,
        client: KnowliaClient | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        tenant_id: str | None = None,
        model: str | None = None,
        max_initial_calls: int = 4,
    ) -> None:
        self.max_initial_calls = max(1, min(int(max_initial_calls), 4))
        self.client = client or KnowliaClient(
            base_url=base_url,
            api_key=api_key,
            tenant_id=tenant_id,
            model=model,
        )
        if not self.client.configured and self.client._http_client is None:
            raise MetaModelConfigurationError(
                "KNOWLIA_API_KEY is required when using KnowliaPlanner."
            )

    def plan(
        self,
        question: str,
        *,
        dataset_context: Mapping[str, Any],
        tool_catalog: Sequence[Mapping[str, Any]],
    ) -> MetaPlanningResult:
        question_text = _required_text(question, "question")
        safe_context = _safe_dataset_context(dataset_context)
        normalized_catalog = _normalized_catalog(tool_catalog)
        allowed_names = {item["name"] for item in normalized_catalog}
        tools = build_meta_tools(normalized_catalog, dataset_context=safe_context)

        system_prompt = (
            "Tu es le planificateur analytique de VERA. Tu choisis quels outils déterministes "
            "exécuter pour répondre rigoureusement à la question de l'utilisateur.\n"
            "RÈGLES STRICTES :\n"
            "1. Réponds UNIQUEMENT par un objet JSON valide, sans texte avant ni après.\n"
            "2. Ne calcule JAMAIS de chiffres toi-même et n'invente aucune donnée brute.\n"
            "3. Utilise UNIQUEMENT les noms d'outils présents dans le catalogue fourni et les noms "
            "de colonnes exacts présents dans le contexte.\n"
            "4. Choisis entre 1 et "
            f"{self.max_initial_calls} appels indépendants (source_call_ids doit être []).\n"
            "5. Pour les outils temporels (linear_trend, mean_shift_change_point, variance_shift_change_point, "
            "bayesian_structural_causal_impact), mets time_column, value_column, aggregation ('sum' ou 'mean') "
            "et intervention_date (si causal) dans 'bindings', JAMAIS dans 'parameters'.\n"
            "6. Pour linear_trend, one_way_anova, kruskal_wallis_test, 'parameters' DOIT être {}.\n"
            "7. Pour one_way_anova, kruskal_wallis_test, mann_whitney_u_test, mets grouping_column et value_column "
            "dans 'bindings' (choisis uniquement une colonne catégorielle à faible cardinalité unique_count <= 30, JAMAIS un identifiant unique comme ID_Commande ou Client_ID).\n"
            "8. Pour pearson_correlation ou spearman_correlation, mets x_column et y_column (deux colonnes numériques distinctes) dans 'bindings' et {} dans 'parameters'.\n"
            "9. Format JSON attendu :\n"
            '{"assistant_content": "Courte explication du plan en français", '
            '"tool_calls": [{"call_id": "call-1", "tool": "nom_outil", '
            '"objective": "Objectif analytique", "reason": "Pourquoi cet outil", '
            '"parameters": {}, "bindings": {}}]}'
        )
        compact_tools = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "bindings_schema": t["function"]["parameters"]["properties"]["bindings"],
                "parameters_schema": t["function"]["parameters"]["properties"]["parameters"],
            }
            for t in tools
        ]
        user_prompt = (
            f"Question utilisateur :\n{question_text}\n\n"
            "Métadonnées sécurisées du dataset (aucune ligne brute) :\n"
            + json.dumps(safe_context, sort_keys=True, ensure_ascii=False)
            + "\n\nCatalogue d'outils autorisés :\n"
            + json.dumps(compact_tools, ensure_ascii=False)
        )

        data = self.client.generate(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=1400,
            metadata={"source": "vera-v1", "stage": "planning"},
        )
        plan_obj = _extract_json_object(data["content"])
        raw_calls = plan_obj.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise MetaModelError("Knowlia 'tool_calls' must be a list.")
        if len(raw_calls) > self.max_initial_calls:
            raw_calls = raw_calls[: self.max_initial_calls]

        traces: list[ToolCallTrace] = []
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()

        for index, raw_call in enumerate(raw_calls, start=1):
            if not isinstance(raw_call, Mapping):
                raise MetaModelError("Each Knowlia tool call must be an object.")
            call_id = str(raw_call.get("call_id") or f"knowlia-{index}").strip()
            if call_id in seen_ids:
                call_id = f"knowlia-{index}"
            seen_ids.add(call_id)

            tool_name = _required_text(raw_call.get("tool"), "tool")
            if tool_name not in allowed_names:
                raise MetaModelError(f"Knowlia requested unknown analytics tool: {tool_name!r}.")

            objective = _required_text(
                raw_call.get("objective") or f"Exécuter {tool_name} pour répondre à la question.",
                "objective",
            )
            reason = _required_text(
                raw_call.get("reason") or f"Méthode sélectionnée par Knowlia pour {tool_name}.",
                "reason",
            )
            parameters = raw_call.get("parameters") or {}
            if not isinstance(parameters, Mapping):
                raise MetaModelError(f"Tool call {call_id!r} 'parameters' must be an object.")
            clean_parameters = dict(parameters)
            bindings = _validate_bindings(raw_call.get("bindings") or {})

            # Clean common LLM placements safely ONLY if explicitly valid for strict tools
            if tool_name in {"linear_trend", "one_way_anova", "kruskal_wallis_test"} and clean_parameters:
                if "aggregation" in clean_parameters and "aggregation" not in bindings and tool_name == "linear_trend":
                    bindings["aggregation"] = clean_parameters.pop("aggregation")
                clean_parameters = {}

            _validate_semantic_tool_contract(
                tool_name,
                clean_parameters,
                bindings,
                call_id,
                dataset_context=safe_context,
            )

            signature = json.dumps([tool_name, clean_parameters, bindings], sort_keys=True)
            if signature in seen_signatures:
                continue
            seen_signatures.add(signature)

            traces.append(
                ToolCallTrace.planned(
                    call_id=call_id,
                    tool=tool_name,
                    objective=objective,
                    reason=reason,
                    parameters=clean_parameters,
                    bindings=bindings,
                    source_call_ids=(),
                )
            )

        # If the user asked an open-ended interpretation/summary question and Knowlia
        # returned no tool calls, fall back to deterministic local exploratory planning
        # so the assistant always replies with verified numbers instead of an empty turn.
        if not traces:
            from agent.local_planner import LocalIntentPlanner

            return LocalIntentPlanner().plan(
                question_text,
                dataset_context=safe_context,
                tool_catalog=normalized_catalog,
            )

        return MetaPlanningResult(
            traces=tuple(traces),
            assistant_content=str(plan_obj.get("assistant_content") or ""),
            finish_reason="stop",
            model=str(data.get("model") or "knowlia"),
            usage=dict(data.get("usage") or {}),
            planning_turns=1,
        )


def _fmt_fr(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    magnitude = abs(value)
    if magnitude >= 1000:
        return f"{value:,.0f}".replace(",", " ")
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".replace(".", ",")


def build_deterministic_french_brief(brief_dict: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministic French business translation of a verified DecisionBrief (zero LLM needed)."""
    evidence_items = ((brief_dict.get("evidence") or {}).get("items") or [])
    headlines: list[str] = []
    findings_fr: list[str] = []
    actions_fr: list[str] = []
    caveats_fr: list[str] = []

    for item in evidence_items:
        tool = item.get("tool", "")
        raw_result = item.get("result") or {}
        payload = (
            raw_result.get("result")
            if raw_result.get("status") == "success" and isinstance(raw_result.get("result"), Mapping)
            else raw_result
        )
        if not isinstance(payload, Mapping):
            continue

        if tool == "linear_trend":
            slope = payload.get("slope")
            r2 = payload.get("r_squared")
            if isinstance(slope, (int, float)):
                if slope < 0:
                    headlines.append("Tendance générale à la baisse confirmée")
                    findings_fr.append(
                        f"Votre indicateur recule en moyenne de {_fmt_fr(abs(slope))} par période"
                        + (f" (tendance expliquant {_fmt_fr(r2 * 100)} % des variations)." if isinstance(r2, (int, float)) else ".")
                    )
                    actions_fr.append("Identifiez les produits ou canaux qui tirent la tendance vers le bas pour agir rapidement.")
                elif slope > 0:
                    headlines.append("Tendance générale en hausse confirmée")
                    findings_fr.append(
                        f"Votre indicateur progresse en moyenne de +{_fmt_fr(slope)} par période"
                        + (f" (R² = {_fmt_fr(r2)})." if isinstance(r2, (int, float)) else ".")
                    )
                    actions_fr.append("Capitalisez sur les moteurs actuels de croissance et sécurisez vos stocks / capacités.")
                else:
                    headlines.append("Activité globalement stable sur la période")
                    findings_fr.append("Aucune pente haussière ou baissière marquée n'est observée.")

        elif tool == "mean_shift_change_point":
            if payload.get("detected") is True:
                ts = str(payload.get("change_timestamp") or "")[:10]
                cand = payload.get("strongest_candidate") or {}
                left = cand.get("left_mean")
                right = cand.get("right_mean")
                if isinstance(left, (int, float)) and isinstance(right, (int, float)) and left != 0:
                    pct = ((right - left) / abs(left)) * 100.0
                    direction = "chute" if right < left else "hausse"
                    headlines.append(f"Rupture nette détectée autour du {ts}")
                    findings_fr.append(
                        f"Un changement brutal ({direction} de {_fmt_fr(abs(pct))} %) s'est produit autour du {ts} : "
                        f"la moyenne est passée de {_fmt_fr(left)} à {_fmt_fr(right)}."
                    )
                else:
                    headlines.append(f"Changement de régime détecté autour du {ts}")
                    findings_fr.append(f"Une rupture de niveau est confirmée autour du {ts}.")
                actions_fr.append(f"Vérifiez ce qui s'est passé dans votre activité autour du {ts} (prix, rupture de stock, pub ou saisonnalité).")
            else:
                findings_fr.append("Aucune rupture brutale unique n'a été détectée sur la période analysée.")

        elif tool == "variance_shift_change_point":
            if payload.get("detected") is True:
                ts = str(payload.get("change_timestamp") or "")[:10]
                findings_fr.append(f"La stabilité des résultats a changé autour du {ts} (variation de volatilité détectée).")
            else:
                findings_fr.append("La variabilité de l'activité est restée relativement stable.")

        elif tool in {"one_way_anova", "kruskal_wallis_test"}:
            p = payload.get("p_value")
            groups = payload.get("group_statistics") or {}
            stat_key = "mean" if tool == "one_way_anova" else "median"
            stat_label = "moyenne" if stat_key == "mean" else "médiane"
            ranked = sorted(
                [
                    (name, stats.get(stat_key))
                    for name, stats in groups.items()
                    if isinstance(stats, Mapping) and isinstance(stats.get(stat_key), (int, float))
                ],
                key=lambda x: x[1],
                reverse=True,
            )
            if isinstance(p, (int, float)) and p < 0.05:
                headlines.append("Écarts réels et confirmés entre vos segments")
                if len(ranked) >= 2:
                    ratio_txt = ""
                    if ranked[-1][1] > 0 and ranked[0][1] > 0:
                        ratio = ranked[0][1] / ranked[-1][1]
                        if ratio >= 1.2:
                            ratio_txt = f" (soit {_fmt_fr(ratio)}× plus élevé)"
                    findings_fr.append(
                        f"Les écarts entre groupes sont bien réels et ne relèvent pas du hasard : "
                        f"« {ranked[0][0]} » est en tête ({stat_label} : {_fmt_fr(ranked[0][1])}) "
                        f"contre « {ranked[-1][0]} » en bas ({stat_label} : {_fmt_fr(ranked[-1][1])}){ratio_txt}."
                    )
                actions_fr.append(
                    "Comparez les marges et volumes des segments en tête face aux segments faibles pour décider où concentrer vos efforts."
                )
            else:
                headlines.append("Pas d'écart confirmé entre les groupes")
                findings_fr.append("Les différences observées entre groupes peuvent encore relever de fluctuations normales.")

        elif tool == "mann_whitney_u_test":
            p = payload.get("p_value")
            a = payload.get("first_sample", "Groupe A")
            b = payload.get("second_sample", "Groupe B")
            if isinstance(p, (int, float)) and p < 0.05:
                headlines.append(f"Différence confirmée entre {a} et {b}")
                findings_fr.append(f"La comparaison entre « {a} » et « {b} » montre un écart statistiquement significatif.")
            else:
                findings_fr.append(f"Aucun écart statistiquement significatif n'est confirmé entre « {a} » et « {b} ».")

        elif tool == "bayesian_structural_causal_impact":
            effect = payload.get("absolute_effect")
            rel = payload.get("relative_effect_percent")
            bounds = payload.get("absolute_effect_interval")
            if isinstance(bounds, (list, tuple)) and len(bounds) == 2 and all(isinstance(x, (int, float)) for x in bounds):
                if bounds[0] > 0:
                    headlines.append("Impact positif estimé de l'action / campagne")
                    findings_fr.append(
                        f"Par rapport au scénario sans action, l'effet estimé est positif : "
                        f"+{_fmt_fr(effect)} ({f'+{_fmt_fr(rel)} %' if isinstance(rel, (int, float)) else ''}), "
                        f"fourchette crédible [{_fmt_fr(bounds[0])} ; {_fmt_fr(bounds[1])}]."
                    )
                    actions_fr.append("Comparez ce gain net au budget investi avant de déployer cette action plus largement.")
                elif bounds[1] < 0:
                    headlines.append("Impact négatif estimé de l'action / campagne")
                    findings_fr.append(
                        f"L'effet estimé après l'intervention est négatif ({_fmt_fr(effect)})."
                    )
                    actions_fr.append("Revoyez le ciblage, l'offre ou la marge de cette campagne avant de la reconduire.")
                else:
                    headlines.append("Impact de l'action encore incertain")
                    findings_fr.append(
                        f"L'effet estimé ({_fmt_fr(effect)}) reste incertain car la fourchette inclut zéro "
                        f"[{_fmt_fr(bounds[0])} ; {_fmt_fr(bounds[1])}]."
                    )
                    actions_fr.append("Collectez quelques jours de données supplémentaires avant de conclure sur la rentabilité.")
            caveats_fr.append("L'impact causal dépend des hypothèses du scénario de référence (ce n'est pas une preuve absolue).")

        elif tool == "descriptive_statistics":
            mean = payload.get("mean")
            median = payload.get("median")
            if isinstance(mean, (int, float)):
                findings_fr.append(
                    f"Statistiques vérifiées : moyenne = {_fmt_fr(mean)}"
                    + (f", médiane = {_fmt_fr(median)}" if isinstance(median, (int, float)) else "")
                    + "."
                )

        elif tool in {"pearson_correlation", "spearman_correlation"}:
            r = payload.get("coefficient")
            n = payload.get("sample_size")
            if isinstance(r, (int, float)):
                strength = "forte" if abs(r) >= 0.7 else "modérée" if abs(r) >= 0.4 else "faible"
                direction = "positive" if r >= 0 else "négative"
                headlines.append(f"Corrélation {strength} ({direction}) confirmée")
                findings_fr.append(
                    f"Coefficient de corrélation r = {_fmt_fr(r)}"
                    + (f" calculé sur {_fmt_fr(n)} observations." if isinstance(n, (int, float)) else ".")
                )
                caveats_fr.append("Une corrélation statistique mesure une évolution conjointe, pas un lien de cause à effet.")

    if not headlines:
        headlines = ["Analyse vérifiée terminée avec succès"]
    if not findings_fr:
        findings_fr = [str(f) for f in (brief_dict.get("findings") or [])] or [
            "Les calculs statistiques ont été exécutés et vérifiés localement."
        ]
    if not actions_fr:
        actions_fr = [
            "Utilisez ces résultats vérifiés pour ajuster vos priorités commerciales ou financières, et approfondissez un angle précis dans le Studio d'analyses."
        ]

    summary_fr = " ".join(findings_fr[:2])
    return {
        "headline_fr": " · ".join(dict.fromkeys(headlines))[:180],
        "summary_fr": summary_fr,
        "findings_fr": list(dict.fromkeys(findings_fr)),
        "actions_fr": list(dict.fromkeys(actions_fr)),
        "caveats_fr": list(dict.fromkeys(caveats_fr)),
        "narrator": "deterministic_fr",
    }


def _sanitize_french_narration(text: str, *, allow_euro: bool) -> str:
    """Clean minor statistical/editorial slips without altering verified numbers."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return cleaned
    # Never display "p = 0" or "p=0" (statistically imprecise floating-point underflow).
    cleaned = re.sub(r"\bp\s*=\s*0(?:\.0+|,0+)?\b", "p < 0,0001", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"(p-value[^.,;]*?\best\s+)0(?:\.0+|,0+)?\b",
        r"\1inférieure à 0,0001",
        cleaned,
        flags=re.IGNORECASE,
    )
    # French grammatical gender for "statistique"
    cleaned = re.sub(r"\bLe statistique\b", "La statistique", cleaned)
    cleaned = re.sub(r"\ble statistique\b", "la statistique", cleaned)
    # Strip hallucinated euro symbol if no euro currency was present in source data/question.
    if not allow_euro:
        cleaned = re.sub(r"(\d)\s*€", r"\1", cleaned)
    return cleaned


class KnowliaNarrator:
    """Optional Knowlia-powered French business narrator with deterministic fallback."""

    def __init__(self, client: KnowliaClient | None = None) -> None:
        self.client = client or KnowliaClient()

    def narrate(self, *, question: str, brief_dict: Mapping[str, Any]) -> dict[str, Any]:
        fallback = build_deterministic_french_brief(brief_dict)
        if not self.client.configured and self.client._http_client is None:
            return fallback

        compact_payload = {
            "question": question,
            "headline": brief_dict.get("headline"),
            "findings": brief_dict.get("findings", []),
            "caveats": brief_dict.get("caveats", []),
            "next_action": brief_dict.get("next_action"),
            "tools_used": brief_dict.get("tools_used", []),
        }
        source_blob = json.dumps(compact_payload, ensure_ascii=False)
        allow_euro = ("€" in source_blob) or ("eur" in question.lower()) or ("euro" in question.lower())
        system_prompt = (
            "Tu es un conseiller métier et data analyst extrêmement pédagogue. "
            "On te donne uniquement des résultats DÉJÀ CALCULÉS ET VÉRIFIÉS par VERA. "
            "Ton rôle : répondre en français simple, limpide et actionnable pour une personne QUI N'EST PAS DU DOMAINE "
            "(dirigeant, commerçant, manager, étudiant), tout en restant 100 % fidèle aux chiffres vérifiés.\n"
            "RÈGLES STRICTES :\n"
            "1. N'invente AUCUN chiffre et AUCUNE devise (€, $, FCFA) si elle n'apparaît pas explicitement dans les données fournies.\n"
            "2. Commence par une réponse directe et claire à la question (Oui/Non + ampleur concrète en langage courant, ex. rapport entre le plus haut et le plus bas).\n"
            "3. ÉVITE le jargon statistique brut dans la synthèse et les constats : n'écris pas « statistique F », « eta-squared », « test post-hoc de Tukey » ou « p-value = 0 » "
            "(ces preuves techniques sont déjà affichées dans la section « Preuve & Détails statistiques »). "
            "Traduis-les en français clair (ex. « écart confirmé, quasiment aucune chance que ce soit dû au hasard », "
            "« ce critère explique à lui seul 12,4 % des variations observées »). Si tu mentionnes une p-value nulle, écris toujours « p < 0,0001 », JAMAIS « p = 0 ».\n"
            "4. Propose 2 pistes d'action métier concrètes et utiles (ne propose jamais « d'examiner les moyennes » si elles sont déjà affichées, ni de « lancer un test de Tukey » sans expliquer quoi décider).\n"
            "5. Réponds UNIQUEMENT par un objet JSON valide :\n"
            '{"headline_fr": "Titre court, clair et orienté réponse", '
            '"summary_fr": "Réponse directe en 2 phrases simples compréhensibles sans formation en statistiques", '
            '"findings_fr": ["Constat concret et chiffré 1", "Constat concret et chiffré 2", "Constat 3"], '
            '"actions_fr": ["Action métier concrète 1", "Action métier concrète 2"], '
            '"caveats_fr": ["Précaution simple en français courant"]}'
        )
        try:
            data = self.client.generate(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": source_blob},
                ],
                temperature=0.2,
                max_tokens=700,
                metadata={"source": "vera-v1", "stage": "narration"},
            )
            parsed = _extract_json_object(data["content"])
            headline_fr = _sanitize_french_narration(
                str(parsed.get("headline_fr") or "").strip(), allow_euro=allow_euro
            ) or fallback["headline_fr"]
            summary_fr = _sanitize_french_narration(
                str(parsed.get("summary_fr") or "").strip(), allow_euro=allow_euro
            ) or fallback["summary_fr"]
            findings_fr = [
                _sanitize_french_narration(str(x).strip(), allow_euro=allow_euro)
                for x in (parsed.get("findings_fr") or [])
                if str(x).strip()
            ] or fallback["findings_fr"]
            actions_fr = [
                _sanitize_french_narration(str(x).strip(), allow_euro=allow_euro)
                for x in (parsed.get("actions_fr") or [])
                if str(x).strip()
            ] or fallback["actions_fr"]
            caveats_fr = [
                _sanitize_french_narration(str(x).strip(), allow_euro=allow_euro)
                for x in (parsed.get("caveats_fr") or [])
                if str(x).strip()
            ] or fallback["caveats_fr"]
            return {
                "headline_fr": headline_fr,
                "summary_fr": summary_fr,
                "findings_fr": findings_fr,
                "actions_fr": actions_fr,
                "caveats_fr": caveats_fr,
                "narrator": f"knowlia:{data.get('provider', 'cloud')}",
            }
        except Exception:
            return fallback
