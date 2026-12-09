"""One analysis service shared by synchronous HTTP and event streaming."""
from typing import Any, Callable

from fastapi.encoders import jsonable_encoder

from agent.events import AnalysisCancelled, AnalysisEventEmitter
from agent.knowlia_planner import KnowliaClient, KnowliaNarrator, KnowliaPlanner, build_deterministic_french_brief
from agent.local_planner import LocalIntentPlanner
from agent.pipeline import VerifiedAnalyticsPipeline
from agent.tool_catalog_selector import _normalize


_FOLLOWUP_MARKERS = (
    "explique",
    "expliquer",
    "explication",
    "ce resultat",
    "ces resultats",
    "cette analyse",
    "plus simple",
    "vulgarise",
    "en clair",
    "veut dire",
    "signifie",
    "interpreter",
    "interpretation",
    "detaille",
    "developpe",
)


def _is_followup_question(question: str) -> bool:
    q = _normalize(question)
    return any(m in q for m in _FOLLOWUP_MARKERS)


def _latest_succeeded_brief(
    *,
    dataset_id: str,
    owner_id: str,
    analyses: dict[str, Any],
    store: Any | None,
) -> dict[str, Any] | None:
    if store is not None:
        try:
            recent = store.list_analyses(owner_id=owner_id, dataset_id=dataset_id, limit=10)
            for item in recent:
                if item.get("succeeded"):
                    full = store.get_analysis(item["analysis_id"])
                    if isinstance(full, dict) and isinstance(full.get("decision_brief"), dict):
                        return full
        except Exception:
            pass
    for item in reversed(list(analyses.values())):
        if (
            isinstance(item, dict)
            and item.get("dataset_id") == dataset_id
            and item.get("succeeded")
            and isinstance(item.get("decision_brief"), dict)
        ):
            return item
    return None


def _brief_payload(brief: Any) -> Any:
    if hasattr(brief, 'as_dict') and callable(brief.as_dict):
        return jsonable_encoder(brief.as_dict())
    return jsonable_encoder(brief)


def run_analysis(
    *,
    analysis_id: str,
    dataset_id: str,
    question: str,
    dataset: dict[str, Any],
    planner_factory: Callable[[], Any],
    analyses: dict[str, Any],
    events: AnalysisEventEmitter | None = None,
    narrator: KnowliaNarrator | None = None,
    store: Any | None = None,
    owner_id: str = "guest_demo",
) -> dict[str, Any]:
    emit = events.emit if events is not None else lambda *args, **kwargs: None
    emit('analysis_started')

    # 1. Handle conversational follow-up ("Tu peux m'expliquer au mieux ce resultat??")
    if _is_followup_question(question):
        prev = _latest_succeeded_brief(
            dataset_id=dataset_id, owner_id=owner_id, analyses=analyses, store=store
        )
        if prev is not None and isinstance(prev.get("decision_brief"), dict):
            prev_brief = dict(prev["decision_brief"])
            emit('decision_brief_started')
            followup_prompt = (
                f"Question de suivi de l'utilisateur sur le résultat précédent : {question}\n"
                "Explique ce résultat très simplement, étape par étape, avec des mots du quotidien "
                "pour quelqu'un qui n'est pas statisticien, en t'appuyant uniquement sur les chiffres déjà vérifiés."
            )
            if narrator is not None:
                french = narrator.narrate(question=followup_prompt, brief_dict=prev_brief)
            else:
                french = build_deterministic_french_brief(prev_brief)
            prev_brief['french_summary'] = french
            payload: dict[str, Any] = {
                'analysis_id': analysis_id,
                'dataset_id': dataset_id,
                'question': question,
                'succeeded': True,
                'exhausted': False,
                'unresolved_call_ids': [],
                'steps': prev.get('steps') or [],
                'final_status': 'verified',
                'decision_brief': prev_brief,
                'visualizations': [],
            }
            emit('decision_brief_built')
            encoded = jsonable_encoder(payload)
            analyses[analysis_id] = encoded
            if store is not None:
                store.save_analysis(
                    analysis_id=analysis_id,
                    dataset_id=dataset_id,
                    owner_id=owner_id,
                    question=question,
                    payload=encoded,
                    mode='ai',
                )
            emit('analysis_completed', succeeded=True, analyses=len(payload['steps']),
                 verified=1, visualizations=0, unresolved=0, exhausted=False)
            return encoded

    primary_planner = planner_factory()
    pipeline = VerifiedAnalyticsPipeline(primary_planner)
    result = pipeline.run(question, dataset=dataset['frame'], dataset_context=dataset['profile'], events=events)

    # 2. Deterministic recovery fallback if Knowlia LLM planner picked an invalid/failing tool
    if not result.succeeded and isinstance(primary_planner, KnowliaPlanner):
        fallback_pipeline = VerifiedAnalyticsPipeline(LocalIntentPlanner())
        fallback_result = fallback_pipeline.run(
            question, dataset=dataset['frame'], dataset_context=dataset['profile'], events=events
        )
        if fallback_result.succeeded:
            result = fallback_result
    payload: dict[str, Any] = {
        'analysis_id': analysis_id, 'dataset_id': dataset_id, 'question': question,
        'succeeded': result.succeeded, 'exhausted': result.exhausted,
        'unresolved_call_ids': list(result.unresolved_call_ids),
        'steps': [step.as_dict() for step in result.steps],
        'final_status': result.final_trace.verification_status.value if result.final_trace else None,
        'decision_brief': None, 'visualizations': [],
    }
    if result.succeeded:
        emit('decision_brief_started')
        brief = result.build_decision_brief()
        brief_dict = _brief_payload(brief)
        if isinstance(brief_dict, dict):
            if narrator is not None:
                french = narrator.narrate(question=question, brief_dict=brief_dict)
            else:
                french = build_deterministic_french_brief(brief_dict)
            brief_dict['french_summary'] = french
        payload['decision_brief'] = brief_dict
        emit('decision_brief_built')
        emit('visualizations_started')
        payload['visualizations'] = [spec.as_dict() for spec in result.build_visualizations()]
        emit('visualizations_built', count=len(payload['visualizations']))
    encoded = jsonable_encoder(payload)
    if events is not None and events.cancelled.is_set():
        raise AnalysisCancelled()
    analyses[analysis_id] = encoded
    if store is not None:
        store.save_analysis(
            analysis_id=analysis_id,
            dataset_id=dataset_id,
            owner_id=owner_id,
            question=question,
            payload=encoded,
            mode='ai',
        )
    emit('analysis_completed', succeeded=result.succeeded, analyses=len(result.steps),
         verified=sum(step.trace.verification_status.value == 'verified' for step in result.steps),
         visualizations=len(payload['visualizations']), unresolved=len(result.unresolved_call_ids),
         exhausted=result.exhausted)
    return encoded
