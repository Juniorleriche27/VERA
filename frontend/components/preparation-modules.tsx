"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  BookmarkCheck,
  Calculator,
  CheckCircle2,
  GitCompareArrows,
  History,
  Layers,
  Loader2,
  Play,
  Scale,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Upload,
} from "lucide-react";
import { readableError, veraApi } from "@/lib/vera-api";
import type {
  CoherenceCheckResponse,
  CoherenceRuleConfig,
  DatasetListItem,
  DatasetUploadResponse,
  GranularitySummaryResponse,
  ImputationBenchmarkResponse,
  PreprocessingPlanResponse,
  PreprocessingSimulationResponse,
  ReconciliationResponse,
  WorkspaceRuleItem,
} from "@/types/vera";

/* -------------------------------------------------------------------------- */
/* 1-3. VÉRIFIER MON CHIFFRE D'AFFAIRES (Granularité + Cohérence + Simulation) */
/* -------------------------------------------------------------------------- */

interface RevenueVerifierPanelProps {
  dataset: DatasetUploadResponse;
  plan: PreprocessingPlanResponse;
  approvedActions: { column: string | null; method: string }[];
  onApplyWithContext: (extras: {
    extraActions?: { column: string | null; method: string; rule?: Record<string, unknown> }[];
    granularity_config?: Record<string, unknown> | null;
    coherence_rule?: Record<string, unknown> | null;
    expected_preview_token?: string | null;
  }) => Promise<void>;
  onSaveRule?: (payload: {
    name: string;
    rule_type: "granularity" | "coherence";
    config: Record<string, unknown>;
  }) => Promise<void>;
}

