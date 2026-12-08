"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCheck,
  CheckCircle2,
  Code2,
  Download,
  Fingerprint,
  Info,
  Loader2,
  Play,
  RotateCcw,
  ShieldCheck,
  Undo2,
  Wand2,
  XCircle,
} from "lucide-react";
import {
  ImputationBenchmarkPanel,
  ReconcileSourcesPanel,
  RevenueVerifierPanel,
  WorkspaceRulesPanel,
} from "@/components/preparation-modules";
import { triggerFileDownload } from "@/lib/notebook-export";
import { readableError, veraApi } from "@/lib/vera-api";
import type {
  DatasetUploadResponse,
  PreprocessingApplyResponse,
  PreprocessingPlanResponse,
  PreprocessingProposal,
} from "@/types/vera";

interface PreparationTabProps {
  dataset: DatasetUploadResponse;
  onDatasetUpdated?: (updated: DatasetUploadResponse) => Promise<void> | void;
  onGoToOverview?: () => void;
  onSendPlanToNotebook?: (code: string) => void;
}

type DecisionState = "pending" | "approved" | "rejected";

function buildPythonForApprovedPlan(
  proposals: PreprocessingProposal[],
  decisions: Record<string, DecisionState>,
  selectedMethods: Record<string, string>
): string {
  const approved = proposals.filter((p) => decisions[p.id] === "approved");
  const lines: string[] = [
    `# Plan de pré-traitement approuvé — généré par SANA (VERA)`,
    `# (${approved.length} action(s) approuvée(s) sur ${proposals.length} proposition(s))`,
    `df_prep = df.copy()`,
    ``,
  ];

  for (const p of approved) {
    const method = selectedMethods[p.id] || p.recommended_method;
    const col = p.column;
    lines.push(`# [${p.id}] ${p.title} -> ${method}`);
    if (method === "drop_exact_duplicates") {
      lines.push(`df_prep = df_prep.drop_duplicates(keep="first")`);
    } else if (method === "deduplicate_key_keep_first" && col) {
      lines.push(`df_prep = df_prep.drop_duplicates(subset=[${JSON.stringify(col)}], keep="first")`);
    } else if (method === "deduplicate_key_keep_last" && col) {
      lines.push(`df_prep = df_prep.drop_duplicates(subset=[${JSON.stringify(col)}], keep="last")`);
    } else if (method === "flag_duplicate_key" && col) {
      lines.push(`df_prep[${JSON.stringify(`${col}_doublon`)}] = df_prep.duplicated(subset=[${JSON.stringify(col)}], keep=False)`);
    } else if (method === "impute_median" && col) {
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].fillna(df_prep[${JSON.stringify(col)}].median())`);
    } else if (method === "impute_mean" && col) {
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].fillna(df_prep[${JSON.stringify(col)}].mean())`);
    } else if (method === "linear_interpolation" && col) {
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].interpolate(method="linear").bfill().ffill()`);
    } else if (method === "knn_imputation" && col) {
      lines.push(`from sklearn.impute import KNNImputer`);
      lines.push(`_num_cols = df_prep.select_dtypes(include="number").columns.tolist()`);
      lines.push(`_imp = KNNImputer(n_neighbors=5)`);
      lines.push(`_imputed = pd.DataFrame(_imp.fit_transform(df_prep[_num_cols]), columns=_num_cols, index=df_prep.index)`);
      lines.push(`df_prep[${JSON.stringify(col)}] = _imputed[${JSON.stringify(col)}]`);
    } else if (method === "fill_unknown" && col) {
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].fillna("Non renseigné")`);
    } else if (method === "impute_mode" && col) {
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].fillna(df_prep[${JSON.stringify(col)}].mode().iloc[0])`);
    } else if (method === "drop_rows" && col) {
      lines.push(`df_prep = df_prep.dropna(subset=[${JSON.stringify(col)}])`);
    } else if (method === "flag_outliers" && col) {
      const low = p.stats.lower_fence ?? 0;
      const high = p.stats.upper_fence ?? 0;
      lines.push(`df_prep[${JSON.stringify(`${col}_outlier`)}] = (df_prep[${JSON.stringify(col)}] < ${low}) | (df_prep[${JSON.stringify(col)}] > ${high})`);
    } else if (method === "winsorize_iqr" && col) {
      const low = p.stats.lower_fence ?? 0;
      const high = p.stats.upper_fence ?? 0;
      lines.push(`df_prep[${JSON.stringify(col)}] = df_prep[${JSON.stringify(col)}].clip(lower=${low}, upper=${high})`);
    } else if (method === "drop_outliers" && col) {
      const low = p.stats.lower_fence ?? 0;
      const high = p.stats.upper_fence ?? 0;
      lines.push(`df_prep = df_prep[(df_prep[${JSON.stringify(col)}] >= ${low}) & (df_prep[${JSON.stringify(col)}] <= ${high})]`);
    } else if (method === "flag_zero_values" && col) {
      lines.push(`df_prep[${JSON.stringify(`${col}_est_zero`)}] = df_prep[${JSON.stringify(col)}] == 0`);
    } else if (method === "replace_zero_with_median" && col) {
      lines.push(`_med_pos = df_prep.loc[df_prep[${JSON.stringify(col)}] > 0, ${JSON.stringify(col)}].median()`);
      lines.push(`df_prep.loc[df_prep[${JSON.stringify(col)}] == 0, ${JSON.stringify(col)}] = _med_pos`);
    } else if (method === "drop_zero_rows" && col) {
      lines.push(`df_prep = df_prep[df_prep[${JSON.stringify(col)}] != 0]`);
    }
    lines.push(``);
  }

  lines.push(`print(f"Avant : {len(df):,} lignes -> Après plan approuvé : {len(df_prep):,} lignes")`);
  lines.push(`print("Valeurs manquantes restantes :", int(df_prep.isna().sum().sum()))`);
  lines.push(`df_prep.head(8)`);
  return lines.join("\n");
}

export function PreparationTab({
  dataset,
  onDatasetUpdated,
  onGoToOverview,
  onSendPlanToNotebook,
}: PreparationTabProps) {
  const [plan, setPlan] = useState<PreprocessingPlanResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [applying, setApplying] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [decisions, setDecisions] = useState<Record<string, DecisionState>>({});
  const [selectedMethods, setSelectedMethods] = useState<Record<string, string>>(
    {}
  );
  const [applyReport, setApplyReport] = useState<
    PreprocessingApplyResponse["report"] | null
  >(null);
  const [subView, setSubView] = useState<
    "revenue" | "cleaning" | "benchmark" | "reconcile" | "rules"
  >("revenue");
  const [workspaceId, setWorkspaceId] = useState("entreprise-defaut");

  const fetchPlan = useCallback(async () => {
    setLoading(true);
    try {
      const res = await veraApi.getPreprocessingPlan(dataset.dataset_id, {
        workspace_id: workspaceId,
      });
      setPlan(res);
      setError(null);
      const initMethods: Record<string, string> = {};
      const initDecisions: Record<string, DecisionState> = {};
      for (const p of res.proposals) {
        initMethods[p.id] = p.recommended_method;
        initDecisions[p.id] = "pending";
      }
      setSelectedMethods(initMethods);
      setDecisions(initDecisions);
    } catch (err: unknown) {
      setError(readableError(err));
    } finally {
      setLoading(false);
    }
  }, [dataset.dataset_id, workspaceId]);

  useEffect(() => {
    let active = true;
    void veraApi
      .getPreprocessingPlan(dataset.dataset_id, { workspace_id: workspaceId })
      .then((res) => {
        if (!active) return;
        setPlan(res);
        setError(null);
        const initMethods: Record<string, string> = {};
        const initDecisions: Record<string, DecisionState> = {};
        for (const p of res.proposals) {
          initMethods[p.id] = p.recommended_method;
          initDecisions[p.id] = "pending";
        }
        setSelectedMethods(initMethods);
        setDecisions(initDecisions);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(readableError(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [dataset.dataset_id, dataset.sheet_name, workspaceId]);

  const approvedActionsList = useMemo(
    () =>
      (plan?.proposals || [])
        .filter((p) => decisions[p.id] === "approved")
        .map((p) => ({
          column: p.column,
          method: selectedMethods[p.id] || p.recommended_method,
        })),
    [plan, decisions, selectedMethods]
  );

  async function handleApplyWithContext(extras: {
    extraActions?: { column: string | null; method: string; rule?: Record<string, unknown> }[];
    granularity_config?: Record<string, unknown> | null;
    coherence_rule?: Record<string, unknown> | null;
    expected_preview_token?: string | null;
  }) {
    if (!plan || applying) return;
    const actions = [...approvedActionsList, ...(extras.extraActions || [])];
    if (actions.length === 0) return;
    setApplying(true);
    setError(null);
    try {
      const ruleVersionsUsed = (plan.workspace_rules?.recognized || []).map(
        (r) => ({ rule_id: r.rule_id, name: r.name, version: r.version })
      );
      const res = await veraApi.applyPreprocessingPlan(
        dataset.dataset_id,
        actions,
        {
          granularity_config: extras.granularity_config,
          coherence_rule: extras.coherence_rule,
          expected_preview_token: extras.expected_preview_token,
          rule_versions_used: ruleVersionsUsed,
        }
      );
      setApplyReport(res.report);
      await onDatasetUpdated?.(res.dataset);
      await fetchPlan();
    } catch (err: unknown) {
      setError(readableError(err));
    } finally {
      setApplying(false);
    }
  }

  async function handleApplyApprovedPlan() {
    if (!plan || applying) return;
    const actions = plan.proposals
      .filter((p) => decisions[p.id] === "approved")
      .map((p) => ({
        column: p.column,
        method: selectedMethods[p.id] || p.recommended_method,
      }));
    if (actions.length === 0) return;

    setApplying(true);
    setError(null);
    try {
      const res = await veraApi.applyPreprocessingPlan(dataset.dataset_id, actions);
      setApplyReport(res.report);
      await onDatasetUpdated?.(res.dataset);
      await fetchPlan();
    } catch (err: unknown) {
      setError(readableError(err));
    } finally {
      setApplying(false);
    }
  }

  async function handleRestoreRaw() {
    if (restoring) return;
    setRestoring(true);
    setError(null);
    try {
      const res = await veraApi.restorePreprocessingRaw(dataset.dataset_id);
      setApplyReport(null);
      await onDatasetUpdated?.(res.dataset);
      await fetchPlan();
    } catch (err: unknown) {
      setError(readableError(err));
    } finally {
      setRestoring(false);
    }
  }

  async function handleDownloadCleanedCsv() {
    try {
      const csv = await veraApi.getDatasetCsv(dataset.dataset_id);
      const base = dataset.filename
        .replace(/\.[^.]+$/, "")
        .replace(/[^a-zA-Z0-9_-]+/g, "_");
      triggerFileDownload(csv, `${base}_nettoye.csv`, "text/csv;charset=utf-8");
    } catch (err: unknown) {
      setError(readableError(err));
    }
  }

  const stats = useMemo(() => {
    const props = plan?.proposals || [];
    const approved = props.filter((p) => decisions[p.id] === "approved").length;
    const rejected = props.filter((p) => decisions[p.id] === "rejected").length;
    const pending = props.length - approved - rejected;
    return { total: props.length, approved, rejected, pending };
  }, [plan, decisions]);

  function approveAllRecommended() {
    if (!plan) return;
    const nextDec: Record<string, DecisionState> = {};
    const nextMeth: Record<string, string> = {};
    for (const p of plan.proposals) {
      nextDec[p.id] = "approved";
      nextMeth[p.id] = selectedMethods[p.id] || p.recommended_method;
    }
    setDecisions(nextDec);
    setSelectedMethods(nextMeth);
  }

  function resetAllDecisions() {
    if (!plan) return;
    const nextDec: Record<string, DecisionState> = {};
    const nextMeth: Record<string, string> = {};
    for (const p of plan.proposals) {
      nextDec[p.id] = "pending";
      nextMeth[p.id] = p.recommended_method;
    }
    setDecisions(nextDec);
    setSelectedMethods(nextMeth);
  }

  return (
    <div className="h-full overflow-y-auto bg-[#EEF2F7]">
      <div className="mx-auto w-full max-w-[1600px] space-y-5 px-4 py-5 sm:px-6 lg:px-7">
        {/* Agent Header Panel */}
        <section className="card overflow-hidden">
          <div className="panel-header flex flex-col gap-3 px-5 py-3.5 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex min-w-0 items-center gap-3">
              <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-[#2563EB] to-[#1D4ED8] text-white shadow-xs">
                <Wand2 size={18} aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="text-sm font-bold text-slate-950 sm:text-base">
                    SANA — Agent de préparation et de contrôle des données
                  </h1>
                  <span className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-[#1D4ED8]">
                    <ShieldCheck size={12} aria-hidden="true" />
                    <span>Validation humaine · Réversible</span>
                  </span>
                </div>
                <p className="mt-0.5 truncate text-xs text-slate-600">
                  Analyse structurelle dédiée de{" "}
                  <strong className="text-slate-900">{dataset.filename}</strong>
                  {dataset.sheet_name ? ` (${dataset.sheet_name})` : ""}
                </p>
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
              {(plan?.has_backup || applyReport?.has_backup) && (
                <button
                  type="button"
                  disabled={restoring || applying}
                  onClick={() => void handleRestoreRaw()}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 text-xs font-semibold text-amber-900 transition hover:bg-amber-100 disabled:opacity-50 motion-reduce:transition-none"
                >
                  <Undo2 size={14} aria-hidden="true" />
                  <span>
                    {restoring ? "Restauration..." : "Revenir aux données brutes"}
                  </span>
                </button>
              )}
              {subView === "cleaning" && plan && plan.proposals.length > 0 && (
                <>
                  <button
                    type="button"
                    onClick={approveAllRecommended}
                    className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 text-xs font-semibold text-white transition hover:bg-[#1D4ED8] motion-reduce:transition-none"
                  >
                    <CheckCheck size={14} aria-hidden="true" />
                    <span>Tout approuver</span>
                  </button>
                  <button
                    type="button"
                    onClick={resetAllDecisions}
                    className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 motion-reduce:transition-none"
                  >
                    <RotateCcw size={13} aria-hidden="true" />
                    <span>Réinitialiser</span>
                  </button>
                </>
              )}
            </div>
          </div>

          <div className="space-y-4 p-5">
            {loading && (
              <div className="flex items-center gap-2.5 py-6 text-sm font-medium text-[#2563EB]">
                <Loader2
                  size={18}
                  className="animate-spin motion-reduce:animate-none"
                  aria-hidden="true"
                />
                <span>
                  SANA inspecte vos colonnes, la granularité, les formules et la qualité du fichier...
                </span>
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="flex items-center gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
              >
                <AlertCircle size={17} className="shrink-0" aria-hidden="true" />
                <span>{error}</span>
              </div>
            )}

            {plan && !loading && (
              <>
                {/* Sub-navigation parcours Préparation (répartition égale sur 100 % de la largeur) */}
                <nav
                  aria-label="Parcours de préparation"
                  className="grid grid-cols-2 gap-1.5 rounded-xl border border-slate-200 bg-slate-100/90 p-1.5 sm:grid-cols-3 lg:grid-cols-5"
                >
                  {(
                    [
                      { id: "revenue", label: "Vérifier mon chiffre d'affaires" },
                      {
                        id: "cleaning",
                        label: `Nettoyage & Qualité (${stats.total})`,
                      },
                      { id: "benchmark", label: "Comparer les imputations" },
                      { id: "reconcile", label: "Rapprocher deux sources" },
                      {
                        id: "rules",
                        label: `Règles mémorisées${
                          (plan.workspace_rules?.suspended_count || 0) > 0
                            ? ` (${plan.workspace_rules!.suspended_count} alerte)`
                            : ""
                        }`,
                      },
                    ] as const
                  ).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSubView(item.id)}
                      className={`flex min-h-[40px] w-full items-center justify-center rounded-lg px-3 text-center text-xs font-semibold transition motion-reduce:transition-none ${
                        subView === item.id
                          ? "bg-[#2563EB] text-white shadow-xs"
                          : "bg-white/60 text-slate-700 hover:bg-white hover:text-slate-950"
                      }`}
                    >
                      {item.label}
                    </button>
                  ))}
                </nav>

                {subView === "revenue" && (
                  <RevenueVerifierPanel
                    dataset={dataset}
                    plan={plan}
                    approvedActions={approvedActionsList}
                    onApplyWithContext={handleApplyWithContext}
                    onSaveRule={async (payload) => {
                      await veraApi.saveWorkspaceRule(workspaceId, {
                        file_type: "ventes",
                        ...payload,
                      });
                      await fetchPlan();
                    }}
                  />
                )}

                {subView === "benchmark" && (
                  <ImputationBenchmarkPanel dataset={dataset} />
                )}

                {subView === "reconcile" && (
                  <ReconcileSourcesPanel dataset={dataset} />
                )}

                {subView === "rules" && (
                  <WorkspaceRulesPanel
                    workspaceId={workspaceId}
                    plan={plan}
                    onWorkspaceChange={setWorkspaceId}
                  />
                )}

                {subView === "cleaning" && (
                  <>
                <p className="text-sm font-medium text-slate-800">
                  {plan.summary_fr}
                </p>

                <dl className="grid grid-cols-2 gap-3.5 sm:grid-cols-4">
                  <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                    <dt className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                      Propositions
                    </dt>
                    <dd className="metric-value mt-1 text-2xl font-bold text-slate-950">
                      {stats.total}
                    </dd>
                  </div>
                  <div className="rounded-xl border border-orange-200 bg-orange-50/70 p-3.5">
                    <dt className="text-[11px] font-bold uppercase tracking-wider text-[#C2410C]">
                      Prioritaires
                    </dt>
                    <dd className="metric-value mt-1 text-2xl font-bold text-[#9A3412]">
                      {plan.counts.high}
                    </dd>
                  </div>
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3.5">
                    <dt className="text-[11px] font-bold uppercase tracking-wider text-emerald-800">
                      Approuvées
                    </dt>
                    <dd className="metric-value mt-1 text-2xl font-bold text-emerald-900">
                      {stats.approved}
                    </dd>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                    <dt className="text-[11px] font-bold uppercase tracking-wider text-slate-600">
                      Refusées / En attente
                    </dt>
                    <dd className="metric-value mt-1 text-2xl font-bold text-slate-800">
                      {stats.rejected} / {stats.pending}
                    </dd>
                  </div>
                </dl>
                  </>
                )}
              </>
            )}
          </div>
        </section>

        {/* Before / After Verified Execution Report */}
        {applyReport && (
          <section className="card overflow-hidden border-emerald-300">
            <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <CheckCircle2
                  size={17}
                  className="text-emerald-600"
                  aria-hidden="true"
                />
                <h2 className="text-sm font-bold text-slate-950">
                  Bilan Avant / Après vérifié ({applyReport.applied_count} action(s) appliquée(s))
                </h2>
              </div>
              <span className="inline-flex items-center gap-1.5 font-mono-code text-[11px] font-medium text-slate-500">
                <Fingerprint size={13} className="text-[#2563EB]" aria-hidden="true" />
                SHA-256 : {applyReport.pipeline_hash.slice(0, 16)}
              </span>
            </div>

            <div className="space-y-4 p-5">
              <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3.5">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-800">
                    Score qualité
                  </p>
                  <p className="metric-value mt-1 flex items-center gap-1.5 text-lg font-bold text-emerald-950">
                    <span>{applyReport.before.quality_score}</span>
                    <ArrowRight size={14} aria-hidden="true" />
                    <span>{applyReport.after.quality_score}/100</span>
                  </p>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-slate-600">
                    Complétude
                  </p>
                  <p className="metric-value mt-1 flex items-center gap-1.5 text-lg font-bold text-slate-950">
                    <span>{applyReport.before.completeness_percent}%</span>
                    <ArrowRight size={14} aria-hidden="true" />
                    <span>{applyReport.after.completeness_percent}%</span>
                  </p>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-slate-600">
                    Doublons
                  </p>
                  <p className="metric-value mt-1 flex items-center gap-1.5 text-lg font-bold text-slate-950">
                    <span>{applyReport.before.duplicate_rows}</span>
                    <ArrowRight size={14} aria-hidden="true" />
                    <span>{applyReport.after.duplicate_rows}</span>
                  </p>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-slate-600">
                    Lignes / Colonnes
                  </p>
                  <p className="metric-value mt-1 text-base font-bold text-slate-950">
                    {applyReport.after.row_count.toLocaleString("fr-FR")} ×{" "}
                    {applyReport.after.column_count}
                  </p>
                </div>
              </div>

              <ul className="space-y-1.5 rounded-xl border border-slate-200/80 bg-slate-50/60 p-3.5 text-xs text-slate-800">
                {applyReport.steps.map((s, idx) => (
                  <li key={`${s.method}-${idx}`} className="flex items-start gap-2">
                    <CheckCircle2
                      size={14}
                      className="mt-0.5 shrink-0 text-emerald-600"
                      aria-hidden="true"
                    />
                    <span>{s.summary_fr}</span>
                  </li>
                ))}
              </ul>

              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => void handleDownloadCleanedCsv()}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-emerald-600 px-4 text-xs font-bold text-white shadow-xs transition hover:bg-emerald-700 motion-reduce:transition-none"
                >
                  <Download size={14} aria-hidden="true" />
                  <span>Télécharger le CSV nettoyé</span>
                </button>
                {onGoToOverview && (
                  <button
                    type="button"
                    onClick={onGoToOverview}
                    className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 text-xs font-bold text-slate-800 transition hover:border-[#2563EB] hover:text-[#1D4ED8] motion-reduce:transition-none"
                  >
                    <span>Voir la Vue d&apos;ensemble mise à jour</span>
                    <ArrowRight size={14} aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>
          </section>
        )}

        {/* Empty / Clean state */}
        {subView === "cleaning" && plan && !loading && plan.proposals.length === 0 && (
          <section className="card p-8 text-center">
            <CheckCircle2
              size={32}
              className="mx-auto text-emerald-600"
              aria-hidden="true"
            />
            <h2 className="mt-3 text-base font-bold text-slate-950">
              Jeu de données prêt à l&apos;analyse
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              Aucun doublon, aucune valeur manquante et aucune anomalie bloquante détectée.
            </p>
          </section>
        )}

        {/* Proposals List */}
        {subView === "cleaning" && plan && !loading && plan.proposals.length > 0 && (
          <div className="space-y-4">
            {plan.proposals.map((prop) => {
              const decision = decisions[prop.id] || "pending";
              const chosenKey =
                selectedMethods[prop.id] || prop.recommended_method;
              const chosenOption =
                prop.options.find((o) => o.key === chosenKey) || prop.options[0];

              const sevStyle =
                prop.severity === "high"
                  ? {
                      border: "border-l-[#EA580C]",
                      badge: "border-orange-200 bg-orange-50 text-[#C2410C]",
                      label: "Prioritaire",
                    }
                  : prop.severity === "medium"
                    ? {
                        border: "border-l-[#2563EB]",
                        badge: "border-blue-200 bg-blue-50 text-[#1D4ED8]",
                        label: "Modéré",
                      }
                    : {
                        border: "border-l-[#0891B2]",
                        badge: "border-cyan-200 bg-cyan-50 text-cyan-800",
                        label: "Contrôle métier",
                      };

              return (
                <article
                  key={prop.id}
                  className={`card overflow-hidden border-l-4 ${sevStyle.border} ${
                    decision === "rejected" ? "opacity-75" : ""
                  }`}
                >
                  {/* Proposal Header */}
                  <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${sevStyle.badge}`}
                      >
                        {prop.severity === "high" ? (
                          <AlertTriangle size={12} aria-hidden="true" />
                        ) : (
                          <Info size={12} aria-hidden="true" />
                        )}
                        {sevStyle.label}
                      </span>
                      <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                        {prop.category_label}
                      </span>
                      {prop.column && (
                        <code className="font-mono-code rounded-md bg-slate-900 px-2 py-0.5 text-[11px] font-semibold text-white">
                          {prop.column}
                        </code>
                      )}
                    </div>

                    <span
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                        decision === "approved"
                          ? "bg-emerald-100 text-emerald-800"
                          : decision === "rejected"
                            ? "bg-slate-200 text-slate-700"
                            : "bg-amber-100 text-amber-900"
                      }`}
                    >
                      {decision === "approved"
                        ? "Approuvé"
                        : decision === "rejected"
                          ? "Refusé / Ignoré"
                          : "En attente de validation"}
                    </span>
                  </div>

                  {/* Proposal Body: 2 delimited columns */}
                  <div className="grid gap-4 p-5 lg:grid-cols-2">
                    <div className="space-y-2.5 rounded-xl border border-slate-200/80 bg-slate-50/70 p-4">
                      <h2 className="text-sm font-bold text-slate-950">
                        {prop.title}
                      </h2>
                      <p className="text-xs leading-relaxed text-slate-700">
                        {prop.diagnosis_fr}
                      </p>
                      <div className="rounded-lg border border-blue-200/80 bg-blue-50/60 px-3 py-2.5 text-xs leading-relaxed text-slate-800">
                        <strong className="font-bold text-[#1D4ED8]">
                          Recommandation de l&apos;agent :{" "}
                        </strong>
                        {prop.rationale_fr}
                      </div>
                    </div>

                    <div className="flex flex-col justify-between space-y-3 rounded-xl border border-slate-200/80 bg-white p-4">
                      <div>
                        <label
                          htmlFor={`prep-method-${prop.id}`}
                          className="block text-[11px] font-bold uppercase tracking-wider text-slate-600"
                        >
                          Méthode de traitement choisie
                        </label>
                        <select
                          id={`prep-method-${prop.id}`}
                          value={chosenKey}
                          onChange={(e) =>
                            setSelectedMethods((prev) => ({
                              ...prev,
                              [prop.id]: e.target.value,
                            }))
                          }
                          className="mt-1.5 min-h-[44px] w-full rounded-xl border border-slate-300 bg-slate-50/60 px-3 text-xs font-semibold text-slate-900 focus:border-[#2563EB] focus:bg-white"
                        >
                          {prop.options.map((opt) => (
                            <option key={opt.key} value={opt.key}>
                              {opt.recommended ? "★ (Recommandé) " : ""}
                              {opt.label}
                            </option>
                          ))}
                        </select>
                        {chosenOption && (
                          <p className="mt-2 text-xs text-slate-600">
                            <strong className="text-slate-800">Avantage : </strong>
                            {chosenOption.pros_fr}
                          </p>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                        <button
                          type="button"
                          onClick={() =>
                            setDecisions((prev) => ({
                              ...prev,
                              [prop.id]: "approved",
                            }))
                          }
                          className={`inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl border px-4 text-xs font-bold transition motion-reduce:transition-none ${
                            decision === "approved"
                              ? "border-emerald-600 bg-emerald-600 text-white shadow-xs"
                              : "border-emerald-300 bg-emerald-50/70 text-emerald-800 hover:bg-emerald-100"
                          }`}
                        >
                          <CheckCircle2 size={15} aria-hidden="true" />
                          <span>Approuver</span>
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setDecisions((prev) => ({
                              ...prev,
                              [prop.id]: "rejected",
                            }))
                          }
                          className={`inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl border px-4 text-xs font-bold transition motion-reduce:transition-none ${
                            decision === "rejected"
                              ? "border-slate-700 bg-slate-800 text-white shadow-xs"
                              : "border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                          }`}
                        >
                          <XCircle size={15} aria-hidden="true" />
                          <span>Refuser / Ignorer</span>
                        </button>
                      </div>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}

        {/* Approved Plan Footer Bar */}
        {plan && !loading && stats.approved > 0 && (
          <section className="card overflow-hidden border-[#2563EB]/40">
            <div className="flex flex-wrap items-center justify-between gap-3 bg-gradient-to-r from-[#EFF6FF] to-white px-5 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-950">
                  Plan prêt à exécuter : {stats.approved} action(s) approuvée(s) sur{" "}
                  {stats.total}
                </h2>
                <p className="mt-0.5 text-xs text-slate-600">
                  Exécution 100 % déterministe avec sauvegarde automatique des données brutes
                  (annulation en 1 clic à tout moment).
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {onSendPlanToNotebook && (
                  <button
                    type="button"
                    disabled={applying}
                    onClick={() =>
                      onSendPlanToNotebook(
                        buildPythonForApprovedPlan(
                          plan.proposals,
                          decisions,
                          selectedMethods
                        )
                      )
                    }
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-xs font-bold text-slate-800 transition hover:border-[#2563EB] hover:text-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
                  >
                    <Code2 size={15} aria-hidden="true" />
                    <span>Voir en Python</span>
                  </button>
                )}
                <button
                  type="button"
                  disabled={applying}
                  onClick={() => void handleApplyApprovedPlan()}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-gradient-to-r from-[#2563EB] to-[#1D4ED8] px-5 text-xs font-bold text-white shadow-[0_3px_10px_rgba(37,99,235,0.28)] transition hover:opacity-95 disabled:opacity-60 motion-reduce:transition-none"
                >
                  {applying ? (
                    <Loader2
                      size={15}
                      className="animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <Play size={14} aria-hidden="true" />
                  )}
                  <span>
                    {applying
                      ? "Exécution en cours..."
                      : `Appliquer le plan approuvé (${stats.approved})`}
                  </span>
                </button>
              </div>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
