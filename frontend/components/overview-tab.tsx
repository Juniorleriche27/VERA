"use client";

import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Database,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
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
import type { DatasetOverviewResponse } from "@/types/vera";

interface OverviewTabProps {
  overview: DatasetOverviewResponse;
  loading: boolean;
  onSelectColumns: (next: {
    metric_column?: string;
    time_column?: string;
    group_column?: string;
  }) => void;
  onAskSuggested: (question: string) => void;
}

export function OverviewTab({
  overview,
  loading,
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
    <div className="space-y-6">
      {/* Column Controls Bar */}
      <section
        aria-label="Réglages des colonnes analysées"
        className="card no-print flex flex-wrap items-end gap-4 p-4"
      >
        {available_columns.measures.length > 0 && (
          <div className="min-w-[170px] flex-1">
            <label
              htmlFor="ov-metric"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Indicateur principal
            </label>
            <select
              id="ov-metric"
              value={selected.metric_column || ""}
              disabled={loading}
              onChange={(e) =>
                onSelectColumns({
                  metric_column: e.target.value,
                  time_column: selected.time_column || undefined,
                  group_column: selected.group_column || undefined,
                })
              }
              className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-900"
            >
              {available_columns.measures.map((col) => (
                <option key={col} value={col}>
                  {col}
                </option>
              ))}
            </select>
          </div>
        )}

        {available_columns.times.length > 0 && (
          <div className="min-w-[150px] flex-1">
            <label
              htmlFor="ov-time"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Colonne de date
            </label>
            <select
              id="ov-time"
              value={selected.time_column || ""}
              disabled={loading}
              onChange={(e) =>
                onSelectColumns({
                  metric_column: selected.metric_column || undefined,
                  time_column: e.target.value,
                  group_column: selected.group_column || undefined,
                })
              }
              className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-900"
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
          <div className="min-w-[150px] flex-1">
            <label
              htmlFor="ov-group"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Segment / Catégorie
            </label>
            <select
              id="ov-group"
              value={selected.group_column || ""}
              disabled={loading}
              onChange={(e) =>
                onSelectColumns({
                  metric_column: selected.metric_column || undefined,
                  time_column: selected.time_column || undefined,
                  group_column: e.target.value,
                })
              }
              className="mt-1 min-h-[42px] w-full rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-900"
            >
              {available_columns.dimensions.map((col) => (
                <option key={col} value={col}>
                  {col}
                </option>
              ))}
            </select>
          </div>
        )}
      </section>

      {/* Instant Highlights */}
      {highlights_fr.length > 0 && (
        <section
          aria-label="Synthèse automatique"
          className="rounded-2xl border border-blue-200/70 bg-blue-50/50 p-5"
        >
          <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-[#1D4ED8]">
            <Activity size={14} aria-hidden="true" />
            <span>Synthèse automatique vérifiée</span>
          </div>
          <ul className="mt-3 grid gap-2 sm:grid-cols-2">
            {highlights_fr.map((item) => (
              <li
                key={item}
                className="flex items-start gap-2 text-sm font-medium text-slate-800"
              >
                <CheckCircle2
                  size={15}
                  className="mt-0.5 shrink-0 text-[#1D4ED8]"
                  aria-hidden="true"
                />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* KPI Cards */}
      {kpis.length > 0 && (
        <section aria-label="Indicateurs clés">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {kpis.slice(0, 4).map((kpi) => {
              const up = (kpi.change_percent ?? 0) > 0;
              const down = (kpi.change_percent ?? 0) < 0;
              return (
                <article key={kpi.column} className="card p-5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                      {kpi.column}
                    </span>
                    {kpi.change_percent !== null && (
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                          up
                            ? "bg-emerald-50 text-emerald-700"
                            : down
                              ? "bg-red-50 text-red-700"
                              : "bg-slate-100 text-slate-600"
                        }`}
                      >
                        {up && <TrendingUp size={12} aria-hidden="true" />}
                        {down && <TrendingDown size={12} aria-hidden="true" />}
                        {formatPercentFr(kpi.change_percent)}
                      </span>
                    )}
                  </div>
                  <p className="metric-value mt-2 text-2xl font-bold text-slate-950">
                    {formatNumberFr(kpi.sum)}
                  </p>
                  <p className="mt-1.5 text-xs text-slate-500">
                    Moy.{" "}
                    <span className="metric-value font-semibold text-slate-700">
                      {formatNumberFr(kpi.mean)}
                    </span>{" "}
                    · Méd.{" "}
                    <span className="metric-value font-semibold text-slate-700">
                      {formatNumberFr(kpi.median)}
                    </span>
                  </p>
                </article>
              );
            })}
          </div>
        </section>
      )}

      {/* Main Chart */}
      {timeseries && tsData.length > 0 && (
        <section className="card p-5 sm:p-6" aria-label="Évolution et prévision">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-slate-950">
                Évolution réelle & prévision — {timeseries.metric_column}
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Valeurs observées, tendance linéaire
                {timeseries.forecast_meta
                  ? ` et projection sur les ${timeseries.forecast_meta.horizon} prochaines périodes`
                  : ""}
                .
              </p>
            </div>
            {timeseries.change_point && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200/80 bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-800">
                <AlertTriangle size={13} aria-hidden="true" />
                Rupture autour du {timeseries.change_point.timestamp}
              </span>
            )}
          </div>

          <div className="h-[310px] w-full">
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
        </section>
      )}

      {/* Breakdown + Quality */}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        {breakdown && breakdown.items.length > 0 && (
          <section
            className="card p-5 sm:p-6"
            aria-label="Répartition par catégorie"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="text-base font-bold text-slate-950">
                  Comparaison par {breakdown.group_column}
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  Cumul de {breakdown.metric_column} et part du total.
                </p>
              </div>
              {breakdown.significance && (
                <span
                  className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${
                    breakdown.significance.significant
                      ? "bg-emerald-50 text-emerald-800"
                      : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {breakdown.significance.significant
                    ? "Écarts confirmés"
                    : "Écarts non significatifs"}
                </span>
              )}
            </div>

            <div className="mt-4 h-[220px] w-full">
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

            <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
              {breakdown.items.slice(0, 5).map((row) => (
                <div
                  key={row.group}
                  className="flex items-center justify-between text-xs"
                >
                  <span className="font-semibold text-slate-800">
                    {row.group}
                  </span>
                  <span className="metric-value text-slate-500">
                    {formatNumberFr(row.total)} ({row.share_percent} %) · moy.{" "}
                    {formatNumberFr(row.mean)}
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        <div className="space-y-5">
          <section className="card p-5" aria-label="Santé des données">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-950">
                <ShieldCheck
                  size={17}
                  className="text-[#1D4ED8]"
                  aria-hidden="true"
                />
                Santé du fichier
              </h2>
              <span
                className={`rounded-full border px-3 py-1 text-xs font-semibold ${qualityTone}`}
              >
                {quality.score}/100 · {quality.status_label}
              </span>
            </div>

            <dl className="mt-4 grid grid-cols-3 gap-3 text-center">
              <div className="rounded-xl bg-slate-50 p-3">
                <dt className="text-[11px] font-medium text-slate-500">
                  Complétude
                </dt>
                <dd className="metric-value mt-1 text-base font-bold text-slate-950">
                  {quality.completeness_percent} %
                </dd>
              </div>
              <div className="rounded-xl bg-slate-50 p-3">
                <dt className="text-[11px] font-medium text-slate-500">
                  Doublons
                </dt>
                <dd className="metric-value mt-1 text-base font-bold text-slate-950">
                  {quality.duplicate_rows}
                </dd>
              </div>
              <div className="rounded-xl bg-slate-50 p-3">
                <dt className="text-[11px] font-medium text-slate-500">
                  Aberrantes
                </dt>
                <dd className="metric-value mt-1 text-base font-bold text-slate-950">
                  {quality.outlier_count}
                </dd>
              </div>
            </dl>
          </section>

          {overview.suggested_questions.length > 0 && (
            <section className="card no-print p-5" aria-label="Questions rapides">
              <h2 className="text-sm font-bold text-slate-950">
                Poser une question à l&apos;Assistant
              </h2>
              <div className="mt-3 space-y-2">
                {overview.suggested_questions.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => onAskSuggested(q)}
                    className="min-h-[42px] w-full rounded-xl border border-slate-200/80 bg-slate-50/60 px-3.5 py-2.5 text-left text-xs font-medium text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8]"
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
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
          <h2 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-600">
            <Database size={14} className="text-slate-400" aria-hidden="true" />
            Aperçu ({preview.shown_rows} lignes sur{" "}
            {preview.total_rows.toLocaleString("fr-FR")})
          </h2>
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
    </div>
  );
}
