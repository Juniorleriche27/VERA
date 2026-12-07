"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Code2,
  Database,
  Download,
  FileSpreadsheet,
  Filter,
  Info,
  Loader2,
  Maximize2,
  Printer,
  RotateCcw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import { veraApi } from "@/lib/vera-api";
import { triggerFileDownload } from "@/lib/notebook-export";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  formatExactFr,
  formatNumberFr,
  formatPercentFr,
} from "@/lib/format-fr";
import type {
  DatasetOverviewResponse,
  DatasetPreview,
  DatasetProfile,
  ExcelSheetMeta,
  KpiCardData,
} from "@/types/vera";

const ROW_COUNT_METRIC = "__row_count__";
const FILTER_DIM_PRIORITY = [
  "statut",
  "status",
  "pays",
  "country",
  "segment",
  "canal",
  "channel",
  "categorie",
  "catégorie",
  "category",
  "mode_paiement",
  "region",
  "région",
];

const KPI_ACCENTS = [
  {
    bar: "from-[#2563EB] to-[#1D4ED8]",
    badge: "bg-blue-50 text-[#1D4ED8] border-blue-200/80",
  },
  {
    bar: "from-[#4F46E5] to-[#4338CA]",
    badge: "bg-indigo-50 text-indigo-700 border-indigo-200/80",
  },
  {
    bar: "from-[#059669] to-[#047857]",
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200/80",
  },
  {
    bar: "from-[#0891B2] to-[#0E7490]",
    badge: "bg-cyan-50 text-cyan-800 border-cyan-200/80",
  },
] as const;

function classifyHighlight(text: string): {
  label: string;
  accent: string;
  pill: string;
} {
  const low = text.toLowerCase();
  if (low.startsWith("tendance")) {
    return {
      label: "Tendance",
      accent: "border-l-[#2563EB]",
      pill: "bg-blue-50 text-[#1D4ED8]",
    };
  }
  if (low.startsWith("rupture")) {
    return {
      label: "Point de rupture",
      accent: "border-l-[#EA580C]",
      pill: "bg-orange-50 text-[#C2410C]",
    };
  }
  if (low.startsWith("prévision") || low.startsWith("prevision")) {
    return {
      label: "Prévision",
      accent: "border-l-[#0891B2]",
      pill: "bg-cyan-50 text-cyan-800",
    };
  }
  if (low.startsWith("segment")) {
    return {
      label: "Segment leader",
      accent: "border-l-[#059669]",
      pill: "bg-emerald-50 text-emerald-800",
    };
  }
  if (low.startsWith("santé") || low.startsWith("sante")) {
    return {
      label: "Qualité & Santé",
      accent: "border-l-[#4F46E5]",
      pill: "bg-indigo-50 text-indigo-800",
    };
  }
  return {
    label: "Constat vérifié",
    accent: "border-l-slate-500",
    pill: "bg-slate-100 text-slate-700",
  };
}

function formatKpiPrimary(kpi: KpiCardData): string {
  const isMean = kpi.primary_agg === "mean";
  const raw = isMean ? kpi.mean : kpi.sum;
  const colLow = kpi.column.toLowerCase();
  const isUnitRatio =
    isMean &&
    (colLow.includes("pct") ||
      colLow.includes("pourcent") ||
      colLow.includes("taux") ||
      colLow.includes("remise")) &&
    kpi.min >= 0 &&
    kpi.max <= 1;
  if (isUnitRatio) {
    return `${(raw * 100).toLocaleString("fr-FR", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    })} %`;
  }
  return formatNumberFr(raw);
}

interface OverviewTabProps {
  datasetId?: string;
  datasetName?: string;
  profile?: DatasetProfile;
  overview: DatasetOverviewResponse;
  loading: boolean;
  sheets?: ExcelSheetMeta[];
  activeSheet?: string | null;
  warnings?: string[];
  switchingSheet?: boolean;
  onSwitchSheet?: (sheetName: string) => void;
  onUpdateColumnRoles?: (
    roles: Record<string, "measure" | "time" | "dimension" | "ignore">
  ) => void;
  onOpenCleaningInNotebook?: (code: string) => void;
  onSelectColumns: (next: {
    metric_column?: string;
    time_column?: string;
    group_column?: string;
    granularity?: "day" | "week" | "month";
    filters?: Record<string, string>;
    date_from?: string;
    date_to?: string;
  }) => void;
  onAskSuggested: (question: string) => void;
}

const FULLSCREEN_PAGE_SIZE = 100;

