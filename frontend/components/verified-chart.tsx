"use client";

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
import { formatExactFr } from "@/lib/format-fr";
import type { VisualizationSpec } from "@/types/vera";

const SERIES_COLORS: Record<string, string> = {
  observed: "#1E40AF",
  fitted: "#D97706",
  counterfactual: "#059669",
  mean: "#1E40AF",
  median: "#059669",
  variance: "#D97706",
  anomaly: "#DC2626",
};

function localizeTitleFr(title: string): string {
  const map: Record<string, string> = {
    "Verified sales trend": "Tendance linéaire vérifiée",
    "Verified mean shift": "Rupture de moyenne vérifiée",
    "Verified variance shift": "Changement de variabilité vérifié",
    "Verified group means": "Comparaison des moyennes par groupe",
    "Verified group medians": "Comparaison des médianes par groupe",
    "Verified campaign impact": "Impact estimé de l'action",
  };
  return map[title] || title;
}

function localizeDescFr(desc: string): string {
  if (desc.startsWith("Fitted values from the verified linear-trend")) {
    return "Droite de tendance issue de l'analyse vérifiée.";
  }
  if (desc.startsWith("Verified mean before and after")) {
    return "Moyenne observée avant et après la rupture détectée.";
  }
  if (desc.startsWith("Verified variance before and after")) {
    return "Variabilité observée avant et après le changement détecté.";
  }
  if (desc.startsWith("Group means derived only")) {
    return "Moyennes vérifiées par catégorie (test ANOVA).";
  }
  if (desc.startsWith("Group medians from the verified")) {
    return "Médianes vérifiées par catégorie (test de Kruskal-Wallis).";
  }
  if (desc.startsWith("Observed post-intervention values")) {
    return "Comparaison entre le réalisé et le scénario sans action.";
  }
  return desc;
}

function localizeLabelFr(label: string): string {
  const map: Record<string, string> = {
    "Verified fitted trend": "Tendance vérifiée",
    "Observed post-intervention": "Réalisé",
    "Model counterfactual": "Scénario sans action",
    "Counterfactual credible interval": "Fourchette crédible",
    Mean: "Moyenne",
    Median: "Médiane",
    Variance: "Variance",
  };
  return map[label] || label;
}

function localizeFooterFr(footer: string): string {
  const toolMap: Record<string, string> = {
    one_way_anova: "ANOVA à un facteur",
    kruskal_wallis_test: "Test de Kruskal-Wallis",
    mann_whitney_u_test: "Test de Mann-Whitney",
    linear_trend_analysis: "Tendance linéaire",
    mean_shift_change_point: "Rupture de moyenne",
    variance_shift_change_point: "Changement de variabilité",
    bayesian_structural_causal_impact: "Impact causal bayésien",
    rolling_mad_anomalies: "Anomalies temporelles (MAD)",
    descriptive_statistics: "Statistiques descriptives",
    pearson_correlation: "Corrélation de Pearson",
    spearman_correlation: "Corrélation de Spearman",
  };
  let localized = footer.replace(/^Verified evidence\b/i, "Preuve vérifiée");
  for (const [key, label] of Object.entries(toolMap)) {
    localized = localized.replace(new RegExp(`\\b${key}\\b`, "g"), label);
  }
  return localized;
}

export function VerifiedChart({ spec }: { spec: VisualizationSpec }) {
  const band = spec.bands?.[0];
  const visibleSeries = spec.series.filter(
    (s) => s.role !== "interval_lower" && s.role !== "interval_upper"
  );

  const chartData = spec.data.map((row) => {
    const localized: Record<string, string | number | null> = { ...row };
    if (localized.segment === "Before shift") localized.segment = "Avant";
    if (localized.segment === "After shift") localized.segment = "Après";
    if (band) {
      const low = Number(row[band.lowerKey]);
      const high = Number(row[band.upperKey]);
      if (Number.isFinite(low) && Number.isFinite(high)) {
        return { ...localized, __bandBase: low, __bandSpread: Math.max(0, high - low) };
      }
    }
    return localized;
  });

  return (
    <article className="card p-5">
      <div className="mb-4">
        <h3 className="text-base font-bold text-slate-950">
          {localizeTitleFr(spec.meta.title)}
        </h3>
        <p className="mt-0.5 text-xs text-slate-500">
          {localizeDescFr(spec.meta.description)}
        </p>
      </div>

      <div className="h-[290px] w-full">
        <ResponsiveContainer width="100%" height="100%">
          {spec.chartType === "bar" ? (
            <BarChart
              data={chartData}
              margin={{ top: 8, right: 16, left: 4, bottom: 8 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
              <XAxis
                dataKey={spec.xKey}
                tick={{ fontSize: 12, fill: "#475569" }}
                tickLine={false}
              />
              <YAxis
                tick={{ fontSize: 12, fill: "#475569" }}
                tickLine={false}
                width={68}
                tickFormatter={(v) => formatExactFr(Number(v))}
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
              <Legend wrapperStyle={{ fontSize: "12px" }} />
              {visibleSeries.map((s, idx) => (
                <Bar
                  key={s.dataKey}
                  dataKey={s.dataKey}
                  name={localizeLabelFr(s.label)}
                  fill={
                    SERIES_COLORS[s.role || ""] ||
                    (idx === 0 ? "#1E40AF" : "#059669")
                  }
                  radius={[8, 8, 0, 0]}
                />
              ))}
            </BarChart>
          ) : (
            <ComposedChart
              data={chartData}
              margin={{ top: 8, right: 16, left: 4, bottom: 8 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
              <XAxis
                dataKey={spec.xKey}
                tick={{ fontSize: 11, fill: "#475569" }}
                tickLine={false}
                minTickGap={24}
              />
              <YAxis
                tick={{ fontSize: 12, fill: "#475569" }}
                tickLine={false}
                width={70}
                tickFormatter={(v) => formatExactFr(Number(v))}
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
              <Legend wrapperStyle={{ fontSize: "12px" }} />
              {band && (
                <>
                  <Area
                    type="monotone"
                    dataKey="__bandBase"
                    stackId="ci"
                    stroke="none"
                    fill="transparent"
                    legendType="none"
                    tooltipType="none"
                  />
                  <Area
                    type="monotone"
                    dataKey="__bandSpread"
                    stackId="ci"
                    name={localizeLabelFr(band.label)}
                    stroke="none"
                    fill="#93C5FD"
                    fillOpacity={0.35}
                  />
                </>
              )}
              {visibleSeries.map((s, idx) => (
                <Line
                  key={s.dataKey}
                  type="monotone"
                  dataKey={s.dataKey}
                  name={localizeLabelFr(s.label)}
                  stroke={
                    SERIES_COLORS[s.role || ""] ||
                    (idx === 0 ? "#1E40AF" : "#059669")
                  }
                  strokeWidth={s.role === "fitted" ? 2 : 2.5}
                  strokeDasharray={s.role === "fitted" ? "6 4" : undefined}
                  dot={s.role === "anomaly" ? { r: 5, fill: "#DC2626" } : false}
                  connectNulls={s.role !== "anomaly"}
                />
              ))}
            </ComposedChart>
          )}
        </ResponsiveContainer>
      </div>

      <p className="mt-3 border-t border-slate-100 pt-2.5 font-mono-code text-[11px] text-slate-500">
        {localizeFooterFr(spec.meta.footer)}
      </p>
    </article>
  );
}
