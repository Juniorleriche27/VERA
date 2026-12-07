"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowUp,
  Check,
  CheckCircle2,
  Copy,
  Fingerprint,
  Loader2,
  Printer,
  ShieldCheck,
} from "lucide-react";
import { VerifiedChart } from "@/components/verified-chart";
import type { AnalysisEvent, AnalysisResponse } from "@/types/vera";

export interface ChatTurn {
  id: string;
  question: string;
  analysis?: AnalysisResponse;
  error?: string;
  pending?: boolean;
}

interface AssistantTabProps {
  datasetName: string;
  question: string;
  setQuestion: (value: string) => void;
  suggestedQuestions: string[];
  turns: ChatTurn[];
  busy: boolean;
  events: AnalysisEvent[];
  onRun: (customQuestion?: string) => void;
}

function eventLabelFr(ev: AnalysisEvent): string {
  switch (ev.event) {
    case "analysis_started":
      return "Préparation de l'analyse";
    case "planning_started":
      return "Sélection des méthodes statistiques adaptées";
    case "tools_selected":
      return "Plan de calcul validé";
    case "tool_started":
      return "Calcul déterministe en cours";
    case "tool_verified":
      return "Vérification numérique réussie";
    case "decision_brief_built":
      return "Mise en forme de la synthèse";
    case "visualizations_built":
      return "Génération des graphiques";
    case "analysis_completed":
      return "Analyse terminée";
    default:
      return "Traitement en cours";
  }
}