export function OverviewTab({
  datasetId,
  datasetName,
  profile,
  overview,
  loading,
  sheets,
  activeSheet,
  warnings,
  switchingSheet = false,
  onSwitchSheet,
  onUpdateColumnRoles,
  onOpenCleaningInNotebook,
  onSelectColumns,
  onAskSuggested,
}: OverviewTabProps) {
  const {
    selected,
    available_columns,
    kpis,
    quality,
    timeseries,
    breakdown,
    highlights_fr,
    preview,
  } = overview;

  const [previewFullscreen, setPreviewFullscreen] = useState(false);
  const [fsPreview, setFsPreview] = useState<DatasetPreview | null>(null);
  const [fsOffset, setFsOffset] = useState(0);
  const [fsLoading, setFsLoading] = useState(false);
  const [fsQuery, setFsQuery] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [showColumnManager, setShowColumnManager] = useState(false);
  const [csvDownloading, setCsvDownloading] = useState(false);
  const [draftRoles, setDraftRoles] = useState<
    Record<string, "measure" | "time" | "dimension" | "ignore">
  >({});

  const currentGranularity = (
    selected.granularity === "week" || selected.granularity === "month"
      ? selected.granularity
      : "day"
  ) as "day" | "week" | "month";

  const activeFilters = useMemo(
    () => overview.filter_summary?.active_filters || {},
    [overview.filter_summary?.active_filters]
  );
  const currentDateFrom = overview.filter_summary?.date_from || "";
  const currentDateTo = overview.filter_summary?.date_to || "";
  const hasActiveFilters =
    Object.keys(activeFilters).length > 0 ||
    Boolean(currentDateFrom) ||
    Boolean(currentDateTo);

  const filterDimensions = useMemo(() => {
    const dims = Object.keys(overview.dimension_values || {});
    return [...dims]
      .sort((a, b) => {
        const idxA = FILTER_DIM_PRIORITY.findIndex((h) =>
          a.toLowerCase().includes(h)
        );
        const idxB = FILTER_DIM_PRIORITY.findIndex((h) =>
          b.toLowerCase().includes(h)
        );
        const scoreA = idxA === -1 ? 99 : idxA;
        const scoreB = idxB === -1 ? 99 : idxB;
        return scoreA - scoreB;
      })
      .slice(0, 3);
  }, [overview.dimension_values]);

  function emitOverviewChange(overrides: {
    metric_column?: string;
    time_column?: string;
    group_column?: string;
    granularity?: "day" | "week" | "month";
    filters?: Record<string, string>;
    date_from?: string;
    date_to?: string;
  }) {
    onSelectColumns({
      metric_column: overrides.metric_column ?? selected.metric_column ?? undefined,
      time_column: overrides.time_column ?? selected.time_column ?? undefined,
      group_column: overrides.group_column ?? selected.group_column ?? undefined,
      granularity: overrides.granularity ?? currentGranularity,
      filters: overrides.filters ?? activeFilters,
      date_from:
        overrides.date_from !== undefined
          ? overrides.date_from || undefined
          : currentDateFrom || undefined,
      date_to:
        overrides.date_to !== undefined
          ? overrides.date_to || undefined
          : currentDateTo || undefined,
    });
  }

  async function handleDownloadFilteredCsv() {
    if (!datasetId || csvDownloading) return;
    setCsvDownloading(true);
    try {
      const csv = await veraApi.getDatasetCsv(datasetId, {
        filters: activeFilters,
        time_column: selected.time_column || undefined,
        date_from: currentDateFrom || undefined,
        date_to: currentDateTo || undefined,
      });
      const base = (datasetName || "donnees")
        .replace(/\.[^.]+$/, "")
        .replace(/[^a-zA-Z0-9_-]+/g, "_");
      const suffix = hasActiveFilters ? "_filtre" : "";
      triggerFileDownload(csv, `${base}${suffix}.csv`, "text/csv;charset=utf-8");
    } finally {
      setCsvDownloading(false);
    }
  }

  function handleOpenCleaningNotebook() {
    if (!onOpenCleaningInNotebook) return;
    const lines: string[] = [
      `# Nettoyage automatique généré par VERA (Santé : ${quality.score}/100)`,
      `df_clean = df.copy()`,
    ];
    if (quality.duplicate_rows > 0) {
      if (quality.duplicate_column) {
        lines.push(
          `# Supprimer les ${quality.duplicate_rows} doublon(s) sur '${quality.duplicate_column}'`,
          `df_clean = df_clean.drop_duplicates(subset=[${JSON.stringify(quality.duplicate_column)}], keep="first")`
        );
      } else {
        lines.push(
          `# Supprimer les ${quality.duplicate_rows} ligne(s) dupliquée(s)`,
          `df_clean = df_clean.drop_duplicates()`
        );
      }
    }
    if (quality.missing_columns.length > 0) {
      lines.push(`# Aperçu des valeurs manquantes restantes`);
      lines.push(`print(df_clean.isna().sum()[df_clean.isna().sum() > 0])`);
    }
    lines.push(
      `print(f"Avant : {len(df):,} lignes -> Après nettoyage : {len(df_clean):,} lignes")`,
      `df_clean.head(8)`
    );
    onOpenCleaningInNotebook(lines.join("\n"));
  }

  function openColumnManager() {
    const initial: Record<string, "measure" | "time" | "dimension" | "ignore"> = {};
    for (const col of profile?.columns || []) {
      const r = col.role;
      initial[col.name] =
        r === "measure" || r === "time" || r === "dimension" || r === "ignore"
          ? r
          : "dimension";
    }
    setDraftRoles(initial);
    setShowColumnManager(true);
  }

  const loadFullscreenPage = useCallback(
    async (nextOffset: number) => {
      if (!datasetId) {
        setFsPreview(preview);
        setFsOffset(0);
        return;
      }
      setFsLoading(true);
      try {
        const data = await veraApi.getPreview(datasetId, {
          offset: nextOffset,
          limit: FULLSCREEN_PAGE_SIZE,
        });
        setFsPreview(data);
        setFsOffset(data.offset ?? nextOffset);
      } catch {
        setFsPreview(preview);
        setFsOffset(0);
      } finally {
        setFsLoading(false);
      }
    },
    [datasetId, preview]
  );

  function openFullscreenPreview() {
    setFsQuery("");
    setPreviewFullscreen(true);
    void loadFullscreenPage(0);
  }

  useEffect(() => {
    if (!previewFullscreen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPreviewFullscreen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [previewFullscreen]);

  const activeFsPreview = fsPreview ?? preview;
  const filteredFsRows = useMemo(() => {
    const q = fsQuery.trim().toLowerCase();
    if (!q) return activeFsPreview.rows;
    return activeFsPreview.rows.filter((row) =>
      activeFsPreview.columns.some((col) => {
        const v = row[col];
        return v !== null && v !== undefined && String(v).toLowerCase().includes(q);
      })
    );
  }, [activeFsPreview, fsQuery]);

  const fsTotalPages = Math.max(
    1,
    Math.ceil(activeFsPreview.total_rows / FULLSCREEN_PAGE_SIZE)
  );
  const fsCurrentPage = Math.floor(fsOffset / FULLSCREEN_PAGE_SIZE) + 1;

  const resolvedSheets = sheets?.length
    ? sheets
    : overview.dataset_meta?.sheets || [];
  const resolvedActiveSheet =
    activeSheet ?? overview.dataset_meta?.sheet_name ?? null;
  const resolvedWarnings = warnings?.length
    ? warnings
    : overview.dataset_meta?.warnings || [];
  const hasCautionWarning = resolvedWarnings.some((w) =>
    w.startsWith("Attention :")
  );
  const recommendedDataSheet = resolvedSheets.find((s) => s.kind === "data");

  const tsData = (timeseries?.points || []).map((pt) => {
    const low = pt.lower;
    const high = pt.upper;
    const hasBand =
      low !== null && high !== null && Number.isFinite(low) && Number.isFinite(high);
    return {
      ...pt,
      anomalyPoint: pt.is_anomaly ? pt.observed : null,
      bandBase: hasBand ? low : null,
      bandSpread: hasBand ? Math.max(0, high - low) : null,
    };
  });

  const qualityTone =
    quality.score >= 85
      ? "border-emerald-200/80 bg-emerald-50 text-emerald-800"
      : quality.score >= 65
        ? "border-amber-200/80 bg-amber-50 text-amber-800"
        : "border-red-200/80 bg-red-50 text-red-800";

  return (
    <div className="space-y-5">
      {/* Multi-Sheet Excel Switcher */}
      {resolvedSheets.length > 1 && onSwitchSheet && (
        <section
          aria-label="Onglets du classeur Excel"
          className="card no-print overflow-hidden"
        >
          <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-700">
              <FileSpreadsheet
                size={15}
                className="shrink-0 text-[#2563EB]"
                aria-hidden="true"
              />
              <span>Onglets du classeur ({resolvedSheets.length})</span>
            </div>
            {switchingSheet && (
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#2563EB]">
                <Loader2
                  size={13}
                  className="animate-spin motion-reduce:animate-none"
                  aria-hidden="true"
                />
                <span>Changement d&apos;onglet...</span>
              </span>
            )}
          </div>

          <div
            role="tablist"
            aria-label="Choisir l'onglet Excel à analyser"
            className={`grid gap-3 p-4 ${
              resolvedSheets.length === 2
                ? "grid-cols-1 sm:grid-cols-2"
                : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3"
            }`}
          >
            {resolvedSheets.map((sheet) => {
              const isActive = sheet.name === resolvedActiveSheet;
              const badgeLabel =
                sheet.kind === "summary"
                  ? "Synthèse"
                  : sheet.kind === "dictionary"
                    ? "Dictionnaire"
                    : `${sheet.row_count.toLocaleString("fr-FR")} lignes`;
              return (
                <button
                  key={sheet.name}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  disabled={switchingSheet || loading}
                  onClick={() => {
                    if (!isActive) onSwitchSheet(sheet.name);
                  }}
                  className={`flex min-h-[48px] w-full items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-left text-xs font-semibold transition motion-reduce:transition-none disabled:opacity-60 ${
                    isActive
                      ? "border-[#1D4ED8] bg-gradient-to-r from-[#2563EB] to-[#1D4ED8] text-white shadow-[0_3px_10px_rgba(37,99,235,0.28)]"
                      : "border-slate-300/90 bg-slate-50/70 text-slate-800 hover:border-[#2563EB] hover:bg-blue-50/60 hover:text-[#1D4ED8]"
                  }`}
                >
                  <span className="min-w-0 truncate">{sheet.name}</span>
                  <span
                    className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                      isActive
                        ? "bg-white/20 text-white"
                        : sheet.kind === "summary"
                          ? "border border-amber-200 bg-amber-50 text-amber-800"
                          : sheet.kind === "dictionary"
                            ? "border border-slate-200 bg-white text-slate-700"
                            : "border border-blue-200 bg-blue-50 text-[#1D4ED8]"
                    }`}
                  >
                    {badgeLabel}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {/* Ingestion Preparation & Sheet Warnings */}
      {resolvedWarnings.length > 0 && (
        <section
          aria-label="Informations sur la préparation du fichier"
          className={`rounded-xl border border-l-4 px-4 py-3 text-xs shadow-2xs ${
            hasCautionWarning
              ? "border-amber-300 border-l-[#EA580C] bg-amber-50/95 text-amber-950"
              : "border-blue-200/90 border-l-[#2563EB] bg-white text-slate-800"
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 flex-1 items-start gap-2.5">
              {hasCautionWarning ? (
                <AlertTriangle
                  size={16}
                  className="mt-0.5 shrink-0 text-[#EA580C]"
                  aria-hidden="true"
                />
              ) : (
                <Info
                  size={16}
                  className="mt-0.5 shrink-0 text-[#2563EB]"
                  aria-hidden="true"
                />
              )}
              <ul className="space-y-1 leading-relaxed">
                {resolvedWarnings.map((w) => (
                  <li key={w} className="font-medium">
                    {w}
                  </li>
                ))}
              </ul>
            </div>

            {hasCautionWarning &&
              recommendedDataSheet &&
              recommendedDataSheet.name !== resolvedActiveSheet &&
              onSwitchSheet && (
                <button
                  type="button"
                  disabled={switchingSheet}
                  onClick={() => onSwitchSheet(recommendedDataSheet.name)}
                  className="inline-flex min-h-[44px] shrink-0 items-center gap-1.5 rounded-xl bg-[#EA580C] px-4 text-xs font-semibold text-white shadow-xs transition hover:bg-[#C2410C] motion-reduce:transition-none disabled:opacity-60"
                >
                  <span>
                    Ouvrir « {recommendedDataSheet.name} » (
                    {recommendedDataSheet.row_count.toLocaleString("fr-FR")}{" "}
                    lignes)
                  </span>
                </button>
              )}
          </div>
        </section>
      )}

      {/* Column Controls & Business Filters Bar */}
      <section
        aria-label="Réglages des colonnes et filtres"
        className="card no-print overflow-hidden"
      >
        <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-2.5">
          <span className="text-[11px] font-bold uppercase tracking-wider text-slate-700">
            Paramètres d&apos;analyse
          </span>
          <div className="flex flex-wrap items-center gap-2">
            {(filterDimensions.length > 0 || available_columns.times.length > 0) && (
              <button
                type="button"
                onClick={() => setShowFilters((v) => !v)}
                aria-expanded={showFilters || hasActiveFilters}
                className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border px-3 text-xs font-semibold transition motion-reduce:transition-none ${
                  hasActiveFilters
                    ? "border-[#2563EB] bg-blue-50 text-[#1D4ED8]"
                    : showFilters
                      ? "border-slate-400 bg-slate-200/70 text-slate-900"
                      : "border-slate-300 bg-white text-slate-700 hover:border-[#2563EB] hover:text-[#1D4ED8]"
                }`}
              >
                <Filter size={14} aria-hidden="true" />
                <span>Filtres</span>
                {hasActiveFilters && (
                  <span className="rounded-full bg-[#2563EB] px-1.5 py-0.5 text-[10px] font-bold text-white">
                    {Object.keys(activeFilters).length +
                      (currentDateFrom || currentDateTo ? 1 : 0)}
                  </span>
                )}
              </button>
            )}

            {profile && onUpdateColumnRoles && (
              <button
                type="button"
                onClick={openColumnManager}
                className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-[#2563EB] hover:text-[#1D4ED8] motion-reduce:transition-none"
              >
                <SlidersHorizontal size={14} aria-hidden="true" />
                <span>Colonnes</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => window.print()}
              aria-label="Exporter la Vue d'ensemble en PDF"
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-[#2563EB] hover:text-[#1D4ED8] motion-reduce:transition-none"
            >
              <Printer size={14} aria-hidden="true" />
              <span>PDF</span>
            </button>
          </div>
        </div>

        <div className="space-y-4 p-4 sm:px-5">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div>
              <label
                htmlFor="ov-metric"
                className="block text-[11px] font-bold uppercase tracking-wider text-slate-600"
              >
                Indicateur principal
              </label>
              <select
                id="ov-metric"
                value={selected.metric_column || ""}
                disabled={loading}
                onChange={(e) =>
                  emitOverviewChange({ metric_column: e.target.value })
                }
                className="mt-1.5 min-h-[44px] w-full rounded-xl border border-slate-300 bg-slate-50/60 px-3.5 text-sm font-semibold text-slate-900 transition hover:border-slate-400 focus:border-[#2563EB] focus:bg-white"
              >
                {available_columns.measures.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
                <option value={ROW_COUNT_METRIC}>
                  Nombre de lignes / commandes
                </option>
              </select>
            </div>

            {available_columns.times.length > 0 && (
              <div>
                <label
                  htmlFor="ov-time"
                  className="block text-[11px] font-bold uppercase tracking-wider text-slate-600"
                >
                  Colonne de date
                </label>
                <select
                  id="ov-time"
                  value={selected.time_column || ""}
                  disabled={loading}
                  onChange={(e) =>
                    emitOverviewChange({ time_column: e.target.value })
                  }
                  className="mt-1.5 min-h-[44px] w-full rounded-xl border border-slate-300 bg-slate-50/60 px-3.5 text-sm font-semibold text-slate-900 transition hover:border-slate-400 focus:border-[#2563EB] focus:bg-white"
                >
                  {available_columns.times.map((col) => (
                    <option key={col} value={col}>
                      {col}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {available_columns.dimensions.length > 0 && (
              <div>
                <label
                  htmlFor="ov-group"
                  className="block text-[11px] font-bold uppercase tracking-wider text-slate-600"
                >
                  Segment / Catégorie
                </label>
                <select
                  id="ov-group"
                  value={selected.group_column || ""}
                  disabled={loading}
                  onChange={(e) =>
                    emitOverviewChange({ group_column: e.target.value })
                  }
                  className="mt-1.5 min-h-[44px] w-full rounded-xl border border-slate-300 bg-slate-50/60 px-3.5 text-sm font-semibold text-slate-900 transition hover:border-slate-400 focus:border-[#2563EB] focus:bg-white"
                >
                  {available_columns.dimensions.map((col) => (
                    <option key={col} value={col}>
                      {col}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Business Filters Panel */}
          {(showFilters || hasActiveFilters) && (
            <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
              <div className="flex flex-wrap items-end gap-3">
                {filterDimensions.map((dim) => (
                  <div key={dim} className="min-w-[140px] flex-1">
                    <label
                      htmlFor={`flt-${dim}`}
                      className="block text-[11px] font-semibold text-slate-700"
                    >
                      {dim}
                    </label>
                    <select
                      id={`flt-${dim}`}
                      value={activeFilters[dim] || ""}
                      disabled={loading}
                      onChange={(e) => {
                        const next = { ...activeFilters };
                        if (e.target.value) {
                          next[dim] = e.target.value;
                        } else {
                          delete next[dim];
                        }
                        emitOverviewChange({ filters: next });
                      }}
                      className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium text-slate-900 focus:border-[#2563EB]"
                    >
                      <option value="">Tous</option>
                      {(overview.dimension_values?.[dim] || []).map((val) => (
                        <option key={val} value={val}>
                          {val}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}

                {available_columns.times.length > 0 && (
                  <>
                    <div className="min-w-[140px]">
                      <label
                        htmlFor="flt-date-from"
                        className="block text-[11px] font-semibold text-slate-700"
                      >
                        Du
                      </label>
                      <input
                        id="flt-date-from"
                        type="date"
                        value={currentDateFrom}
                        min={overview.filter_summary?.time_bounds?.min || undefined}
                        max={overview.filter_summary?.time_bounds?.max || undefined}
                        disabled={loading}
                        onChange={(e) =>
                          emitOverviewChange({ date_from: e.target.value })
                        }
                        className="mt-1 min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium text-slate-900 focus:border-[#2563EB]"
                      />
                    </div>
                    <div className="min-w-[140px]">
                      <label
                        htmlFor="flt-date-to"
                        className="block text-[11px] font-semibold text-slate-700"
                      >
                        Au
                      </label>
                      <input
                        id="flt-date-to"
                        type="date"
                        value={currentDateTo}
                        min={overview.filter_summary?.time_bounds?.min || undefined}
                        max={overview.filter_summary?.time_bounds?.max || undefined}
                        disabled={loading}
                        onChange={(e) =>
                          emitOverviewChange({ date_to: e.target.value })
                        }
                        className="mt-1 min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-medium text-slate-900 focus:border-[#2563EB]"
                      />
                    </div>
                  </>
                )}

                {hasActiveFilters && (
                  <button
                    type="button"
                    disabled={loading}
                    onClick={() =>
                      emitOverviewChange({ filters: {}, date_from: "", date_to: "" })
                    }
                    className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-red-200 bg-white px-3.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 motion-reduce:transition-none"
                  >
                    <RotateCcw size={13} aria-hidden="true" />
                    <span>Réinitialiser</span>
                  </button>
                )}
              </div>

              {hasActiveFilters && overview.filter_summary && (
                <p className="mt-2.5 text-xs font-semibold text-[#1D4ED8]">
                  Périmètre filtré :{" "}
                  <strong>
                    {overview.filter_summary.filtered_rows.toLocaleString("fr-FR")}
                  </strong>{" "}
                  lignes sur{" "}
                  {overview.filter_summary.total_rows.toLocaleString("fr-FR")}.
                </p>
              )}
            </div>
          )}
        </div>
      </section>

      {/* Instant Highlights — Individual Delimited Insight Cards */}
      {highlights_fr.length > 0 && (
        <section
          aria-label="Synthèse automatique"
          className="card overflow-hidden"
        >
          <div className="panel-header flex items-center justify-between gap-2 px-5 py-3">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#1D4ED8]">
              <Activity size={15} aria-hidden="true" />
              <span>Synthèse automatique vérifiée</span>
            </div>
            <span className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-[#1D4ED8]">
              {highlights_fr.length} constats clés
            </span>
          </div>
          <div
            className={`grid gap-3.5 p-4 sm:p-5 ${
              highlights_fr.length <= 2
                ? "grid-cols-1 md:grid-cols-2"
                : highlights_fr.length === 3
                  ? "grid-cols-1 md:grid-cols-3"
                  : "grid-cols-1 sm:grid-cols-2 xl:grid-cols-4"
            }`}
          >
            {highlights_fr.map((item) => {
              const meta = classifyHighlight(item);
              return (
                <div
                  key={item}
                  className={`flex flex-col justify-between rounded-xl border border-slate-200/90 border-l-[3px] ${meta.accent} bg-slate-50/60 p-3.5 shadow-[0_1px_2px_rgba(15,23,42,0.03)]`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`inline-flex items-center rounded-md px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${meta.pill}`}
                    >
                      {meta.label}
                    </span>
                    <CheckCircle2
                      size={14}
                      className="shrink-0 text-slate-400"
                      aria-hidden="true"
                    />
                  </div>
                  <p className="mt-2.5 text-[13px] font-medium leading-snug text-slate-800">
                    {item}
                  </p>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* KPI Cards */}
      {kpis.length > 0 && (
        <section aria-label="Indicateurs clés">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {kpis.slice(0, 4).map((kpi, idx) => {
              const up = (kpi.change_percent ?? 0) > 0;
              const down = (kpi.change_percent ?? 0) < 0;
              const isMean = kpi.primary_agg === "mean";
              const accent = KPI_ACCENTS[idx % KPI_ACCENTS.length];
              return (
                <article
                  key={kpi.column}
                  className="card card-interactive flex flex-col justify-between overflow-hidden"
                >
                  <div
                    className={`h-1 w-full bg-gradient-to-r ${accent.bar}`}
                    aria-hidden="true"
                  />
                  <div className="p-5 pb-4">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="truncate text-[11px] font-bold uppercase tracking-wider text-slate-600">
                          {kpi.column}
                        </span>
                        <span
                          className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-bold ${accent.badge}`}
                        >
                          {isMean ? "Moy." : "Total"}
                        </span>
                      </div>
                      {kpi.change_percent !== null && (
                        <span
                          className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ${
                            up
                              ? "bg-emerald-50 text-emerald-800"
                              : down
                                ? "bg-red-50 text-red-700"
                                : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {up && <TrendingUp size={12} aria-hidden="true" />}
                          {down && <TrendingDown size={12} aria-hidden="true" />}
                          {formatPercentFr(kpi.change_percent)}
                        </span>
                      )}
                    </div>
                    <p
                      title={formatExactFr(isMean ? kpi.mean : kpi.sum)}
                      className="metric-value mt-3 text-[28px] font-bold leading-none text-slate-950"
                    >
                      {formatKpiPrimary(kpi)}
                    </p>
                  </div>
                  <div className="border-t border-slate-200/80 bg-slate-50/90 px-5 py-2.5 text-xs text-slate-600">
                    {isMean ? (
                      <>
                        Méd.{" "}
                        <span className="metric-value font-semibold text-slate-900">
                          {formatNumberFr(kpi.median)}
                        </span>{" "}
                        · Min–Max{" "}
                        <span className="metric-value font-semibold text-slate-900">
                          {formatNumberFr(kpi.min)}–{formatNumberFr(kpi.max)}
                        </span>
                      </>
                    ) : (
                      <>
                        Moy.{" "}
                        <span className="metric-value font-semibold text-slate-900">
                          {formatNumberFr(kpi.mean)}
                        </span>{" "}
                        · Méd.{" "}
                        <span className="metric-value font-semibold text-slate-900">
                          {formatNumberFr(kpi.median)}
                        </span>
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      )}

      {/* Main Chart */}
      {timeseries && tsData.length > 0 && (
        <section className="card overflow-hidden" aria-label="Évolution et prévision">
          <div className="panel-header flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
            <div>
              <h2 className="text-sm font-bold text-slate-950 sm:text-base">
                Évolution réelle &amp; prévision — {timeseries.metric_column}
              </h2>
              <p className="mt-0.5 text-xs text-slate-600">
                Valeurs observées, tendance linéaire
                {timeseries.forecast_meta
                  ? ` et projection sur les ${timeseries.forecast_meta.horizon} prochaines périodes`
                  : ""}
                .
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div
                role="tablist"
                aria-label="Granularité temporelle"
                className="no-print inline-flex rounded-xl border border-slate-300 bg-slate-100/90 p-0.5 text-xs font-semibold"
              >
                {(
                  [
                    { key: "day", label: "Jour" },
                    { key: "week", label: "Semaine" },
                    { key: "month", label: "Mois" },
                  ] as const
                ).map((g) => (
                  <button
                    key={g.key}
                    type="button"
                    role="tab"
                    disabled={loading}
                    aria-selected={currentGranularity === g.key}
                    onClick={() => emitOverviewChange({ granularity: g.key })}
                    className={`min-h-[36px] rounded-lg px-3 transition motion-reduce:transition-none ${
                      currentGranularity === g.key
                        ? "bg-[#2563EB] text-white shadow-2xs"
                        : "text-slate-700 hover:text-slate-950"
                    }`}
                  >
                    {g.label}
                  </button>
                ))}
              </div>
              {timeseries.change_point && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-orange-200 bg-orange-50 px-3 py-1 text-xs font-semibold text-[#C2410C]">
                  <AlertTriangle size={13} aria-hidden="true" />
                  Rupture autour du {timeseries.change_point.timestamp}
                </span>
              )}
            </div>
          </div>

          <div className="p-5 sm:p-6">
            <div className="h-[320px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={tsData}
                margin={{ top: 10, right: 16, left: 6, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                <XAxis
                  dataKey="date"
                  tick={{ fontSize: 11, fill: "#64748B" }}
                  tickLine={false}
                  minTickGap={26}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: "#64748B" }}
                  tickLine={false}
                  width={72}
                  tickFormatter={(v) => formatNumberFr(Number(v))}
                />
                <Tooltip
                  formatter={(value) => formatExactFr(Number(value))}
                  contentStyle={{
                    backgroundColor: "#FFFFFF",
                    borderColor: "#E2E8F0",
                    borderRadius: "12px",
                    fontSize: "12px",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "12px" }} />
                <Area
                  type="monotone"
                  dataKey="bandBase"
                  stackId="fc"
                  stroke="none"
                  fill="transparent"
                  legendType="none"
                  tooltipType="none"
                />
                <Area
                  type="monotone"
                  dataKey="bandSpread"
                  stackId="fc"
                  name="Fourchette de prévision"
                  stroke="none"
                  fill="#93C5FD"
                  fillOpacity={0.32}
                />
                <Line
                  type="monotone"
                  dataKey="observed"
                  name="Observé (réel)"
                  stroke="#1D4ED8"
                  strokeWidth={2.4}
                  dot={false}
                />
                <Line
                  type="monotone"
                  dataKey="fitted"
                  name="Tendance"
                  stroke="#D97706"
                  strokeWidth={1.8}
                  strokeDasharray="6 4"
                  dot={false}
                />
                <Line
                  type="monotone"
                  dataKey="forecast"
                  name="Prévision"
                  stroke="#059669"
                  strokeWidth={2.4}
                  strokeDasharray="4 3"
                  dot={{ r: 3, fill: "#059669" }}
                />
                <Line
                  type="monotone"
                  dataKey="anomalyPoint"
                  name="Anomalie"
                  stroke="none"
                  dot={{
                    r: 5,
                    fill: "#DC2626",
                    stroke: "#FFFFFF",
                    strokeWidth: 2,
                  }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          </div>
        </section>
      )}

      {/* Breakdown + Quality */}
      <div className="grid gap-5 xl:grid-cols-2">
        {breakdown && breakdown.items.length > 0 && (
          <section
            className="card overflow-hidden"
            aria-label="Répartition par catégorie"
          >
            <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <div>
                <h2 className="text-sm font-bold text-slate-950 sm:text-base">
                  Comparaison par {breakdown.group_column}
                </h2>
                <p className="mt-0.5 text-xs text-slate-600">
                  Cumul de {breakdown.metric_column} et part du total.
                </p>
              </div>
              {breakdown.significance && (
                <span
                  className={`rounded-full border px-2.5 py-1 text-[11px] font-bold ${
                    breakdown.significance.significant
                      ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                      : "border-slate-200 bg-slate-100 text-slate-600"
                  }`}
                >
                  {breakdown.significance.significant
                    ? "Écarts confirmés"
                    : "Écarts non significatifs"}
                </span>
              )}
            </div>

            <div className="p-5">
            <div className="h-[230px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={breakdown.items}
                  margin={{ top: 8, right: 16, left: 4, bottom: 4 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis
                    dataKey="group"
                    tick={{ fontSize: 12, fill: "#64748B" }}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fontSize: 11, fill: "#64748B" }}
                    tickLine={false}
                    width={70}
                    tickFormatter={(v) => formatNumberFr(Number(v))}
                  />
                  <Tooltip
                    formatter={(val) => formatExactFr(Number(val))}
                    contentStyle={{
                      backgroundColor: "#FFFFFF",
                      borderColor: "#E2E8F0",
                      borderRadius: "12px",
                      fontSize: "12px",
                    }}
                  />
                  <Bar
                    dataKey="total"
                    name={`Total ${breakdown.metric_column}`}
                    fill="#1D4ED8"
                    radius={[8, 8, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="mt-4 space-y-2 border-t border-slate-200/80 pt-3.5">
              {breakdown.items.slice(0, 5).map((row) => (
                <div
                  key={row.group}
                  className="flex items-center justify-between rounded-lg border border-slate-200/70 bg-slate-50/70 px-3 py-2 text-xs"
                >
                  <span className="font-semibold text-slate-900">
                    {row.group}
                  </span>
                  <span className="metric-value text-slate-600">
                    <strong className="text-slate-900">{formatNumberFr(row.total)}</strong> ({row.share_percent} %) · moy.{" "}
                    {formatNumberFr(row.mean)}
                  </span>
                </div>
              ))}
            </div>
            </div>
          </section>
        )}

        <div className="space-y-5">
          <section className="card overflow-hidden" aria-label="Santé des données">
            <div className="panel-header flex items-center justify-between px-5 py-3.5">
              <h2 className="flex items-center gap-2 text-sm font-bold text-slate-950 sm:text-base">
                <ShieldCheck
                  size={17}
                  className="text-[#2563EB]"
                  aria-hidden="true"
                />
                Santé du fichier
              </h2>
              <span
                className={`rounded-full border px-3 py-1 text-xs font-bold ${qualityTone}`}
              >
                {quality.score}/100 · {quality.status_label}
              </span>
            </div>

            <div className="p-5">
            <dl className="grid grid-cols-3 gap-3 text-center">
              <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                <dt className="text-[11px] font-semibold text-slate-600">
                  Complétude
                </dt>
                <dd className="metric-value mt-1.5 text-lg font-bold text-slate-950">
                  {quality.completeness_percent} %
                </dd>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                <dt className="text-[11px] font-semibold text-slate-600">
                  Doublons
                </dt>
                <dd className="metric-value mt-1.5 text-lg font-bold text-slate-950">
                  {quality.duplicate_rows}
                </dd>
                {quality.duplicate_column && quality.duplicate_rows > 0 && (
                  <span
                    title={`Identifiants dupliqués dans ${quality.duplicate_column}`}
                    className="mt-0.5 block truncate text-[10px] font-semibold text-[#C2410C]"
                  >
                    {quality.duplicate_column}
                  </span>
                )}
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                <dt className="text-[11px] font-semibold text-slate-600">
                  Aberrantes
                </dt>
                <dd className="metric-value mt-1.5 text-lg font-bold text-slate-950">
                  {quality.outlier_count}
                </dd>
              </div>
            </dl>

            {quality.missing_columns.length > 0 && (
              <div className="mt-3.5 flex flex-wrap gap-2 border-t border-slate-200/80 pt-3.5">
                {quality.missing_columns.slice(0, 4).map((mc) => (
                  <span
                    key={mc.column}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-700"
                  >
                    <span className="truncate font-semibold text-slate-900">{mc.column}</span>
                    <span className="text-slate-600">
                      {mc.missing_count.toLocaleString("fr-FR")} vides
                    </span>
                  </span>
                ))}
              </div>
            )}

            {(quality.duplicate_rows > 0 || quality.missing_cells > 0) &&
              onOpenCleaningInNotebook && (
                <button
                  type="button"
                  onClick={handleOpenCleaningNotebook}
                  className="no-print mt-4 inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-xl border border-[#2563EB]/30 bg-blue-50/70 px-3.5 text-xs font-bold text-[#1D4ED8] transition hover:border-[#2563EB] hover:bg-blue-100/70 motion-reduce:transition-none"
                >
                  <Code2 size={14} aria-hidden="true" />
                  <span>Corriger dans le Notebook</span>
                </button>
              )}
            </div>
          </section>

          {overview.suggested_questions.length > 0 && (
            <section className="card no-print overflow-hidden" aria-label="Questions rapides">
              <div className="panel-header px-5 py-3">
                <h2 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Poser une question à l&apos;Assistant
                </h2>
              </div>
              <div className="space-y-2 p-4">
                {overview.suggested_questions.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => onAskSuggested(q)}
                    className="min-h-[44px] w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-left text-xs font-medium text-slate-800 transition hover:border-[#2563EB] hover:bg-blue-50/60 hover:text-[#1D4ED8] motion-reduce:transition-none"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      </div>

      {/* Preview Table */}
      <section className="card overflow-hidden" aria-label="Aperçu du tableau">
        <div className="panel-header flex flex-wrap items-center justify-between gap-2 px-5 py-3">
          <h2 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-600">
            <Database size={14} className="text-slate-400" aria-hidden="true" />
            Aperçu ({preview.shown_rows} lignes sur{" "}
            {preview.total_rows.toLocaleString("fr-FR")})
          </h2>
          <div className="no-print flex items-center gap-2">
            {datasetId && (
              <button
                type="button"
                disabled={csvDownloading}
                onClick={() => void handleDownloadFilteredCsv()}
                aria-label="Télécharger les données au format CSV"
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200/90 bg-white px-3.5 text-xs font-semibold text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50/50 hover:text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
              >
                <Download size={14} aria-hidden="true" />
                <span>{hasActiveFilters ? "CSV filtré" : "CSV"}</span>
              </button>
            )}
            <button
              type="button"
              onClick={openFullscreenPreview}
              aria-label="Agrandir l'aperçu du tableau en plein écran"
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200/90 bg-white px-3.5 text-xs font-semibold text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
            >
              <Maximize2 size={14} aria-hidden="true" />
              <span>Plein écran</span>
            </button>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100 text-left text-xs">
            <thead className="bg-slate-50/80 text-slate-500">
              <tr>
                {preview.columns.map((col) => (
                  <th
                    key={col}
                    className="whitespace-nowrap px-4 py-3 font-semibold"
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {preview.rows.map((row, idx) => (
                <tr key={idx} className="hover:bg-slate-50/70">
                  {preview.columns.map((col) => (
                    <td
                      key={col}
                      className="whitespace-nowrap px-4 py-2.5 text-slate-700"
                    >
                      {row[col] === null || row[col] === undefined
                        ? "—"
                        : typeof row[col] === "number"
                          ? formatExactFr(row[col] as number)
                          : String(row[col])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Column Roles Manager Modal */}
      {showColumnManager && profile && onUpdateColumnRoles && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Gestion manuelle des types de colonnes"
          className="no-print fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 p-4 backdrop-blur-[1px]"
        >
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <h2 className="text-base font-bold text-slate-950">
                  Gestion manuelle des colonnes ({profile.columns.length})
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  Reclassez une colonne en mesure, date, catégorie ou ignorez-la de la Vue d&apos;ensemble.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowColumnManager(false)}
                aria-label="Fermer la gestion des colonnes"
                className="flex size-11 items-center justify-center rounded-xl text-slate-500 hover:bg-slate-100 hover:text-slate-900"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto divide-y divide-slate-100 px-5 py-2">
              {profile.columns.map((col) => (
                <div
                  key={col.name}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {col.name}
                    </p>
                    <p className="text-[11px] text-slate-500">
                      Type brut : <code className="font-mono-code">{col.dtype}</code> ·{" "}
                      {col.unique_count.toLocaleString("fr-FR")} valeurs uniques
                    </p>
                  </div>
                  <select
                    aria-label={`Rôle de la colonne ${col.name}`}
                    value={draftRoles[col.name] || col.role}
                    onChange={(e) =>
                      setDraftRoles((prev) => ({
                        ...prev,
                        [col.name]: e.target.value as
                          | "measure"
                          | "time"
                          | "dimension"
                          | "ignore",
                      }))
                    }
                    className="min-h-[44px] rounded-xl border border-slate-200 bg-slate-50/70 px-3 text-xs font-semibold text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                  >
                    <option value="measure">Mesure numérique</option>
                    <option value="time">Date / Temps</option>
                    <option value="dimension">Catégorie / Dimension</option>
                    <option value="ignore">Ignorer</option>
                  </select>
                </div>
              ))}
            </div>

            <div className="flex items-center justify-end gap-2.5 border-t border-slate-100 bg-slate-50/60 px-5 py-3.5">
              <button
                type="button"
                onClick={() => setShowColumnManager(false)}
                className="min-h-[44px] rounded-xl border border-slate-200 bg-white px-4 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Annuler
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={() => {
                  onUpdateColumnRoles(draftRoles);
                  setShowColumnManager(false);
                }}
                className="min-h-[44px] rounded-xl bg-[#1D4ED8] px-4 text-xs font-semibold text-white hover:bg-[#1E40AF] disabled:opacity-50"
              >
                Appliquer
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Fullscreen Preview Dialog */}
      {previewFullscreen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Aperçu plein écran du tableau de données"
          className="no-print fixed inset-0 z-50 flex flex-col bg-white"
        >
          {/* Sticky Modal Header */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/90 bg-white px-4 py-3 sm:px-6">
            <div className="flex min-w-0 items-center gap-2.5">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-[#1D4ED8]">
                <Database size={17} aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <h2 className="truncate text-sm font-bold text-slate-950">
                  {datasetName || "Aperçu des données"}
                  {resolvedActiveSheet ? ` · ${resolvedActiveSheet}` : ""}
                </h2>
                <p className="text-xs text-slate-600">
                  Lignes{" "}
                  {(activeFsPreview.total_rows === 0 ? 0 : fsOffset + 1).toLocaleString("fr-FR")}{" "}
                  à{" "}
                  {Math.min(
                    fsOffset + activeFsPreview.shown_rows,
                    activeFsPreview.total_rows
                  ).toLocaleString("fr-FR")}{" "}
                  sur {activeFsPreview.total_rows.toLocaleString("fr-FR")} ·{" "}
                  {activeFsPreview.columns.length} colonnes
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <div className="relative">
                <Search
                  size={14}
                  className="pointer-events-none absolute left-3 top-3.5 text-slate-400"
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={fsQuery}
                  onChange={(e) => setFsQuery(e.target.value)}
                  placeholder="Filtrer cette page..."
                  aria-label="Filtrer les lignes affichées"
                  className="min-h-[44px] w-[200px] rounded-xl border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-xs text-slate-900 placeholder:text-slate-500 focus:border-[#1D4ED8] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]/20 sm:w-[240px]"
                />
              </div>

              {fsTotalPages > 1 && (
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={fsLoading || fsOffset === 0}
                    onClick={() =>
                      void loadFullscreenPage(
                        Math.max(0, fsOffset - FULLSCREEN_PAGE_SIZE)
                      )
                    }
                    aria-label="Page précédente"
                    className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 transition hover:border-blue-300 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-40 motion-reduce:transition-none"
                  >
                    <ChevronLeft size={16} aria-hidden="true" />
                  </button>
                  <span className="min-w-[82px] text-center text-xs font-semibold text-slate-700">
                    Page {fsCurrentPage} / {fsTotalPages}
                  </span>
                  <button
                    type="button"
                    disabled={
                      fsLoading ||
                      fsOffset + FULLSCREEN_PAGE_SIZE >= activeFsPreview.total_rows
                    }
                    onClick={() =>
                      void loadFullscreenPage(fsOffset + FULLSCREEN_PAGE_SIZE)
                    }
                    aria-label="Page suivante"
                    className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 transition hover:border-blue-300 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-40 motion-reduce:transition-none"
                  >
                    <ChevronRight size={16} aria-hidden="true" />
                  </button>
                </div>
              )}

              <button
                type="button"
                onClick={() => setPreviewFullscreen(false)}
                aria-label="Fermer le mode plein écran"
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-slate-900 px-4 text-xs font-semibold text-white transition hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
              >
                <X size={15} aria-hidden="true" />
                <span>Fermer</span>
              </button>
            </div>
          </div>

          {/* Fullscreen Scrollable Data Grid */}
          <div className="relative min-h-0 flex-1 overflow-auto bg-white">
            {fsLoading && (
              <div className="sticky left-0 top-0 z-20 flex items-center justify-center gap-2 border-b border-blue-100 bg-blue-50/95 py-2 text-xs font-semibold text-[#1D4ED8]">
                <Loader2
                  size={14}
                  className="animate-spin motion-reduce:animate-none"
                  aria-hidden="true"
                />
                <span>Chargement des lignes...</span>
              </div>
            )}
            <table className="min-w-full border-separate border-spacing-0 text-left text-xs">
              <thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 shadow-[0_1px_0_0_#E2E8F0]">
                <tr>
                  <th className="whitespace-nowrap border-b border-slate-200 bg-slate-50 px-4 py-3 text-right font-semibold text-slate-500">
                    #
                  </th>
                  {activeFsPreview.columns.map((col) => (
                    <th
                      key={col}
                      className="whitespace-nowrap border-b border-slate-200 bg-slate-50 px-4 py-3 font-semibold text-slate-700"
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {filteredFsRows.length === 0 ? (
                  <tr>
                    <td
                      colSpan={activeFsPreview.columns.length + 1}
                      className="px-6 py-12 text-center text-sm text-slate-500"
                    >
                      Aucune ligne ne correspond à « {fsQuery} » sur cette page.
                    </td>
                  </tr>
                ) : (
                  filteredFsRows.map((row, idx) => (
                    <tr
                      key={idx}
                      className="transition-colors hover:bg-blue-50/35 motion-reduce:transition-none"
                    >
                      <td className="whitespace-nowrap border-b border-slate-100 px-4 py-2.5 text-right font-mono-code text-[11px] text-slate-400">
                        {(fsOffset + idx + 1).toLocaleString("fr-FR")}
                      </td>
                      {activeFsPreview.columns.map((col) => (
                        <td
                          key={col}
                          className="whitespace-nowrap border-b border-slate-100 px-4 py-2.5 text-slate-800"
                        >
                          {row[col] === null || row[col] === undefined
                            ? "—"
                            : typeof row[col] === "number"
                              ? formatExactFr(row[col] as number)
                              : String(row[col])}
                        </td>
                      ))}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
