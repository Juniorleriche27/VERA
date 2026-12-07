"use client";

import { useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Fingerprint,
  Layers,
  Loader2,
  Play,
  Search,
  ShieldCheck,
  SlidersHorizontal,
} from "lucide-react";
import { VerifiedChart } from "@/components/verified-chart";
import type {
  DatasetProfile,
  StudioCatalogResponse,
  StudioRunResult,
  StudioToolDef,
} from "@/types/vera";

interface StudioTabProps {
  profile: DatasetProfile;
  dimensionValues?: Record<string, string[]>;
  catalog: StudioCatalogResponse | null;
  busy: boolean;
  error: string | null;
  result: StudioRunResult | null;
  onClearResult?: () => void;
  onRunTool: (
    tool: string,
    bindings: Record<string, unknown>,
    parameters: Record<string, unknown>
  ) => void;
}

export function StudioTab({
  profile,
  dimensionValues,
  catalog,
  busy,
  error,
  result,
  onClearResult,
  onRunTool,
}: StudioTabProps) {
  const featured = useMemo(() => catalog?.featured_tools || [], [catalog]);

  const [methodSearch, setMethodSearch] = useState("");
  const [selectedToolName, setSelectedToolName] = useState<string>("");
  const [showAllDirectory, setShowAllDirectory] = useState(false);
  const [resultView, setResultView] = useState<"summary" | "proof">("summary");
  const [bindingOverrides, setBindingOverrides] = useState<
    Record<string, Record<string, unknown>>
  >({});
  const [paramOverrides, setParamOverrides] = useState<
    Record<string, Record<string, number>>
  >({});

  const measures = useMemo(
    () => profile.columns.filter((c) => c.role === "measure").map((c) => c.name),
    [profile]
  );
  const times = useMemo(
    () => profile.columns.filter((c) => c.role === "time").map((c) => c.name),
    [profile]
  );
  const dimensions = useMemo(() => {
    const dimensionsClean = profile.columns
      .filter(
        (c) =>
          c.role === "dimension" &&
          !(c.unique_count > 100 && c.unique_count >= profile.row_count * 0.5)
      )
      .map((c) => c.name);
    return dimensionsClean.length > 0
      ? dimensionsClean
      : profile.columns.filter((c) => c.role === "dimension").map((c) => c.name);
  }, [profile]);

  // Group methods cleanly by family (no giant 2-row pill bar!)
  const groupedFeatured = useMemo(() => {
    const q = methodSearch.trim().toLowerCase();
    const filtered = q
      ? featured.filter(
          (t) =>
            t.label.toLowerCase().includes(q) ||
            t.summary.toLowerCase().includes(q) ||
            t.family_label.toLowerCase().includes(q) ||
            t.tool.toLowerCase().includes(q)
        )
      : featured;

    const groups = new Map<string, { label: string; items: StudioToolDef[] }>();
    for (const item of filtered) {
      const entry = groups.get(item.family) || {
        label: item.family_label,
        items: [],
      };
      entry.items.push(item);
      groups.set(item.family, entry);
    }
    return Array.from(groups.entries());
  }, [featured, methodSearch]);

  const selectedTool: StudioToolDef | undefined = useMemo(() => {
    return featured.find((t) => t.tool === selectedToolName) || featured[0];
  }, [featured, selectedToolName]);

  const defaultBindings = useMemo(() => {
    if (!selectedTool) return {} as Record<string, unknown>;
    const nextBindings: Record<string, unknown> = {};
    for (const inp of selectedTool.inputs) {
      if (inp.role === "measure") {
        nextBindings[inp.key] =
          inp.key === "y_column" && measures.length > 1
            ? measures[1]
            : measures[0] || "";
      } else if (inp.role === "measure_multi") {
        nextBindings[inp.key] = measures.slice(1, 3);
      } else if (inp.role === "time") {
        nextBindings[inp.key] = times[0] || "";
      } else if (inp.role === "dimension") {
        nextBindings[inp.key] = dimensions[0] || "";
      } else if (inp.role === "select") {
        nextBindings[inp.key] = inp.default || inp.options?.[0] || "sum";
      } else if (inp.role === "date_text") {
        const tCol = profile.columns.find((c) => c.role === "time");
        if (tCol?.min_timestamp && tCol?.max_timestamp) {
          const mid = new Date(
            (new Date(tCol.min_timestamp).getTime() +
              new Date(tCol.max_timestamp).getTime()) /
              2
          );
          nextBindings[inp.key] = mid.toISOString().slice(0, 10);
        } else {
          nextBindings[inp.key] = "";
        }
      } else if (inp.role === "text" && (inp.key === "group_a" || inp.key === "group_b")) {
        const gCol = String(nextBindings.grouping_column || dimensions[0] || "");
        const opts = dimensionValues?.[gCol] || [];
        nextBindings[inp.key] =
          inp.key === "group_a" ? opts[0] || "" : opts[1] || "";
      } else {
        nextBindings[inp.key] = "";
      }
    }
    return nextBindings;
  }, [selectedTool, measures, times, dimensions, profile.columns, dimensionValues]);

  const defaultParams = useMemo(() => {
    if (!selectedTool) return {} as Record<string, number>;
    const nextParams: Record<string, number> = {};
    for (const p of selectedTool.parameters) {
      nextParams[p.key] = p.default;
    }
    return nextParams;
  }, [selectedTool]);

  const toolKey = selectedTool?.tool || "";
  const bindings = useMemo(
    () => ({ ...defaultBindings, ...(bindingOverrides[toolKey] || {}) }),
    [defaultBindings, bindingOverrides, toolKey]
  );
  const params = useMemo(
    () => ({ ...defaultParams, ...(paramOverrides[toolKey] || {}) }),
    [defaultParams, paramOverrides, toolKey]
  );

  function updateBinding(key: string, value: unknown) {
    setBindingOverrides((prev) => ({
      ...prev,
      [toolKey]: { ...(prev[toolKey] || {}), [key]: value },
    }));
  }

  function updateParam(key: string, value: number) {
    setParamOverrides((prev) => ({
      ...prev,
      [toolKey]: { ...(prev[toolKey] || {}), [key]: value },
    }));
  }

  const filteredAllTools = useMemo(() => {
    const all = catalog?.all_engine_tools || [];
    const q = methodSearch.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (item) =>
        item.name.toLowerCase().includes(q) ||
        item.category.toLowerCase().includes(q) ||
        item.description.toLowerCase().includes(q)
    );
  }, [catalog, methodSearch]);

  if (!catalog) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-sm text-slate-500">
        Chargement du Studio d&apos;analyses...
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col lg:flex-row">
      {/* LEFT PANE: Independent scroll method catalog */}
      <aside
        aria-label="Catalogue des méthodes"
        className="no-print flex max-h-[38vh] w-full shrink-0 flex-col border-b border-slate-200/80 bg-white lg:max-h-none lg:h-full lg:w-[292px] lg:border-b-0 lg:border-r"
      >
        {/* Sticky search inside left pane */}
        <div className="shrink-0 border-b border-slate-100 p-3">
          <div className="relative">
            <Search
              size={14}
              className="pointer-events-none absolute left-3 top-3 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="search"
              value={methodSearch}
              onChange={(e) => setMethodSearch(e.target.value)}
              placeholder="Rechercher une méthode..."
              className="min-h-[38px] w-full rounded-xl border border-slate-200/90 bg-slate-50/70 pl-9 pr-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-[#1D4ED8] focus:bg-white"
            />
          </div>
        </div>

        {/* Independent scroll grouped methods */}
        <div className="flex-1 overflow-y-auto px-2.5 py-3">
          {groupedFeatured.length === 0 ? (
            <p className="px-2 py-4 text-center text-xs text-slate-400">
              Aucune méthode trouvée.
            </p>
          ) : (
            <div className="space-y-4">
              {groupedFeatured.map(([familyKey, group]) => (
                <div key={familyKey}>
                  <p className="px-2.5 pb-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    {group.label}
                  </p>
                  <div className="space-y-0.5">
                    {group.items.map((tool) => {
                      const active =
                        !showAllDirectory && selectedTool?.tool === tool.tool;
                      return (
                        <button
                          key={tool.tool}
                          type="button"
                          onClick={() => {
                            setShowAllDirectory(false);
                            if (selectedTool?.tool !== tool.tool) {
                              setSelectedToolName(tool.tool);
                              setResultView("summary");
                              onClearResult?.();
                            }
                          }}
                          className={`min-h-[46px] w-full rounded-xl px-2.5 py-2 text-left transition ${
                            active
                              ? "bg-blue-50/90 text-[#1D4ED8]"
                              : "text-slate-700 hover:bg-slate-50"
                          }`}
                        >
                          <span
                            className={`block text-[13px] font-semibold leading-snug ${
                              active ? "text-[#1D4ED8]" : "text-slate-900"
                            }`}
                          >
                            {tool.label}
                          </span>
                          <span className="mt-0.5 line-clamp-1 block text-[11px] text-slate-500">
                            {tool.summary}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer button: Browse all 102 tools */}
        <div className="shrink-0 border-t border-slate-100 p-2.5">
          <button
            type="button"
            onClick={() => setShowAllDirectory((v) => !v)}
            className={`flex min-h-[40px] w-full items-center justify-center gap-2 rounded-xl px-3 text-xs font-semibold transition ${
              showAllDirectory
                ? "bg-[#1D4ED8] text-white"
                : "border border-slate-200/80 bg-slate-50/70 text-slate-700 hover:bg-slate-100"
            }`}
          >
            <Layers size={14} aria-hidden="true" />
            <span>
              {showAllDirectory
                ? "Retour à l'analyse"
                : `Voir les ${catalog.total_engine_tools} méthodes`}
            </span>
          </button>
        </div>
      </aside>

      {/* RIGHT PANE: Compact config bar + Independent scroll results */}
      <div className="flex min-h-0 flex-1 flex-col bg-[#EEF2F7]">
        {showAllDirectory ? (
          <div className="flex-1 overflow-y-auto p-5 sm:p-6">
            <div className="mx-auto max-w-[1000px]">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <h2 className="text-lg font-bold text-slate-950">
                    Répertoire complet du moteur ({catalog.total_engine_tools} méthodes)
                  </h2>
                  <p className="text-xs text-slate-500">
                    Toutes les méthodes déterministes vérifiées embarquées dans VERA.
                  </p>
                </div>
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
                {filteredAllTools.map((item) => (
                  <div
                    key={item.name}
                    className="card p-3.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <code className="font-mono-code truncate text-[11px] font-bold text-slate-900">
                        {item.name}
                      </code>
                      <span className="shrink-0 rounded-md bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">
                        {item.category}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-[11px] leading-relaxed text-slate-500">
                      {item.description}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <>
            {/* Compact Top Config Bar (fixed inside right pane) */}
            {selectedTool && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setResultView("summary");
                  onRunTool(selectedTool.tool, bindings, params);
                }}
                className="no-print shrink-0 border-b border-slate-200/80 bg-white px-5 py-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <h2 className="text-base font-bold text-slate-950">
                      {selectedTool.label}
                    </h2>
                    <p className="text-xs text-slate-500">
                      {selectedTool.summary}
                    </p>
                  </div>
                </div>

                {/* Single-row inline controls + Run button */}
                <div className="mt-3.5 flex flex-wrap items-end gap-3">
                  {selectedTool.inputs.map((inp) => (
                    <div
                      key={inp.key}
                      className={
                        inp.role === "measure_multi"
                          ? "min-w-[220px] flex-1"
                          : "min-w-[150px] flex-1 sm:max-w-[220px]"
                      }
                    >
                      <label
                        htmlFor={`studio-${inp.key}`}
                        className="block text-[11px] font-semibold text-slate-500"
                      >
                        {inp.label}
                      </label>
                      {inp.role === "measure" ||
                      inp.role === "time" ||
                      inp.role === "dimension" ? (
                        <select
                          id={`studio-${inp.key}`}
                          value={String(bindings[inp.key] || "")}
                          onChange={(e) =>
                            updateBinding(inp.key, e.target.value)
                          }
                          className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 text-xs font-medium text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                        >
                          <option value="">Choisir...</option>
                          {(inp.role === "measure"
                            ? measures
                            : inp.role === "time"
                              ? times
                              : dimensions
                          ).map((col) => (
                            <option key={col} value={col}>
                              {col}
                            </option>
                          ))}
                        </select>
                      ) : inp.role === "measure_multi" ? (
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {measures.map((col) => {
                            const selectedList = Array.isArray(bindings[inp.key])
                              ? (bindings[inp.key] as string[])
                              : [];
                            const checked = selectedList.includes(col);
                            return (
                              <label
                                key={col}
                                className={`inline-flex min-h-[34px] cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition ${
                                  checked
                                    ? "border-blue-300 bg-blue-50 text-[#1D4ED8]"
                                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => {
                                    const next = checked
                                      ? selectedList.filter((x) => x !== col)
                                      : [...selectedList, col];
                                    updateBinding(inp.key, next);
                                  }}
                                />
                                <span>{col}</span>
                              </label>
                            );
                          })}
                        </div>
                      ) : inp.role === "select" ? (
                        <select
                          id={`studio-${inp.key}`}
                          value={String(bindings[inp.key] || inp.default || "sum")}
                          onChange={(e) =>
                            updateBinding(inp.key, e.target.value)
                          }
                          className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 text-xs font-medium text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                        >
                          {(inp.options || []).map((opt) => (
                            <option key={opt} value={opt}>
                              {opt === "sum"
                                ? "Somme"
                                : opt === "mean"
                                  ? "Moyenne"
                                  : opt}
                            </option>
                          ))}
                        </select>
                        ) : (inp.key === "group_a" || inp.key === "group_b") &&
                          (dimensionValues?.[String(bindings.grouping_column || "")]?.length || 0) >= 2 ? (
                          <select
                            id={`studio-${inp.key}`}
                            value={String(bindings[inp.key] || "")}
                            onChange={(e) =>
                              updateBinding(inp.key, e.target.value)
                            }
                            className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 text-xs font-medium text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                          >
                            {(dimensionValues?.[String(bindings.grouping_column || "")] || []).map(
                              (opt) => (
                                <option key={opt} value={opt}>
                                  {opt}
                                </option>
                              )
                            )}
                          </select>
                        ) : (
                        <input
                          id={`studio-${inp.key}`}
                          type="text"
                          value={String(bindings[inp.key] || "")}
                          onChange={(e) =>
                            updateBinding(inp.key, e.target.value)
                          }
                          placeholder={
                            inp.role === "date_text" ? "AAAA-MM-JJ" : ""
                          }
                          className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 text-xs font-medium text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                        />
                      )}
                    </div>
                  ))}

                  {selectedTool.parameters.map((p) => (
                    <div key={p.key} className="w-[130px]">
                      <label
                        htmlFor={`param-${p.key}`}
                        className="block text-[11px] font-semibold text-slate-500"
                      >
                        {p.label}
                      </label>
                      <input
                        id={`param-${p.key}`}
                        type="number"
                        min={p.min}
                        max={p.max}
                        value={params[p.key] ?? p.default}
                        onChange={(e) =>
                          updateParam(p.key, Number(e.target.value))
                        }
                        className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 text-xs font-medium text-slate-900 focus:border-[#1D4ED8] focus:bg-white"
                      />
                    </div>
                  ))}

                  <button
                    type="submit"
                    disabled={busy}
                    className="ml-auto inline-flex min-h-[40px] shrink-0 items-center gap-2 rounded-xl bg-[#1D4ED8] px-4 text-xs font-semibold text-white shadow-xs transition hover:bg-[#1E40AF] disabled:opacity-50"
                  >
                    {busy ? (
                      <>
                        <Loader2
                          size={14}
                          className="animate-spin"
                          aria-hidden="true"
                        />
                        <span>Calcul...</span>
                      </>
                    ) : (
                      <>
                        <Play size={13} aria-hidden="true" />
                        <span>Lancer</span>
                      </>
                    )}
                  </button>
                </div>
              </form>
            )}

            {/* Independently Scrollable Results Canvas */}
            <div className="flex-1 overflow-y-auto p-5 sm:p-6">
              <div className="mx-auto max-w-[980px] space-y-5">
                {error && (
                  <div
                    role="alert"
                    className="flex items-start gap-3 rounded-2xl border border-red-200/80 bg-red-50/80 px-4 py-3.5 text-sm text-red-800"
                  >
                    <AlertCircle
                      size={17}
                      className="mt-0.5 shrink-0"
                      aria-hidden="true"
                    />
                    <span>{error}</span>
                  </div>
                )}

                {!result && !error && !busy && (
                  <div className="flex min-h-[260px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/70 p-8 text-center">
                    <SlidersHorizontal
                      size={24}
                      className="text-slate-300"
                      aria-hidden="true"
                    />
                    <p className="mt-3 text-sm font-semibold text-slate-700">
                      Prêt à lancer l&apos;analyse
                    </p>
                    <p className="mt-1 max-w-md text-xs text-slate-500">
                      Choisissez une méthode à gauche, ajustez vos colonnes dans la
                      barre supérieure puis cliquez sur <strong>Lancer</strong>.
                    </p>
                  </div>
                )}

                {result && (
                  <>
                    {/* Compact Result Header + View Toggle */}
                    <section className="card p-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
                          <ShieldCheck size={14} aria-hidden="true" />
                          <span>Calcul vérifié</span>
                        </span>

                        <div
                          className="no-print inline-flex rounded-xl border border-slate-200/90 bg-slate-50 p-0.5 text-xs font-semibold"
                          role="tablist"
                        >
                          <button
                            type="button"
                            role="tab"
                            aria-selected={resultView === "summary"}
                            onClick={() => setResultView("summary")}
                            className={`min-h-[34px] rounded-lg px-3 transition ${
                              resultView === "summary"
                                ? "bg-white text-slate-900 shadow-2xs"
                                : "text-slate-500 hover:text-slate-800"
                            }`}
                          >
                            Synthèse & Graphique
                          </button>
                          <button
                            type="button"
                            role="tab"
                            aria-selected={resultView === "proof"}
                            onClick={() => setResultView("proof")}
                            className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-lg px-3 transition ${
                              resultView === "proof"
                                ? "bg-white text-slate-900 shadow-2xs"
                                : "text-slate-500 hover:text-slate-800"
                            }`}
                          >
                            <Fingerprint size={13} aria-hidden="true" />
                            <span>Preuve mathématique</span>
                          </button>
                        </div>
                      </div>

                      <h3 className="mt-3 text-lg font-bold tracking-tight text-slate-950">
                        {result.headline_fr}
                      </h3>

                      {resultView === "summary" ? (
                        <ul className="mt-3 space-y-1.5">
                          {result.findings_fr.map((line) => (
                            <li
                              key={line}
                              className="flex items-start gap-2 text-sm text-slate-700"
                            >
                              <CheckCircle2
                                size={15}
                                className="mt-0.5 shrink-0 text-[#1D4ED8]"
                                aria-hidden="true"
                              />
                              <span>{line}</span>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <div className="mt-4 space-y-3 border-t border-slate-100 pt-4 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-slate-600">
                            <span>
                              Méthode :{" "}
                              <code className="font-mono-code font-semibold text-slate-900">
                                {result.tool}
                              </code>
                            </span>
                            <span className="font-mono-code text-[11px] text-slate-500">
                              SHA-256 : {result.trace_hash}
                            </span>
                          </div>
                          <pre className="max-h-[380px] overflow-auto rounded-xl bg-slate-50 p-3.5 font-mono-code text-[11px] text-slate-800">
                            {JSON.stringify(result.raw_result, null, 2)}
                          </pre>
                        </div>
                      )}
                    </section>

                    {resultView === "summary" && result.chart && (
                      <VerifiedChart spec={result.chart} />
                    )}
                  </>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