export function RevenueVerifierPanel({
  dataset,
  plan,
  approvedActions,
  onApplyWithContext,
  onSaveRule,
}: RevenueVerifierPanelProps) {
  const allCols = dataset.profile.columns.map((c) => c.name);
  const measureCols = dataset.profile.columns
    .filter((c) => c.role === "measure")
    .map((c) => c.name);

  const gran = plan.granularity;
  const [granularity, setGranularity] = useState(
    gran?.proposed_granularity || "invoice_line"
  );
  const [docKey, setDocKey] = useState(gran?.primary_key || "");
  const defaultAmountCol =
    gran?.amount_analyses?.[0]?.column ||
    measureCols.find((c) => /montant|total|chiffre|amount|revenue|ttc|net|ca$/i.test(c)) ||
    measureCols[0] ||
    allCols[0] ||
    "";
  const [amountCol, setAmountCol] = useState(defaultAmountCol);
  const [amountScope, setAmountScope] = useState<"invoice_total" | "line_item">(
    gran?.amount_analyses?.[0]?.suggested_scope === "invoice_total"
      ? "invoice_total"
      : "line_item"
  );
  const [unit, setUnit] = useState(gran?.unit || "F CFA");
  const [granResult, setGranResult] = useState<GranularitySummaryResponse | null>(
    null
  );
  const [granLoading, setGranLoading] = useState(false);

  // Coherence rule state
  const sug = plan.coherence_suggestion;
  const [qtyCol, setQtyCol] = useState(sug?.qty_col || measureCols[0] || "");
  const [unitPriceCol, setUnitPriceCol] = useState(
    sug?.unit_price_col || measureCols[1] || ""
  );
  const [discountCol, setDiscountCol] = useState(sug?.discount_col || "");
  const [discountUnit, setDiscountUnit] = useState<"amount" | "percent" | "ratio">(
    sug?.discount_unit || "amount"
  );
  const [netCol, setNetCol] = useState(
    sug?.net_col || measureCols[measureCols.length - 1] || ""
  );
  const [tolerance, setTolerance] = useState(String(sug?.tolerance ?? 0.01));
  const [coherenceRes, setCoherenceRes] =
    useState<CoherenceCheckResponse | null>(null);
  const [coherenceLoading, setCoherenceLoading] = useState(false);
  const [includeFormulaReconstruction, setIncludeFormulaReconstruction] =
    useState(true);

  // Simulation state
  const [simResult, setSimResult] =
    useState<PreprocessingSimulationResponse | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  const currentGranConfig = amountCol
    ? {
        granularity,
        amount_column: amountCol,
        amount_scope: amountScope,
        document_key: docKey || null,
        unit,
      }
    : null;

  const currentCoherenceRule: CoherenceRuleConfig | null =
    qtyCol && unitPriceCol && netCol
      ? {
          rule_type: "line_net_amount",
          qty_col: qtyCol,
          unit_price_col: unitPriceCol,
          discount_col: discountCol || null,
          discount_unit: discountUnit,
          net_col: netCol,
          tolerance: Number(tolerance) || 0.01,
          unit,
        }
      : null;

  async function runGranularityCheck() {
    if (!amountCol) return;
    setGranLoading(true);
    setErr(null);
    try {
      const res = await veraApi.checkGranularity(dataset.dataset_id, {
        granularity,
        amount_column: amountCol,
        amount_scope: amountScope,
        document_key: docKey || null,
        unit,
      });
      setGranResult(res);
      setSimResult(null);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setGranLoading(false);
    }
  }

  async function runCoherenceCheck() {
    if (!currentCoherenceRule) return;
    setCoherenceLoading(true);
    setErr(null);
    try {
      const res = await veraApi.checkCoherence(
        dataset.dataset_id,
        currentCoherenceRule
      );
      setCoherenceRes(res);
      setSimResult(null);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setCoherenceLoading(false);
    }
  }

  async function runSimulation() {
    setSimLoading(true);
    setErr(null);
    try {
      const actions: {
        column: string | null;
        method: string;
        rule?: Record<string, unknown>;
      }[] = [...approvedActions];
      if (
        includeFormulaReconstruction &&
        currentCoherenceRule &&
        (coherenceRes?.reconstruction_count || 0) > 0
      ) {
        actions.push({
          column: currentCoherenceRule.net_col,
          method: "reconstruct_by_formula",
          rule: currentCoherenceRule as unknown as Record<string, unknown>,
        });
      }
      const res = await veraApi.simulatePreprocessingPlan(dataset.dataset_id, {
        actions,
        granularity_config: currentGranConfig,
        coherence_rule: currentCoherenceRule as unknown as Record<string, unknown>,
      });
      setSimResult(res);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setSimLoading(false);
    }
  }

  async function handleConfirmApply() {
    if (!simResult) return;
    setApplying(true);
    setErr(null);
    try {
      const extraActions =
        includeFormulaReconstruction &&
        currentCoherenceRule &&
        (coherenceRes?.reconstruction_count || 0) > 0
          ? [
              {
                column: currentCoherenceRule.net_col,
                method: "reconstruct_by_formula",
                rule: currentCoherenceRule as unknown as Record<string, unknown>,
              },
            ]
          : [];
      await onApplyWithContext({
        extraActions,
        granularity_config: currentGranConfig,
        coherence_rule: currentCoherenceRule as unknown as Record<string, unknown>,
        expected_preview_token: simResult.preview_token,
      });
      setSimResult(null);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setApplying(false);
    }
  }

  async function handleQuickSaveGranularityRule() {
    if (!onSaveRule || !currentGranConfig) return;
    await onSaveRule({
      name:
        amountScope === "invoice_total"
          ? `Total ${amountCol} par ${docKey || "document"}`
          : `Montant ligne par ligne (${amountCol})`,
      rule_type: "granularity",
      config: currentGranConfig,
    });
    setSavedNotice("Règle de granularité mémorisée pour cet espace.");
  }

  return (
    <div className="space-y-5">
      {err && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-900"
        >
          <AlertTriangle size={15} className="mt-0.5 shrink-0" />
          <span>{err}</span>
        </div>
      )}
      {savedNotice && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900">
          <CheckCircle2 size={14} />
          <span>{savedNotice}</span>
        </div>
      )}

      {/* ÉTAPE 1 : GRANULARITÉ D'UNE LIGNE */}
      <section className="card overflow-hidden">
        <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
          <div className="flex items-center gap-2">
            <Layers size={15} className="text-[#1D4ED8]" />
            <h2 className="text-sm font-bold text-slate-950">
              1. Comprendre ce que représente une ligne
            </h2>
          </div>
          {gran && (
            <span className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-[#1D4ED8]">
              Hypothèse : {gran.granularity_label_fr}
            </span>
          )}
        </div>
        <div className="space-y-4 p-5">
          {gran && gran.evidence_fr.length > 0 && (
            <ul className="space-y-1.5 rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-3 text-xs text-slate-700">
              {gran.evidence_fr.map((ev) => (
                <li key={ev} className="flex items-start gap-2">
                  <CheckCircle2
                    size={13}
                    className="mt-0.5 shrink-0 text-[#1D4ED8]"
                  />
                  <span>{ev}</span>
                </li>
              ))}
            </ul>
          )}

          {gran?.questions && gran.questions.length > 0 && (
            <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4">
              <p className="text-xs font-bold text-amber-950">
                Question ciblée pour éviter tout sur-comptage :
              </p>
              {gran.questions.map((q) => (
                <div key={q.id} className="mt-2 space-y-2">
                  <p className="text-xs text-amber-900">{q.question_fr}</p>
                  <div className="flex flex-wrap gap-2">
                    {q.options.map((opt) => (
                      <button
                        key={opt.key}
                        type="button"
                        onClick={() => {
                          setAmountCol(q.column);
                          setDocKey(q.document_key);
                          setAmountScope(opt.key);
                        }}
                        className={`min-h-[38px] rounded-lg border px-3 text-xs font-semibold transition motion-reduce:transition-none ${
                          amountCol === q.column && amountScope === opt.key
                            ? "border-[#1D4ED8] bg-[#2563EB] text-white"
                            : "border-amber-300 bg-white text-slate-800 hover:bg-amber-100/60"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <label className="text-xs font-semibold text-slate-700">
              Nature d&apos;une ligne
              <select
                value={granularity}
                onChange={(e) => setGranularity(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="invoice">Facture / document</option>
                <option value="invoice_line">Article de facture</option>
                <option value="payment">Paiement / règlement</option>
                <option value="entity_date_observation">
                  Observation entité × date
                </option>
                <option value="undetermined">Indéterminée</option>
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Identifiant document
              <select
                value={docKey}
                onChange={(e) => setDocKey(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="">Aucun</option>
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Colonne de montant
              <select
                value={amountCol}
                onChange={(e) => setAmountCol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Portée du montant
              <select
                value={amountScope}
                onChange={(e) =>
                  setAmountScope(
                    e.target.value as "invoice_total" | "line_item"
                  )
                }
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="line_item">Montant par article (ligne)</option>
                <option value="invoice_total">
                  Total de facture répété
                </option>
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Unité / devise
              <input
                type="text"
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
                placeholder="ex. F CFA, €"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3.5">
            {onSaveRule ? (
              <button
                type="button"
                onClick={() => void handleQuickSaveGranularityRule()}
                className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 text-xs font-semibold text-slate-800 transition hover:bg-slate-50 motion-reduce:transition-none"
              >
                <BookmarkCheck size={14} />
                <span>Mémoriser cette règle</span>
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              disabled={granLoading || !amountCol}
              onClick={() => void runGranularityCheck()}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-[#2563EB] px-4 text-xs font-semibold text-white transition hover:bg-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
            >
              {granLoading ? (
                <Loader2 size={14} className="animate-spin" />
              ) : (
                <ShieldCheck size={14} />
              )}
              <span>Confirmer la granularité et calculer le total</span>
            </button>
          </div>

          {granResult && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2.5">
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-lg border border-emerald-200 bg-white p-3">
                  <p className="text-[11px] font-bold uppercase text-slate-500">
                    Total vérifié
                  </p>
                  <p className="mt-1 text-lg font-extrabold text-emerald-700">
                    {granResult.validated_total.toLocaleString("fr-FR")}{" "}
                    {granResult.unit}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    {granResult.aggregation_level_fr}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <p className="text-[11px] font-bold uppercase text-slate-500">
                    Somme brute des lignes
                  </p>
                  <p className="mt-1 text-lg font-extrabold text-slate-900">
                    {granResult.raw_sum.toLocaleString("fr-FR")}{" "}
                    {granResult.unit}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    {granResult.row_count} ligne(s) conservée(s)
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <p className="text-[11px] font-bold uppercase text-slate-500">
                    Sur-comptage évité
                  </p>
                  <p className="mt-1 text-lg font-extrabold text-blue-700">
                    {granResult.overcount_delta.toLocaleString("fr-FR")}{" "}
                    {granResult.unit}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    {granResult.invoice_count} document(s) distinct(s)
                  </p>
                </div>
              </div>
              <p className="text-xs leading-relaxed text-slate-800">
                {granResult.explanation_fr}
              </p>
              {granResult.has_conflicts && (
                <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-900 space-y-1">
                  <p className="font-bold">
                    Conflits détectés ({granResult.conflicts.length}) :
                  </p>
                  {granResult.conflicts.slice(0, 5).map((c) => (
                    <p key={c.document_id}>• {c.detail_fr}</p>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      {/* ÉTAPE 2 : COHÉRENCE ENTRE COLONNES */}
      <section className="card overflow-hidden">
        <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
          <div className="flex items-center gap-2">
            <Calculator size={15} className="text-[#1D4ED8]" />
            <h2 className="text-sm font-bold text-slate-950">
              2. Vérifier la cohérence entre colonnes
            </h2>
          </div>
          <span className="text-xs text-slate-500">
            Quantité × Prix unitaire − Remise = Montant net
          </span>
        </div>
        <div className="space-y-4 p-5">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
            <label className="text-xs font-semibold text-slate-700">
              Quantité
              <select
                value={qtyCol}
                onChange={(e) => setQtyCol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="">Sélectionner...</option>
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Prix unitaire
              <select
                value={unitPriceCol}
                onChange={(e) => setUnitPriceCol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="">Sélectionner...</option>
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Remise (optionnel)
              <select
                value={discountCol}
                onChange={(e) => setDiscountCol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="">Aucune remise</option>
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Type de remise
              <select
                value={discountUnit}
                onChange={(e) =>
                  setDiscountUnit(
                    e.target.value as "amount" | "percent" | "ratio"
                  )
                }
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="amount">Montant fixe</option>
                <option value="percent">Pourcentage (% · 0 à 100)</option>
                <option value="ratio">Taux Excel (0 à 1 · ex. 0,10)</option>
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Montant net
              <select
                value={netCol}
                onChange={(e) => setNetCol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="">Sélectionner...</option>
                {allCols.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Tolérance arrondi
              <input
                type="number"
                step="0.01"
                min="0"
                value={tolerance}
                onChange={(e) => setTolerance(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3.5">
            {coherenceRes && coherenceRes.reconstruction_count > 0 ? (
              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={includeFormulaReconstruction}
                  onChange={(e) =>
                    setIncludeFormulaReconstruction(e.target.checked)
                  }
                />
                <span>
                  Inclure la reconstruction par formule (
                  {coherenceRes.reconstruction_count} cellule(s)) dans la
                  simulation
                </span>
              </label>
            ) : (
              <p className="text-xs text-slate-500">
                Signale chaque écart dans l&apos;unité du fichier et propose une reconstruction si une seule composante manque.
              </p>
            )}
            <button
              type="button"
              disabled={coherenceLoading || !currentCoherenceRule}
              onClick={() => void runCoherenceCheck()}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-[#2563EB] px-4 text-xs font-semibold text-white transition hover:bg-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
            >
              {coherenceLoading ? (
                <Loader2 size={14} className="animate-spin" />
              ) : (
                <Calculator size={14} />
              )}
              <span>Vérifier la cohérence</span>
            </button>
          </div>

          {coherenceRes && (
            <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
              <p className="text-xs font-semibold text-slate-800">
                {coherenceRes.summary_fr}
              </p>
              {coherenceRes.inconsistencies.length > 0 && (
                <div className="rounded-lg border border-red-200 bg-white p-3">
                  <p className="text-xs font-bold text-red-800">
                    Incohérences détectées ({coherenceRes.inconsistency_count})
                  </p>
                  <ul className="mt-1.5 space-y-1 text-xs text-slate-700">
                    {coherenceRes.inconsistencies.slice(0, 8).map((inc) => (
                      <li key={inc.row_index}>• {inc.detail_fr}</li>
                    ))}
                  </ul>
                </div>
              )}
              {coherenceRes.reconstructions.length > 0 && (
                <div className="rounded-lg border border-emerald-200 bg-white p-3">
                  <p className="text-xs font-bold text-emerald-800">
                    Valeurs reconstructibles par formule (
                    {coherenceRes.reconstruction_count})
                  </p>
                  <ul className="mt-1.5 space-y-1 text-xs text-slate-700">
                    {coherenceRes.reconstructions.slice(0, 8).map((rec) => (
                      <li key={`${rec.row_index}-${rec.target_column}`}>
                        • {rec.detail_fr}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {coherenceRes.undetermined_rows.length > 0 && (
                <div className="rounded-lg border border-amber-200 bg-white p-3">
                  <p className="text-xs font-bold text-amber-900">
                    Lignes indéterminées ({coherenceRes.undetermined_count})
                  </p>
                  <ul className="mt-1.5 space-y-1 text-xs text-slate-700">
                    {coherenceRes.undetermined_rows.slice(0, 5).map((u) => (
                      <li key={u.row_index}>• {u.reason_fr}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      {/* ÉTAPE 3 : SIMULATION D'IMPACT MÉTIER AVANT VALIDATION */}
      <section className="card overflow-hidden">
        <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
          <div className="flex items-center gap-2">
            <SlidersHorizontal size={15} className="text-[#1D4ED8]" />
            <h2 className="text-sm font-bold text-slate-950">
              3. Simuler l&apos;impact métier avant validation
            </h2>
          </div>
          <span className="text-xs text-slate-500">
            Même moteur que l&apos;application réelle · Fichier source intact
          </span>
        </div>
        <div className="space-y-4 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3.5">
            <p className="text-xs text-slate-600">
              {approvedActions.length > 0
                ? `${approvedActions.length} action(s) approuvée(s) dans Nettoyage & Qualité prête(s) à être simulée(s).`
                : "Simule l'évolution des indicateurs métier (CA, lignes, documents, clients) avant toute modification."}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={simLoading}
                onClick={() => void runSimulation()}
                className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-slate-900 px-4 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50 motion-reduce:transition-none"
              >
                {simLoading ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <Play size={14} />
                )}
                <span>Simuler le plan complet</span>
              </button>
              {simResult && (
                <button
                  type="button"
                  disabled={applying}
                  onClick={() => void handleConfirmApply()}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-emerald-600 px-4 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-50 motion-reduce:transition-none"
                >
                  {applying ? (
                    <Loader2 size={14} className="animate-spin" />
                  ) : (
                    <ShieldCheck size={14} />
                  )}
                  <span>Valider et appliquer exactement cet aperçu</span>
                </button>
              )}
            </div>
          </div>

          {simResult && (
            <div className="space-y-4 rounded-xl border border-blue-200 bg-blue-50/40 p-4">
              <p className="text-xs font-semibold text-slate-900">
                {simResult.summary_fr}
              </p>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {simResult.kpi_deltas.map((k) => (
                  <div
                    key={k.key}
                    className="rounded-lg border border-slate-200 bg-white p-3"
                  >
                    <p className="text-[11px] font-bold uppercase text-slate-500">
                      {k.label}
                    </p>
                    <p className="mt-1 text-sm font-extrabold text-slate-950">
                      {k.before_formatted} → {k.after_formatted}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-600">
                      {k.aggregation_level_fr}
                    </p>
                    <p className="mt-0.5 text-[10px] text-slate-500">
                      {k.formula_fr}
                    </p>
                  </div>
                ))}
              </div>
              {simResult.steps.length > 0 && (
                <ul className="space-y-1 text-xs text-slate-700">
                  {simResult.steps.map((st, idx) => (
                    <li key={`${st.method}-${idx}`}>
                      •{" "}
                      <span className="rounded bg-slate-200 px-1.5 py-0.5 font-mono text-[10px] uppercase">
                        {st.provenance === "formula"
                          ? "formule"
                          : st.provenance === "statistical"
                          ? "statistique"
                          : "structure"}
                      </span>{" "}
                      {st.summary_fr}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* 4. COMPARER LES MÉTHODES D'IMPUTATION                                      */
/* -------------------------------------------------------------------------- */

export function ImputationBenchmarkPanel({
  dataset,
}: {
  dataset: DatasetUploadResponse;
}) {
  const measureCols = dataset.profile.columns
    .filter((c) => c.role === "measure")
    .map((c) => c.name);
  const dimCols = dataset.profile.columns
    .filter((c) => c.role !== "measure" && c.role !== "time")
    .map((c) => c.name);

  const [targetCol, setTargetCol] = useState(measureCols[0] || "");
  const [groupCol, setGroupCol] = useState("");
  const [forecastMode, setForecastMode] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ImputationBenchmarkResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function runBenchmark() {
    if (!targetCol) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await veraApi.benchmarkImputation(dataset.dataset_id, {
        target_col: targetCol,
        group_col: groupCol || null,
        seed: 42,
        forecast_mode: forecastMode,
      });
      setResult(res);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="card overflow-hidden">
      <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
        <div className="flex items-center gap-2">
          <Scale size={15} className="text-[#1D4ED8]" />
          <h2 className="text-sm font-bold text-slate-950">
            Comparer les méthodes d&apos;imputation sur vos données
          </h2>
        </div>
        <span className="text-xs text-slate-500">
          Masquage reproductible (graine 42) · Données intactes
        </span>
      </div>
      <div className="space-y-4 p-5">
        {err && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900">
            {err}
          </div>
        )}
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="text-xs font-semibold text-slate-700">
            Colonne numérique à évaluer
            <select
              value={targetCol}
              onChange={(e) => setTargetCol(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
            >
              {measureCols.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs font-semibold text-slate-700">
            Colonne de regroupement (optionnel)
            <select
              value={groupCol}
              onChange={(e) => setGroupCol(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900"
            >
              <option value="">Sélection automatique</option>
              {dimCols.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-end">
            <label className="inline-flex min-h-[38px] items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={forecastMode}
                onChange={(e) => setForecastMode(e.target.checked)}
              />
              <span>Mode prévision (passé uniquement)</span>
            </label>
          </div>
        </div>

        <button
          type="button"
          disabled={loading || !targetCol}
          onClick={() => void runBenchmark()}
          className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-[#2563EB] px-4 text-xs font-semibold text-white transition hover:bg-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
        >
          {loading ? (
            <Loader2 size={14} className="animate-spin" />
          ) : (
            <Scale size={14} />
          )}
          <span>Lancer le benchmark empirique</span>
        </button>

        {result && (
          <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
            <p className="text-xs font-semibold text-slate-900">
              {result.summary_fr}
            </p>
            <p className="text-[11px] text-slate-600">{result.disclaimer_fr}</p>
            {result.methods.length > 0 && (
              <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500">
                    <tr>
                      <th className="px-3 py-2">Méthode</th>
                      <th className="px-3 py-2">Erreur absolue moyenne (MAE)</th>
                      <th className="px-3 py-2">MAE observations communes</th>
                      <th className="px-3 py-2">Couverture</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {result.methods.map((m) => (
                      <tr
                        key={m.method}
                        className={
                          m.method === result.recommended_method
                            ? "bg-emerald-50/50 font-semibold"
                            : ""
                        }
                      >
                        <td className="px-3 py-2 text-slate-900">
                          {m.label_fr}
                        </td>
                        <td className="px-3 py-2 text-slate-800">
                          {m.mae_formatted}
                        </td>
                        <td className="px-3 py-2 text-slate-800">
                          {m.common_mae_formatted} ({m.common_tested_count})
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {m.coverage_percent} % ({m.estimated_count}/
                          {m.tested_count})
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* 5. RAPPROCHER DEUX SOURCES DE DONNÉES                                      */
/* -------------------------------------------------------------------------- */

function pickSmartCol(cols: string[], pattern: RegExp, fallback = ""): string {
  return cols.find((c) => pattern.test(c)) || fallback;
}

export function ReconcileSourcesPanel({
  dataset,
}: {
  dataset: DatasetUploadResponse;
}) {
  const [datasets, setDatasets] = useState<DatasetListItem[]>([]);
  const [rightDatasetId, setRightDatasetId] = useState("");
  const [rightCols, setRightCols] = useState<string[]>([]);
  const [uploadingRight, setUploadingRight] = useState(false);

  const leftCols = dataset.profile.columns.map((c) => c.name);
  const leftMeasures = dataset.profile.columns
    .filter((c) => c.role === "measure")
    .map((c) => c.name);

  const [lRef, setLRef] = useState(
    pickSmartCol(leftCols, /ref|facture|commande|invoice|order|id/i, leftCols[0] || "")
  );
  const [lAmt, setLAmt] = useState(
    pickSmartCol(
      leftMeasures,
      /montant|total|chiffre|amount|revenue|ttc|net|paye|payé|ca$/i,
      leftMeasures[0] || leftCols[0] || ""
    )
  );
  const [lDate, setLDate] = useState(
    dataset.profile.columns.find((c) => c.role === "time")?.name || ""
  );
  const [lCur, setLCur] = useState(
    pickSmartCol(leftCols, /devise|currency|monnaie/i, "")
  );

  const [rRef, setRRef] = useState("");
  const [rAmt, setRAmt] = useState("");
  const [rDate, setRDate] = useState("");
  const [rCur, setRCur] = useState("");
  const [dateTol, setDateTol] = useState("3");
  const [amtTol, setAmtTol] = useState("0");
  const [unit, setUnit] = useState("F CFA");

  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ReconciliationResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    void veraApi.listDatasets().then((res) => {
      if (!active) return;
      setDatasets(res.datasets);
      const other = res.datasets.find((d) => d.dataset_id !== dataset.dataset_id);
      if (other) setRightDatasetId(other.dataset_id);
    });
    return () => {
      active = false;
    };
  }, [dataset.dataset_id]);

  useEffect(() => {
    if (!rightDatasetId) return;
    let active = true;
    void veraApi.getDataset(rightDatasetId).then((res) => {
      if (!active) return;
      const cols = res.profile.columns.map((c) => c.name);
      const measures = res.profile.columns
        .filter((c) => c.role === "measure")
        .map((c) => c.name);
      setRightCols(cols);
      setRRef(pickSmartCol(cols, /ref|facture|commande|invoice|order|id/i, cols[0] || ""));
      setRAmt(
        pickSmartCol(
          measures,
          /montant|total|amount|paye|payé|reglement|règlement|ttc|net/i,
          measures[0] || cols[0] || ""
        )
      );
      setRDate(res.profile.columns.find((c) => c.role === "time")?.name || "");
      setRCur(pickSmartCol(cols, /devise|currency|monnaie/i, ""));
    });
    return () => {
      active = false;
    };
  }, [rightDatasetId]);

  async function handleUploadSecondSource(file: File | null) {
    if (!file || uploadingRight) return;
    setUploadingRight(true);
    setErr(null);
    try {
      const uploaded = await veraApi.uploadDataset(file);
      const list = await veraApi.listDatasets();
      setDatasets(list.datasets);
      setRightDatasetId(uploaded.dataset_id);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setUploadingRight(false);
    }
  }

  async function runReconciliation() {
    if (!rightDatasetId || !lAmt || !rAmt) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await veraApi.reconcileSources({
        left_dataset_id: dataset.dataset_id,
        right_dataset_id: rightDatasetId,
        left_mapping: {
          reference: lRef || null,
          amount: lAmt,
          date: lDate || null,
          currency: lCur || null,
        },
        right_mapping: {
          reference: rRef || null,
          amount: rAmt,
          date: rDate || null,
          currency: rCur || null,
        },
        date_tolerance_days: Number(dateTol) || 0,
        amount_tolerance: Number(amtTol) || 0,
        unit,
      });
      setResult(res);
    } catch (e) {
      setErr(readableError(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="card overflow-hidden">
      <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
        <div className="flex items-center gap-2">
          <GitCompareArrows size={15} className="text-[#1D4ED8]" />
          <h2 className="text-sm font-bold text-slate-950">
            Rapprocher deux sources (ex. Ventes ↔ Mobile Money)
          </h2>
        </div>
        <span className="text-xs text-slate-500">
          Anti double-comptage strict · Multi-paiements &amp; cas ambigus
        </span>
      </div>
      <div className="space-y-4 p-5">
        {err && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900">
            {err}
          </div>
        )}
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
            <p className="text-xs font-bold text-slate-900">
              Source A : {dataset.filename}
            </p>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="text-xs text-slate-700">
                Référence
                <select
                  value={lRef}
                  onChange={(e) => setLRef(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {leftCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Montant
                <select
                  value={lAmt}
                  onChange={(e) => setLAmt(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  {leftCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Date
                <select
                  value={lDate}
                  onChange={(e) => setLDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {leftCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Devise
                <select
                  value={lCur}
                  onChange={(e) => setLCur(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {leftCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-bold text-slate-900">
                Source B (fichier de règlements)
              </span>
              <label className="inline-flex min-h-[32px] cursor-pointer items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 px-2.5 text-[11px] font-semibold text-[#1D4ED8] transition hover:bg-blue-100 motion-reduce:transition-none">
                {uploadingRight ? (
                  <Loader2 size={12} className="animate-spin" />
                ) : (
                  <Upload size={12} />
                )}
                <span>
                  {uploadingRight ? "Import..." : "+ Importer un 2e fichier"}
                </span>
                <input
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  className="hidden"
                  disabled={uploadingRight}
                  onChange={(e) => {
                    const f = e.target.files?.[0] || null;
                    e.currentTarget.value = "";
                    void handleUploadSecondSource(f);
                  }}
                />
              </label>
            </div>
            <select
              aria-label="Choisir la Source B"
              value={rightDatasetId}
              onChange={(e) => setRightDatasetId(e.target.value)}
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs font-normal text-slate-900"
            >
              <option value="">Choisir un deuxième fichier...</option>
              {datasets.map((d) => (
                <option key={d.dataset_id} value={d.dataset_id}>
                  {d.filename} ({d.row_count} lignes)
                </option>
              ))}
            </select>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="text-xs text-slate-700">
                Référence
                <select
                  value={rRef}
                  onChange={(e) => setRRef(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {rightCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Montant
                <select
                  value={rAmt}
                  onChange={(e) => setRAmt(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  {rightCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Date
                <select
                  value={rDate}
                  onChange={(e) => setRDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {rightCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-700">
                Devise
                <select
                  value={rCur}
                  onChange={(e) => setRCur(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  <option value="">Aucune</option>
                  {rightCols.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-end justify-between gap-3 border-t border-slate-100 pt-3.5">
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs font-semibold text-slate-700">
              Tolérance date (jours)
              <input
                type="number"
                min="0"
                value={dateTol}
                onChange={(e) => setDateTol(e.target.value)}
                className="mt-1 block w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Tolérance montant
              <input
                type="number"
                min="0"
                step="0.01"
                value={amtTol}
                onChange={(e) => setAmtTol(e.target.value)}
                className="mt-1 block w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Unité
              <input
                type="text"
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
                className="mt-1 block w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
              />
            </label>
          </div>
          <button
            type="button"
            disabled={loading || !rightDatasetId}
            onClick={() => void runReconciliation()}
            className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-[#2563EB] px-4 text-xs font-semibold text-white transition hover:bg-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
          >
            {loading ? (
              <Loader2 size={14} className="animate-spin" />
            ) : (
              <GitCompareArrows size={14} />
            )}
            <span>Lancer le rapprochement</span>
          </button>
        </div>

        {result && (
          <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
            <p className="text-xs font-semibold text-slate-900">
              {result.summary_fr}
            </p>
            <div className="grid gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
              <div className="rounded-lg border border-emerald-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-emerald-700">
                  Confirmés
                </p>
                <p className="text-lg font-extrabold text-emerald-800">
                  {result.counts.confirmed}
                </p>
              </div>
              <div className="rounded-lg border border-blue-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-blue-700">
                  Partiels
                </p>
                <p className="text-lg font-extrabold text-blue-800">
                  {result.counts.partial_payments}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-slate-600">
                  Candidats
                </p>
                <p className="text-lg font-extrabold text-slate-900">
                  {result.counts.suggested_candidates}
                </p>
              </div>
              <div className="rounded-lg border border-amber-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-amber-700">
                  Ambigus
                </p>
                <p className="text-lg font-extrabold text-amber-800">
                  {result.counts.ambiguous}
                </p>
              </div>
              <div className="rounded-lg border border-red-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-red-700">
                  Non rappr. A
                </p>
                <p className="text-lg font-extrabold text-red-800">
                  {result.counts.unmatched_left}
                </p>
              </div>
              <div className="rounded-lg border border-red-200 bg-white p-2.5 text-center">
                <p className="text-[10px] font-bold uppercase text-red-700">
                  Non rappr. B
                </p>
                <p className="text-lg font-extrabold text-red-800">
                  {result.counts.unmatched_right}
                </p>
              </div>
            </div>
            {result.ambiguous.length > 0 && (
              <div className="rounded-lg border border-amber-200 bg-white p-3 text-xs text-amber-950 space-y-1">
                <p className="font-bold">Cas ambigus (validation manuelle requise) :</p>
                {result.ambiguous.slice(0, 5).map((a, i) => (
                  <p key={i}>• {a.reason_fr}</p>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* 6. RÈGLES MÉMORISÉES PAR ENTREPRISE                                        */
/* -------------------------------------------------------------------------- */

export function WorkspaceRulesPanel({
  workspaceId,
  plan,
  onWorkspaceChange,
}: {
  workspaceId: string;
  plan: PreprocessingPlanResponse | null;
  onWorkspaceChange: (ws: string) => void;
}) {
  const [rules, setRules] = useState<WorkspaceRuleItem[]>([]);
  const [historyRuleId, setHistoryRuleId] = useState<string | null>(null);
  const [historyItems, setHistoryItems] = useState<
    { version: number; change_note: string; created_at: string }[]
  >([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let active = true;
    void veraApi.listWorkspaceRules(workspaceId).then((res) => {
      if (active) setRules(res.rules);
    });
    return () => {
      active = false;
    };
  }, [workspaceId]);

  async function toggleRule(rule: WorkspaceRuleItem) {
    setLoading(true);
    try {
      await veraApi.setWorkspaceRuleActive(workspaceId, rule.rule_id, !rule.active);
      const res = await veraApi.listWorkspaceRules(workspaceId);
      setRules(res.rules);
    } finally {
      setLoading(false);
    }
  }

  async function showHistory(ruleId: string) {
    setHistoryRuleId(ruleId);
    const res = await veraApi.getWorkspaceRuleHistory(workspaceId, ruleId);
    setHistoryItems(res.versions);
  }

  const evalRules = plan?.workspace_rules;

  return (
    <section className="card overflow-hidden">
      <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
        <div className="flex items-center gap-2">
          <BookmarkCheck size={15} className="text-[#1D4ED8]" />
          <h2 className="text-sm font-bold text-slate-950">
            Règles mémorisées par entreprise / espace
          </h2>
        </div>
        <label className="flex items-center gap-2 text-xs font-semibold text-slate-700">
          <span>Entreprise :</span>
          <input
            type="text"
            value={workspaceId}
            onChange={(e) => onWorkspaceChange(e.target.value)}
            className="w-40 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
          />
        </label>
      </div>
      <div className="space-y-4 p-5">
        {evalRules && evalRules.suspended_count > 0 && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950 space-y-1">
            <p className="flex items-center gap-1.5 font-bold">
              <ShieldAlert size={14} />
              <span>
                {evalRules.suspended_count} règle(s) suspendue(s) sur ce fichier
              </span>
            </p>
            {evalRules.suspended.map((s) => (
              <p key={s.rule_id}>• {s.message_fr}</p>
            ))}
          </div>
        )}

        {evalRules && evalRules.recognized_count > 0 && (
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 text-xs text-emerald-950 space-y-1">
            <p className="font-bold">
              {evalRules.recognized_count} règle(s) reconnue(s) automatiquement
            </p>
            {evalRules.recognized.map((r) => (
              <p key={r.rule_id}>• {r.message_fr}</p>
            ))}
          </div>
        )}

        {rules.length === 0 ? (
          <p className="text-xs text-slate-600">
            Aucune règle enregistrée pour « {workspaceId} ». Enregistrez une règle
            depuis l&apos;onglet « Vérifier mon chiffre d&apos;affaires ».
          </p>
        ) : (
          <div className="space-y-2">
            {rules.map((r) => (
              <div
                key={r.rule_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3"
              >
                <div>
                  <p className="text-xs font-bold text-slate-900">
                    {r.name}{" "}
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                      v{r.current_version}
                    </span>
                  </p>
                  <p className="text-[11px] text-slate-500">
                    Type : {r.rule_type} · Fichier : {r.file_type} · Statut :{" "}
                    {r.active ? "Active" : "Désactivée"}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void showHistory(r.rule_id)}
                    className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <History size={12} />
                    <span>Historique</span>
                  </button>
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() => void toggleRule(r)}
                    className="min-h-[34px] rounded-lg border border-slate-300 bg-white px-2.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    {r.active ? "Désactiver" : "Réactiver"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {historyRuleId && historyItems.length > 0 && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
            <p className="font-bold text-slate-900">
              Historique des versions ({historyRuleId})
            </p>
            <ul className="mt-1.5 space-y-1 text-slate-700">
              {historyItems.map((h) => (
                <li key={h.version}>
                  • v{h.version} — {h.change_note} ({h.created_at.slice(0, 19)})
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