export function AssistantTab({
  datasetName,
  question,
  setQuestion,
  suggestedQuestions,
  turns,
  busy,
  events,
  onRun,
}: AssistantTabProps) {
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Starts centered in the middle; moves smoothly and stays locked at bottom once typing or conversing
  const isDocked = turns.length > 0 || busy || question.trim().length > 0;

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns, events.length]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [question]);

  function handleCopySummary(turnId: string, analysis: AnalysisResponse) {
    const brief = analysis.decision_brief;
    if (!brief) return;
    const fr = brief.french_summary;
    const lines = [
      `VERA — Analyse vérifiée (${datasetName})`,
      `Question : ${brief.question}`,
      ``,
      fr?.headline_fr || brief.headline,
      fr?.summary_fr || "",
      ``,
      `Points clés :`,
      ...(fr?.findings_fr || brief.findings).map((f) => `• ${f}`),
      ``,
      `Actions recommandées :`,
      ...(fr?.actions_fr || [brief.next_action]).map((a) => `→ ${a}`),
    ];
    void navigator.clipboard.writeText(lines.join("\n")).then(() => {
      setCopiedId(turnId);
      setTimeout(() => setCopiedId(null), 2000);
    });
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!busy && question.trim()) {
        onRun();
      }
    }
  }

  return (
    <div className="flex h-full flex-col">
      {/* Scrollable conversation area */}
      <div
        className={`flex-1 overflow-y-auto px-4 transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] sm:px-6 lg:px-10 ${
          isDocked ? "pt-6 pb-8" : "flex flex-col justify-end pb-6"
        }`}
      >
        <div className="mx-auto w-full max-w-[860px]">
          {turns.length === 0 && (
            <div
              className={`text-center transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                isDocked ? "mb-4 opacity-70" : "mb-6"
              }`}
            >
              <h1 className="text-2xl font-bold tracking-tight text-slate-950 sm:text-3xl">
                Que souhaitez-vous analyser ?
              </h1>
              <p className="mt-2 text-sm text-slate-500">
                Posez une question sur <span className="font-medium text-slate-700">{datasetName}</span> — chaque chiffre est calculé et vérifié localement.
              </p>
            </div>
          )}

          {/* Conversation thread */}
          {turns.length > 0 && (
            <div className="space-y-8">
              {turns.map((turn) => {
                const brief = turn.analysis?.decision_brief;
                const fr = brief?.french_summary;

                return (
                  <div key={turn.id} className="space-y-4">
                    {/* User message bubble */}
                    <div className="flex justify-end">
                      <div className="max-w-[82%] rounded-2xl rounded-br-md bg-[#1D4ED8] px-4 py-3 text-sm font-medium leading-relaxed text-white shadow-xs">
                        {turn.question}
                      </div>
                    </div>

                    {/* Pending live progress */}
                    {turn.pending && (
                      <div
                        className="card p-5"
                        aria-live="polite"
                        aria-label="Analyse en cours"
                      >
                        <div className="flex items-center gap-2.5 text-xs font-semibold text-[#1D4ED8]">
                          <Loader2
                            size={15}
                            className="animate-spin"
                            aria-hidden="true"
                          />
                          <span>Analyse vérifiée en cours...</span>
                        </div>
                        {events.length > 0 && (
                          <ul className="mt-3 space-y-1.5">
                            {events.slice(-4).map((ev) => (
                              <li
                                key={`${ev.seq}-${ev.event}`}
                                className="flex items-center gap-2 text-xs text-slate-600"
                              >
                                <CheckCircle2
                                  size={13}
                                  className="shrink-0 text-emerald-600"
                                  aria-hidden="true"
                                />
                                <span>{eventLabelFr(ev)}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}

                    {/* Error bubble */}
                    {turn.error && (
                      <div
                        role="alert"
                        className="flex items-start gap-3 rounded-2xl border border-red-200/80 bg-red-50/80 px-4 py-3.5 text-sm text-red-800"
                      >
                        <AlertCircle
                          size={17}
                          className="mt-0.5 shrink-0"
                          aria-hidden="true"
                        />
                        <span>{turn.error}</span>
                      </div>
                    )}

                    {/* Fallback when analysis completed without a verified brief */}
                    {!turn.pending && !turn.error && turn.analysis && !brief && (
                      <div
                        role="status"
                        className="flex items-start gap-3 rounded-2xl border border-amber-200/80 bg-amber-50/80 px-4 py-3.5 text-sm text-amber-900"
                      >
                        <AlertCircle
                          size={17}
                          className="mt-0.5 shrink-0 text-amber-700"
                          aria-hidden="true"
                        />
                        <span>
                          Aucune méthode statistique n&apos;a pu être vérifiée pour cette
                          formulation. Précisez une colonne ou demandez par exemple :
                          « Résume les performances par catégorie » ou « Analyse la
                          tendance dans le temps ».
                        </span>
                      </div>
                    )}

                    {/* Verified Assistant Answer */}
                    {turn.analysis && brief && (
                      <div className="space-y-4">
                        <article className="card p-5 sm:p-6">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
                              <ShieldCheck size={14} aria-hidden="true" />
                              <span>
                                Résultat vérifié · {brief.evidence_count} preuve(s)
                              </span>
                            </span>
                            <div className="no-print flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() =>
                                  handleCopySummary(turn.id, turn.analysis!)
                                }
                                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-slate-200/90 bg-white px-2.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
                              >
                                {copiedId === turn.id ? (
                                  <>
                                    <Check
                                      size={13}
                                      className="text-emerald-600"
                                      aria-hidden="true"
                                    />
                                    <span>Copié</span>
                                  </>
                                ) : (
                                  <>
                                    <Copy size={13} aria-hidden="true" />
                                    <span>Copier</span>
                                  </>
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => window.print()}
                                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-slate-200/90 bg-white px-2.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
                              >
                                <Printer size={13} aria-hidden="true" />
                                <span>PDF</span>
                              </button>
                            </div>
                          </div>

                          <h2 className="mt-3.5 text-lg font-bold tracking-tight text-slate-950">
                            {fr?.headline_fr || brief.headline}
                          </h2>
                          {fr?.summary_fr && (
                            <p className="mt-1.5 text-sm leading-relaxed text-slate-600">
                              {fr.summary_fr}
                            </p>
                          )}

                          <div className="mt-4 grid gap-4 md:grid-cols-2">
                            <div className="rounded-xl bg-slate-50/90 p-4">
                              <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                                Constats chiffrés
                              </h3>
                              <ul className="mt-2.5 space-y-2">
                                {(fr?.findings_fr || brief.findings).map((item) => (
                                  <li
                                    key={item}
                                    className="flex items-start gap-2 text-[13px] leading-relaxed text-slate-800"
                                  >
                                    <CheckCircle2
                                      size={14}
                                      className="mt-0.5 shrink-0 text-[#1D4ED8]"
                                      aria-hidden="true"
                                    />
                                    <span>{item}</span>
                                  </li>
                                ))}
                              </ul>
                            </div>

                            <div className="rounded-xl border border-blue-100/80 bg-blue-50/40 p-4">
                              <h3 className="text-[11px] font-bold uppercase tracking-wider text-[#1D4ED8]">
                                Pistes d&apos;action
                              </h3>
                              <ul className="mt-2.5 space-y-2">
                                {(fr?.actions_fr || [brief.next_action]).map(
                                  (act) => (
                                    <li
                                      key={act}
                                      className="text-[13px] font-medium leading-relaxed text-slate-800"
                                    >
                                      → {act}
                                    </li>
                                  )
                                )}
                              </ul>
                            </div>
                          </div>

                          {(fr?.caveats_fr?.length || 0) > 0 && (
                            <p className="mt-3.5 rounded-xl bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-900">
                              <strong className="font-semibold">
                                Précaution :{" "}
                              </strong>
                              {fr!.caveats_fr.join(" · ")}
                            </p>
                          )}
                        </article>

                        {turn.analysis.visualizations.length > 0 && (
                          <div
                            className={
                              turn.analysis.visualizations.length === 1
                                ? "grid grid-cols-1 gap-4"
                                : "grid gap-4 lg:grid-cols-2"
                            }
                          >
                            {turn.analysis.visualizations.map((spec) => (
                              <VerifiedChart
                                key={`${spec.evidence.call_id}-${spec.evidence.tool}`}
                                spec={spec}
                              />
                            ))}
                          </div>
                        )}

                        <details className="rounded-2xl border border-slate-200/80 bg-white px-4 py-3">
                          <summary className="flex min-h-[36px] cursor-pointer items-center gap-2 text-xs font-semibold text-slate-600 hover:text-slate-900">
                            <Fingerprint
                              size={15}
                              className="text-[#1D4ED8]"
                              aria-hidden="true"
                            />
                            <span>
                              Preuve & Détails statistiques (
                              {turn.analysis.steps.length} méthode(s))
                            </span>
                          </summary>
                          <div className="mt-3 space-y-2.5 border-t border-slate-100 pt-3">
                            {turn.analysis.steps.map((step) => (
                              <div
                                key={step.trace.call_id}
                                className="rounded-xl bg-slate-50 px-3.5 py-2.5 text-xs"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <code className="font-mono-code font-semibold text-slate-900">
                                    {step.trace.tool}
                                  </code>
                                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                                    {step.trace.verification_status}
                                  </span>
                                </div>
                                <p className="mt-1 text-slate-600">
                                  {step.trace.objective}
                                </p>
                                <p className="mt-1 font-mono-code text-[10px] text-slate-400">
                                  SHA-256 : {step.trace.trace_hash}
                                </p>
                              </div>
                            ))}
                          </div>
                        </details>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          <div ref={endRef} />
        </div>
      </div>

      {/* Composer: starts centered, moves smoothly & locks permanently at bottom */}
      <div
        className={`no-print shrink-0 px-4 transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] sm:px-6 lg:px-10 ${
          isDocked
            ? "border-t border-slate-200/70 bg-[#F9FAFB]/95 pb-5 pt-3 backdrop-blur-md"
            : "pb-[22vh] pt-1"
        }`}
      >
        <div className="mx-auto w-full max-w-[860px]">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!busy && question.trim()) onRun();
            }}
            className="composer-shell flex items-end gap-2 p-2 pl-4"
          >
            <label htmlFor="vera-chat-input" className="sr-only">
              Posez votre question sur vos données
            </label>
            <textarea
              ref={textareaRef}
              id="vera-chat-input"
              rows={1}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Posez une question sur vos données..."
              className="max-h-[160px] min-h-[44px] flex-1 resize-none border-0 bg-transparent py-2.5 text-sm leading-relaxed text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-0"
            />
            <button
              type="submit"
              disabled={busy || !question.trim()}
              aria-label="Lancer l'analyse"
              className="inline-flex h-11 shrink-0 items-center justify-center gap-1.5 rounded-2xl bg-[#1D4ED8] px-4 text-xs font-semibold text-white transition hover:bg-[#1E40AF] disabled:bg-slate-200 disabled:text-slate-400"
            >
              {busy ? (
                <Loader2 size={16} className="animate-spin" aria-hidden="true" />
              ) : (
                <>
                  <span className="hidden sm:inline">Analyser</span>
                  <ArrowUp size={16} aria-hidden="true" />
                </>
              )}
            </button>
          </form>

          {/* Clean suggestion chips shown only before first turn */}
          {turns.length === 0 && suggestedQuestions.length > 0 && (
            <div className="mt-3 flex flex-wrap justify-center gap-2">
              {suggestedQuestions.slice(0, 3).map((q) => (
                <button
                  key={q}
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setQuestion(q);
                    onRun(q);
                  }}
                  className="min-h-[38px] rounded-full border border-slate-200/90 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-600 shadow-2xs transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8]"
                >
                  {q.length > 64 ? `${q.slice(0, 64)}…` : q}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
