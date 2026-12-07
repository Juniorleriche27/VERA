"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Clock,
  Code2,
  Database,
  Download,
  FileCode2,
  FileText,
  Loader2,
  Pencil,
  Play,
  PlayCircle,
  Plus,
  RotateCcw,
  Square,
  Terminal,
  Trash2,
} from "lucide-react";
import { formatExactFr } from "@/lib/format-fr";
import {
  buildExportFilename,
  exportToJupyterIpynb,
  exportToPythonScript,
  triggerFileDownload,
  type NotebookCell,
  type NotebookCellLanguage,
} from "@/lib/notebook-export";
import {
  PyodideKernelClient,
  type KernelDatasetInfo,
} from "@/lib/pyodide-runtime";
import { readableError, veraApi } from "@/lib/vera-api";
import type { DatasetOverviewResponse, DatasetUploadResponse } from "@/types/vera";

interface NotebookTabProps {
  dataset: DatasetUploadResponse;
  overview: DatasetOverviewResponse;
  pendingSnippet?: { id: string; code: string } | null;
  onConsumeSnippet?: () => void;
}

function renderInlineMarkdown(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-slate-950">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={i}
          className="font-mono-code rounded bg-slate-100 px-1.5 py-0.5 text-[12px] text-[#1D4ED8]"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

function MarkdownCellPreview({ source }: { source: string }) {
  const lines = (source || "").split("\n");
  return (
    <div className="space-y-1.5 px-4 py-3.5 text-sm leading-relaxed text-slate-700">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={idx} className="h-1.5" />;
        if (trimmed.startsWith("### ")) {
          return (
            <h3 key={idx} className="text-sm font-bold text-slate-900">
              {renderInlineMarkdown(trimmed.slice(4))}
            </h3>
          );
        }
        if (trimmed.startsWith("## ")) {
          return (
            <h2 key={idx} className="text-base font-bold text-slate-950">
              {renderInlineMarkdown(trimmed.slice(3))}
            </h2>
          );
        }
        if (trimmed.startsWith("# ")) {
          return (
            <h1 key={idx} className="text-lg font-bold tracking-tight text-slate-950">
              {renderInlineMarkdown(trimmed.slice(2))}
            </h1>
          );
        }
        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          return (
            <p key={idx} className="pl-3">
              • {renderInlineMarkdown(trimmed.slice(2))}
            </p>
          );
        }
        return <p key={idx}>{renderInlineMarkdown(line)}</p>;
      })}
    </div>
  );
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toLocaleString("fr-FR", { maximumFractionDigits: 2 })} s`;
}

function makeCellId(): string {
  return `cell-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

function buildStarterCells(
  dataset: DatasetUploadResponse,
  overview: DatasetOverviewResponse
): NotebookCell[] {
  const metric = overview.selected.metric_column || overview.available_columns.measures[0] || "";
  const group = overview.selected.group_column || overview.available_columns.dimensions[0] || "";
  const timeCol = overview.selected.time_column || overview.available_columns.times[0] || "";

  const pyExplore = [
    `# Le DataFrame 'df' est déjà chargé en mémoire (${dataset.profile.row_count.toLocaleString("fr-FR")} lignes × ${dataset.profile.column_count} colonnes)`,
    `print("Dimensions :", df.shape)`,
    `print("Valeurs manquantes par colonne :")`,
    `print(df.isna().sum()[df.isna().sum() > 0])`,
    `df.head(8)`,
  ].join("\n");

  const pyChart =
    metric && group
      ? [
          `# Graphique rapide : ${metric} par ${group}`,
          `resume = df.groupby(${JSON.stringify(group)})[${JSON.stringify(metric)}].sum().sort_values(ascending=False).head(8)`,
          ``,
          `fig, ax = plt.subplots(figsize=(8.5, 4.2))`,
          `resume.plot(kind="bar", ax=ax, color="#1D4ED8", edgecolor="none")`,
          `ax.set_title(${JSON.stringify(`${metric} par ${group}`)})`,
          `ax.set_ylabel(${JSON.stringify(metric)})`,
          `ax.grid(axis="y", linestyle="--", alpha=0.35)`,
          `plt.xticks(rotation=25, ha="right")`,
          `plt.tight_layout()`,
          `plt.show()`,
        ].join("\n")
      : [
          `# Statistiques descriptives complètes`,
          `df.describe(include="all").T`,
        ].join("\n");

  const sqlStarter =
    metric && group
      ? [
          `-- La table SQL 'data' contient l'ensemble du jeu de données actif.`,
          `-- Le résultat est automatiquement stocké dans la variable Python 'df_sql'.`,
          `SELECT`,
          `  "${group}" AS segment,`,
          `  COUNT(*) AS nb_lignes,`,
          `  ROUND(SUM("${metric}"), 2) AS total_metric,`,
          `  ROUND(AVG("${metric}"), 2) AS moyenne_metric`,
          `FROM data`,
          `GROUP BY "${group}"`,
          `ORDER BY total_metric DESC`,
          `LIMIT 15;`,
        ].join("\n")
      : `SELECT * FROM data LIMIT 20;`;

  const cells: NotebookCell[] = [
    {
      id: makeCellId(),
      language: "markdown",
      code: `# Notebook d'analyse — ${dataset.filename}${dataset.sheet_name ? ` (${dataset.sheet_name})` : ""}\n\nUtilisez ce carnet pour écrire vos scripts **Python** (\`pandas\`, \`numpy\`, \`matplotlib\`, \`scipy\`, \`scikit-learn\`) et vos requêtes **SQL** sur la table \`data\`. Raccourci : **Shift + Entrée** pour exécuter une cellule.`,
      executionCount: null,
      output: null,
    },
    {
      id: makeCellId(),
      language: "python",
      code: pyExplore,
      executionCount: null,
      output: null,
    },
    {
      id: makeCellId(),
      language: "python",
      code: pyChart,
      executionCount: null,
      output: null,
    },
    {
      id: makeCellId(),
      language: "sql",
      code: sqlStarter,
      executionCount: null,
      output: null,
    },
  ];

  if (timeCol && metric) {
    cells.push({
      id: makeCellId(),
      language: "python",
      code: [
        `# Évolution mensuelle de ${metric}`,
        `mensuel = df.dropna(subset=[${JSON.stringify(timeCol)}]).set_index(${JSON.stringify(timeCol)})[${JSON.stringify(metric)}].resample("ME").sum()`,
        `fig, ax = plt.subplots(figsize=(8.5, 3.8))`,
        `mensuel.plot(ax=ax, color="#059669", marker="o", linewidth=2)`,
        `ax.set_title(${JSON.stringify(`Évolution mensuelle — ${metric}`)})`,
        `ax.grid(True, linestyle="--", alpha=0.35)`,
        `plt.tight_layout()`,
        `plt.show()`,
      ].join("\n"),
      executionCount: null,
      output: null,
    });
  }

  return cells;
}

export function NotebookTab({
  dataset,
  overview,
  pendingSnippet,
  onConsumeSnippet,
}: NotebookTabProps) {
  const storageKey = `vera_nb_v1_${dataset.dataset_id}_${dataset.sheet_name || "default"}`;

  const [cells, setCells] = useState<NotebookCell[]>(() => {
    const base: NotebookCell[] = (() => {
      if (typeof window !== "undefined") {
        try {
          const saved = window.localStorage.getItem(storageKey);
          if (saved) {
            const parsed = JSON.parse(saved) as {
              id: string;
              language: NotebookCellLanguage;
              code: string;
            }[];
            if (Array.isArray(parsed) && parsed.length > 0) {
              return parsed.map((c) => ({
                id: c.id || makeCellId(),
                language: c.language || "python",
                code: c.code || "",
                executionCount: null,
                output: null,
              }));
            }
          }
        } catch {
          // ignore storage errors
        }
      }
      return buildStarterCells(dataset, overview);
    })();
    if (pendingSnippet?.code) {
      return [
        ...base,
        {
          id: makeCellId(),
          language: "python",
          code: pendingSnippet.code,
          executionCount: null,
          output: null,
        },
      ];
    }
    return base;
  });

  const [activeCellId, setActiveCellId] = useState<string | null>(null);
  const [editingMarkdownId, setEditingMarkdownId] = useState<string | null>(null);
  const textareaMapRef = useRef<Record<string, HTMLTextAreaElement | null>>({});

  useEffect(() => {
    if (pendingSnippet?.code) {
      onConsumeSnippet?.();
    }
  }, [pendingSnippet, onConsumeSnippet]);

  const [kernelState, setKernelState] = useState<
    "idle" | "loading" | "ready" | "running" | "error"
  >("loading");
  const [kernelMessage, setKernelMessage] = useState(
    "Initialisation du noyau Python (WebAssembly)..."
  );
  const [kernelDataset, setKernelDataset] = useState<KernelDatasetInfo | null>(
    null
  );
  const [execCounter, setExecCounter] = useState(1);

  const kernelRef = useRef<PyodideKernelClient | null>(null);
  const execCounterRef = useRef(1);

  // Persist cell source code cleanly per dataset/sheet
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const compact = cells.map(({ id, language, code }) => ({
        id,
        language,
        code,
      }));
      window.localStorage.setItem(storageKey, JSON.stringify(compact));
    } catch {
      // ignore quota errors
    }
  }, [cells, storageKey]);

  const bootstrapKernel = useCallback(async () => {
    setKernelState("loading");
    setKernelMessage("Démarrage du noyau Python isolé (WebAssembly)...");
    if (!kernelRef.current) {
      kernelRef.current = new PyodideKernelClient((msg) => {
        setKernelMessage(msg);
      });
    }
    try {
      await kernelRef.current.init();
      setKernelMessage("Chargement du jeu de données dans 'df' et la table SQL 'data'...");
      const csvText = await veraApi.getDatasetCsv(dataset.dataset_id);
      const timeColumns = dataset.profile.columns
        .filter((c) => c.role === "time")
        .map((c) => c.name);
      const info = await kernelRef.current.loadCsv(csvText, timeColumns);
      setKernelDataset(info);
      setKernelState("ready");
      setKernelMessage("Noyau Python & SQL prêt (100 % isolé dans le navigateur)");
    } catch (err) {
      setKernelState("error");
      setKernelMessage(readableError(err));
    }
  }, [dataset.dataset_id, dataset.profile.columns]);

  useEffect(() => {
    let active = true;
    const client =
      kernelRef.current ??
      new PyodideKernelClient((msg) => {
        if (active) setKernelMessage(msg);
      });
    kernelRef.current = client;

    const timeColumns = dataset.profile.columns
      .filter((c) => c.role === "time")
      .map((c) => c.name);

    void client
      .init()
      .then(() => {
        if (!active) return null;
        setKernelMessage(
          "Chargement du jeu de données dans 'df' et la table SQL 'data'..."
        );
        return veraApi.getDatasetCsv(dataset.dataset_id);
      })
      .then((csvText) => {
        if (!active || csvText === null) return null;
        return client.loadCsv(csvText, timeColumns);
      })
      .then((info) => {
        if (!active || !info) return;
        setKernelDataset(info);
        setKernelState("ready");
        setKernelMessage("Noyau Python & SQL prêt (100 % isolé dans le navigateur)");
      })
      .catch((err: unknown) => {
        if (!active) return;
        setKernelState("error");
        setKernelMessage(readableError(err));
      });

    return () => {
      active = false;
    };
  }, [dataset.dataset_id, dataset.profile.columns]);

  useEffect(() => {
    return () => {
      kernelRef.current?.dispose();
      kernelRef.current = null;
    };
  }, []);

  const runSingleCell = useCallback(
    async (cellId: string, overrideCode?: string, overrideLang?: NotebookCellLanguage) => {
      const target = cells.find((c) => c.id === cellId);
      const lang = overrideLang ?? target?.language;
      const code = overrideCode ?? target?.code ?? "";
      if (!lang || lang === "markdown") return;

      if (!kernelRef.current || kernelState === "loading" || kernelState === "error") {
        await bootstrapKernel();
      }
      if (!kernelRef.current) {
        setKernelState("error");
        return;
      }

      setKernelState("running");
      setCells((prev) =>
        prev.map((c) => (c.id === cellId ? { ...c, running: true } : c))
      );

      try {
        const result = await kernelRef.current.runCell(lang, code);
        const count = execCounterRef.current;
        execCounterRef.current += 1;
        setExecCounter(execCounterRef.current);
        setCells((prev) =>
          prev.map((c) =>
            c.id === cellId
              ? { ...c, running: false, executionCount: count, output: result }
              : c
          )
        );
        setKernelState("ready");
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        setCells((prev) =>
          prev.map((c) =>
            c.id === cellId
              ? {
                  ...c,
                  running: false,
                  output: {
                    stdout: "",
                    stderr: "",
                    result_text: null,
                    table: null,
                    images: [],
                    error: message,
                    durationMs: 0,
                  },
                }
              : c
          )
        );
        setKernelState("ready");
      }
    },
    [cells, kernelState, bootstrapKernel]
  );

  async function runAllCells() {
    for (const cell of cells) {
      if (cell.language === "markdown") continue;
      await runSingleCell(cell.id, cell.code, cell.language);
    }
  }

  function handleInterruptKernel() {
    kernelRef.current?.dispose();
    kernelRef.current = null;
    setCells((prev) => prev.map((c) => ({ ...c, running: false })));
    void bootstrapKernel();
  }

  async function handleResetKernel() {
    if (!kernelRef.current) {
      await bootstrapKernel();
      return;
    }
    setKernelState("loading");
    setKernelMessage("Réinitialisation des variables...");
    try {
      await kernelRef.current.reset();
      execCounterRef.current = 1;
      setExecCounter(1);
      setCells((prev) =>
        prev.map((c) => ({ ...c, executionCount: null, output: null }))
      );
      setKernelState("ready");
      setKernelMessage("Noyau réinitialisé (df et table SQL data intacts)");
    } catch (err) {
      setKernelState("error");
      setKernelMessage(readableError(err));
    }
  }

  function addCell(language: NotebookCellLanguage, afterId?: string, code = "") {
    const next: NotebookCell = {
      id: makeCellId(),
      language,
      code,
      executionCount: null,
      output: null,
    };
    setCells((prev) => {
      if (!afterId) return [...prev, next];
      const idx = prev.findIndex((c) => c.id === afterId);
      if (idx === -1) return [...prev, next];
      return [...prev.slice(0, idx + 1), next, ...prev.slice(idx + 1)];
    });
  }

  function updateCellCode(cellId: string, code: string) {
    setCells((prev) => prev.map((c) => (c.id === cellId ? { ...c, code } : c)));
  }

  function updateCellLanguage(cellId: string, language: NotebookCellLanguage) {
    setCells((prev) =>
      prev.map((c) =>
        c.id === cellId ? { ...c, language, output: null, executionCount: null } : c
      )
    );
  }

  function moveCell(cellId: string, delta: -1 | 1) {
    setCells((prev) => {
      const idx = prev.findIndex((c) => c.id === cellId);
      const nextIdx = idx + delta;
      if (idx === -1 || nextIdx < 0 || nextIdx >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(idx, 1);
      copy.splice(nextIdx, 0, item);
      return copy;
    });
  }

  function deleteCell(cellId: string) {
    setCells((prev) => (prev.length > 1 ? prev.filter((c) => c.id !== cellId) : prev));
  }

  function insertColumnIntoActiveCell(colName: string) {
    const targetCell =
      cells.find((c) => c.id === activeCellId && c.language !== "markdown") ||
      cells.find((c) => c.language !== "markdown");
    if (!targetCell) return;
    const token =
      targetCell.language === "sql"
        ? `"${colName}"`
        : JSON.stringify(colName);
    const el = textareaMapRef.current[targetCell.id];
    if (el) {
      const start = el.selectionStart ?? targetCell.code.length;
      const end = el.selectionEnd ?? targetCell.code.length;
      const nextCode =
        targetCell.code.slice(0, start) + token + targetCell.code.slice(end);
      updateCellCode(targetCell.id, nextCode);
      setActiveCellId(targetCell.id);
      requestAnimationFrame(() => {
        el.focus();
        const pos = start + token.length;
        el.selectionStart = el.selectionEnd = pos;
      });
    } else {
      updateCellCode(targetCell.id, `${targetCell.code}${token}`);
    }
  }

  const quickSnippets = useMemo(() => {
    const metric = overview.selected.metric_column || overview.available_columns.measures[0] || "";
    const group = overview.selected.group_column || overview.available_columns.dimensions[0] || "";
    return [
      {
        label: "Audit doublons & manquants",
        language: "python" as const,
        code: [
          `# Audit complet qualité`,
          `print("Doublons exacts :", df.duplicated().sum())`,
          `missing = df.isna().sum()`,
          `missing[missing > 0].to_frame("valeurs_manquantes")`,
        ].join("\n"),
      },
      {
        label: "Matrice de corrélation",
        language: "python" as const,
        code: [
          `num = df.select_dtypes(include="number")`,
          `corr = num.corr().round(3)`,
          `fig, ax = plt.subplots(figsize=(6, 4.5))`,
          `im = ax.imshow(corr, cmap="Blues", vmin=-1, vmax=1)`,
          `ax.set_xticks(range(len(corr.columns)), corr.columns, rotation=30, ha="right")`,
          `ax.set_yticks(range(len(corr.columns)), corr.columns)`,
          `fig.colorbar(im, ax=ax)`,
          `ax.set_title("Matrice de corrélation")`,
          `plt.tight_layout()`,
          `plt.show()`,
          `corr`,
        ].join("\n"),
      },
      {
        label: "Requête SQL Top segments",
        language: "sql" as const,
        code:
          metric && group
            ? `SELECT "${group}", COUNT(*) AS nb, ROUND(SUM("${metric}"), 2) AS total\nFROM data\nGROUP BY "${group}"\nORDER BY total DESC\nLIMIT 10;`
            : `SELECT * FROM data LIMIT 15;`,
      },
    ];
  }, [overview]);

  const busyKernel = kernelState === "loading" || kernelState === "running";

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#EEF2F7]">
      {/* Sticky Notebook Toolbar */}
      <div className="no-print shrink-0 border-b border-slate-300/80 bg-white px-4 py-3 shadow-[0_1px_2px_rgba(15,23,42,0.04)] sm:px-6">
        <div className="mx-auto flex w-full max-w-[1600px] flex-wrap items-center justify-between gap-3">
          {/* Kernel status */}
          <div className="flex min-w-0 items-center gap-2.5">
            <span
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${
                kernelState === "ready"
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : kernelState === "error"
                    ? "border-red-200 bg-red-50 text-red-800"
                    : "border-blue-200 bg-blue-50 text-[#1D4ED8]"
              }`}
            >
              {busyKernel ? (
                <Loader2
                  size={13}
                  className="animate-spin motion-reduce:animate-none"
                  aria-hidden="true"
                />
              ) : kernelState === "error" ? (
                <AlertCircle size={13} aria-hidden="true" />
              ) : (
                <CheckCircle2 size={13} aria-hidden="true" />
              )}
              <span>
                {kernelState === "ready"
                  ? "Python & SQL prêts"
                  : kernelState === "running"
                    ? "Exécution..."
                    : kernelState === "error"
                      ? "Erreur noyau"
                      : "Chargement..."}
              </span>
            </span>

            {kernelDataset ? (
              <span className="hidden truncate text-xs text-slate-600 lg:inline">
                Variable <code className="font-mono-code font-semibold text-slate-900">df</code> &amp; table SQL{" "}
                <code className="font-mono-code font-semibold text-slate-900">data</code> ({kernelDataset.rows.toLocaleString("fr-FR")} × {kernelDataset.cols})
              </span>
            ) : (
              <span className="hidden truncate text-xs text-slate-500 lg:inline">
                {kernelMessage}
              </span>
            )}
          </div>

          {/* Primary Actions */}
          <div className="flex flex-wrap items-center gap-2">
            {kernelState === "running" && (
              <button
                type="button"
                onClick={handleInterruptKernel}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-red-600 px-3.5 text-xs font-semibold text-white transition hover:bg-red-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500 motion-reduce:transition-none"
              >
                <Square size={13} aria-hidden="true" />
                <span>Interrompre</span>
              </button>
            )}
            <button
              type="button"
              disabled={busyKernel}
              onClick={() => void runAllCells()}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-[#1D4ED8] px-3.5 text-xs font-semibold text-white transition hover:bg-[#1E40AF] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
            >
              <PlayCircle size={15} aria-hidden="true" />
              <span>Tout exécuter</span>
            </button>

            <button
              type="button"
              onClick={() => addCell("python")}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
            >
              <Plus size={14} aria-hidden="true" />
              <span>Python</span>
            </button>

            <button
              type="button"
              onClick={() => addCell("sql")}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50/50 hover:text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
            >
              <Database size={14} aria-hidden="true" />
              <span>SQL</span>
            </button>

            <button
              type="button"
              onClick={() => addCell("markdown")}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
            >
              <FileText size={14} aria-hidden="true" />
              <span>Note</span>
            </button>

            <button
              type="button"
              disabled={busyKernel}
              onClick={() => void handleResetKernel()}
              title="Réinitialiser les variables du noyau"
              aria-label="Réinitialiser le noyau Python"
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-600 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
            >
              <RotateCcw size={15} aria-hidden="true" />
            </button>

            <div className="flex items-center gap-1.5 border-l border-slate-200 pl-2">
              <button
                type="button"
                onClick={() => {
                  const py = exportToPythonScript(
                    cells,
                    dataset.filename,
                    dataset.sheet_name
                  );
                  triggerFileDownload(
                    py,
                    buildExportFilename(dataset.filename, "py"),
                    "text/x-python;charset=utf-8"
                  );
                }}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-blue-300 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
              >
                <FileCode2 size={14} aria-hidden="true" />
                <span>.py</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  const ipynb = exportToJupyterIpynb(
                    cells,
                    dataset.filename,
                    dataset.sheet_name
                  );
                  triggerFileDownload(
                    ipynb,
                    buildExportFilename(dataset.filename, "ipynb"),
                    "application/x-ipynb+json;charset=utf-8"
                  );
                }}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-900 px-3 text-xs font-semibold text-white transition hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
              >
                <Download size={14} aria-hidden="true" />
                <span>.ipynb</span>
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Scrollable Cells Canvas */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        <div className="mx-auto w-full max-w-[1600px] space-y-4">
          {kernelState === "error" && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800"
            >
              <div className="flex items-center gap-2">
                <AlertCircle size={16} className="shrink-0" aria-hidden="true" />
                <span>{kernelMessage}</span>
              </div>
              <button
                type="button"
                onClick={() => void bootstrapKernel()}
                className="min-h-[44px] rounded-xl bg-red-700 px-3.5 text-xs font-semibold text-white hover:bg-red-800"
              >
                Réessayer
              </button>
            </div>
          )}

          {/* Quick Snippets Strip */}
          <div className="no-print space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                Modèles rapides :
              </span>
              {quickSnippets.map((snip) => (
                <button
                  key={snip.label}
                  type="button"
                  onClick={() => addCell(snip.language, undefined, snip.code)}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-slate-200/90 bg-white px-3 text-xs font-medium text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] motion-reduce:transition-none"
                >
                  <Plus size={12} aria-hidden="true" />
                  <span>{snip.label}</span>
                </button>
              ))}
            </div>

            {dataset.profile.columns.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  Colonnes (cliquer pour insérer) :
                </span>
                {dataset.profile.columns.map((col) => (
                  <button
                    key={col.name}
                    type="button"
                    onClick={() => insertColumnIntoActiveCell(col.name)}
                    title={`Insérer "${col.name}" dans la cellule active`}
                    className="font-mono-code rounded-lg border border-slate-200/80 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 transition hover:border-blue-300 hover:bg-blue-50/60 hover:text-[#1D4ED8] motion-reduce:transition-none"
                  >
                    {col.name}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Notebook Cells */}
          {cells.map((cell, index) => {
            const lineCount = Math.max(3, cell.code.split("\n").length + 1);
            const isCode = cell.language !== "markdown";
            return (
              <article
                key={cell.id}
                className="card overflow-hidden transition hover:border-slate-300/90"
              >
                {/* Cell Header */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/70 px-3.5 py-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono-code min-w-[34px] text-xs font-semibold text-slate-500">
                      {isCode
                        ? `[${cell.running ? "*" : (cell.executionCount ?? " ")}]`
                        : "Note"}
                    </span>

                    <select
                      aria-label={`Type de la cellule ${index + 1}`}
                      value={cell.language}
                      onChange={(e) =>
                        updateCellLanguage(
                          cell.id,
                          e.target.value as NotebookCellLanguage
                        )
                      }
                      className="min-h-[36px] rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold text-slate-700 focus:border-[#1D4ED8]"
                    >
                      <option value="python">Python</option>
                      <option value="sql">SQL (table data)</option>
                      <option value="markdown">Note (Markdown)</option>
                    </select>

                    {cell.output && (
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                          cell.output.error
                            ? "bg-red-50 text-red-700"
                            : "bg-emerald-50 text-emerald-800"
                        }`}
                      >
                        <Clock size={11} aria-hidden="true" />
                        <span>{formatDuration(cell.output.durationMs)}</span>
                      </span>
                    )}
                  </div>

                  <div className="no-print flex items-center gap-1">
                    {!isCode && (
                      <button
                        type="button"
                        onClick={() =>
                          setEditingMarkdownId((cur) =>
                            cur === cell.id ? null : cell.id
                          )
                        }
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-blue-300 hover:text-[#1D4ED8] motion-reduce:transition-none"
                      >
                        <Pencil size={12} aria-hidden="true" />
                        <span>
                          {editingMarkdownId === cell.id ? "Aperçu" : "Modifier"}
                        </span>
                      </button>
                    )}
                    {isCode && (
                      <button
                        type="button"
                        disabled={cell.running || kernelState === "loading"}
                        onClick={() => void runSingleCell(cell.id)}
                        aria-label={`Exécuter la cellule ${index + 1}`}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-3 text-xs font-semibold text-white transition hover:bg-[#1E40AF] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8] disabled:opacity-50 motion-reduce:transition-none"
                      >
                        {cell.running ? (
                          <Loader2
                            size={13}
                            className="animate-spin motion-reduce:animate-none"
                            aria-hidden="true"
                          />
                        ) : (
                          <Play size={12} aria-hidden="true" />
                        )}
                        <span>Exécuter</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => moveCell(cell.id, -1)}
                      disabled={index === 0}
                      aria-label="Monter la cellule"
                      className="flex size-9 items-center justify-center rounded-lg text-slate-500 transition hover:bg-slate-200/70 hover:text-slate-900 disabled:opacity-30"
                    >
                      <ArrowUp size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => moveCell(cell.id, 1)}
                      disabled={index === cells.length - 1}
                      aria-label="Descendre la cellule"
                      className="flex size-9 items-center justify-center rounded-lg text-slate-500 transition hover:bg-slate-200/70 hover:text-slate-900 disabled:opacity-30"
                    >
                      <ArrowDown size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => addCell("python", cell.id)}
                      aria-label="Ajouter une cellule en dessous"
                      title="Ajouter une cellule Python en dessous"
                      className="flex size-9 items-center justify-center rounded-lg text-slate-500 transition hover:bg-blue-50 hover:text-[#1D4ED8]"
                    >
                      <Plus size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteCell(cell.id)}
                      disabled={cells.length <= 1}
                      aria-label="Supprimer la cellule"
                      className="flex size-9 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-50 hover:text-red-600 disabled:opacity-30"
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </div>

                {/* Cell Editor / Rendered Markdown */}
                <div className="bg-white">
                  {!isCode && editingMarkdownId !== cell.id ? (
                    <div
                      onClick={() => setEditingMarkdownId(cell.id)}
                      className="cursor-text transition hover:bg-slate-50/60"
                      title="Cliquer pour modifier cette note"
                    >
                      <MarkdownCellPreview source={cell.code} />
                    </div>
                  ) : (
                    <textarea
                      ref={(el) => {
                        textareaMapRef.current[cell.id] = el;
                      }}
                      value={cell.code}
                      rows={Math.min(20, lineCount)}
                      spellCheck={cell.language === "markdown"}
                      aria-label={`Éditeur de code cellule ${index + 1}`}
                      onFocus={() => setActiveCellId(cell.id)}
                      onBlur={() => {
                        if (!isCode) setEditingMarkdownId(null);
                      }}
                      onChange={(e) => updateCellCode(cell.id, e.target.value)}
                      onKeyDown={(e) => {
                        if ((e.shiftKey || e.ctrlKey || e.metaKey) && e.key === "Enter") {
                          if (isCode) {
                            e.preventDefault();
                            void runSingleCell(cell.id);
                          } else {
                            e.preventDefault();
                            setEditingMarkdownId(null);
                          }
                        } else if (e.key === "Tab") {
                          e.preventDefault();
                          const target = e.currentTarget;
                          const start = target.selectionStart;
                          const end = target.selectionEnd;
                          const nextCode =
                            cell.code.slice(0, start) + "  " + cell.code.slice(end);
                          updateCellCode(cell.id, nextCode);
                          requestAnimationFrame(() => {
                            target.selectionStart = target.selectionEnd = start + 2;
                          });
                        }
                      }}
                      placeholder={
                        cell.language === "sql"
                          ? "SELECT * FROM data LIMIT 10;"
                          : cell.language === "markdown"
                            ? "Écrivez vos notes d'analyse ici..."
                            : "# Écrivez votre code Python ici (Shift + Entrée pour exécuter)"
                      }
                      className={`block w-full resize-y border-0 bg-white px-4 py-3 text-[13px] leading-relaxed text-slate-900 placeholder:text-slate-400 focus:outline-none ${
                        isCode ? "font-mono-code" : "font-sans"
                      }`}
                    />
                  )}
                </div>

                {/* Cell Output */}
                {cell.output && (
                  <div className="space-y-3 border-t border-slate-100 bg-slate-50/50 px-4 py-3.5">
                    {cell.output.error && (
                      <pre className="overflow-x-auto rounded-xl border border-red-200 bg-red-50 p-3 font-mono-code text-xs leading-relaxed text-red-800">
                        {cell.output.error}
                      </pre>
                    )}

                    {(cell.output.stdout || cell.output.stderr) && (
                      <div className="rounded-xl border border-slate-200/80 bg-white p-3">
                        <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                          <Terminal size={12} aria-hidden="true" />
                          <span>Sortie console</span>
                        </div>
                        <pre className="overflow-x-auto whitespace-pre-wrap font-mono-code text-xs leading-relaxed text-slate-800">
                          {cell.output.stdout}
                          {cell.output.stderr ? `\n${cell.output.stderr}` : ""}
                        </pre>
                      </div>
                    )}

                    {cell.output.result_text && (
                      <pre className="overflow-x-auto rounded-xl border border-blue-100 bg-blue-50/40 p-3 font-mono-code text-xs text-slate-900">
                        {cell.output.result_text}
                      </pre>
                    )}

                    {cell.output.table && (
                      <div className="overflow-hidden rounded-xl border border-slate-200/90 bg-white">
                        <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/80 px-3.5 py-2 text-[11px] font-semibold text-slate-600">
                          <span>
                            Tableau ({cell.output.table.shown_rows} affichée(s) sur{" "}
                            {cell.output.table.total_rows.toLocaleString("fr-FR")} lignes ·{" "}
                            {cell.output.table.total_cols} colonnes)
                          </span>
                        </div>
                        <div className="max-h-[340px] overflow-auto">
                          <table className="min-w-full divide-y divide-slate-100 text-left text-xs">
                            <thead className="sticky top-0 bg-slate-50 text-slate-600">
                              <tr>
                                {cell.output.table.columns.map((col) => (
                                  <th
                                    key={col}
                                    className="whitespace-nowrap px-3.5 py-2 font-semibold"
                                  >
                                    {col}
                                  </th>
                                ))}
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100 bg-white">
                              {cell.output.table.rows.map((r, rIdx) => (
                                <tr key={rIdx} className="hover:bg-slate-50/70">
                                  {cell.output?.table?.columns.map((col) => (
                                    <td
                                      key={col}
                                      className="whitespace-nowrap px-3.5 py-2 text-slate-700"
                                    >
                                      {r[col] === null || r[col] === undefined
                                        ? "—"
                                        : typeof r[col] === "number"
                                          ? formatExactFr(r[col] as number)
                                          : String(r[col])}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}

                    {cell.output.images.length > 0 && (
                      <div className="space-y-3">
                        {cell.output.images.map((b64, imgIdx) => {
                          const src = `data:image/png;base64,${b64}`;
                          return (
                            <div
                              key={imgIdx}
                              className="overflow-hidden rounded-xl border border-slate-200/90 bg-white p-3"
                            >
                              <div className="mb-2 flex items-center justify-between">
                                <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-slate-500">
                                  <Code2 size={13} aria-hidden="true" />
                                  Graphique généré #{imgIdx + 1}
                                </span>
                                <a
                                  href={src}
                                  download={`vera_graphique_${index + 1}_${imgIdx + 1}.png`}
                                  className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-slate-200 px-2.5 text-[11px] font-semibold text-slate-700 hover:border-blue-300 hover:text-[#1D4ED8]"
                                >
                                  <Download size={12} aria-hidden="true" />
                                  <span>PNG</span>
                                </a>
                              </div>
                              {/* eslint-disable-next-line @next/next/no-img-element */}
                              <img
                                src={src}
                                alt={`Graphique généré par la cellule ${index + 1}`}
                                className="mx-auto max-h-[460px] w-auto rounded-lg"
                              />
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              </article>
            );
          })}

          {/* Bottom Add Cell Bar */}
          <div className="no-print flex flex-wrap items-center justify-center gap-2 pt-2">
            <button
              type="button"
              onClick={() => addCell("python")}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-white px-4 text-xs font-semibold text-slate-700 transition hover:border-[#1D4ED8] hover:text-[#1D4ED8]"
            >
              <Plus size={14} aria-hidden="true" />
              <span>Ajouter une cellule Python</span>
            </button>
            <button
              type="button"
              onClick={() => addCell("sql")}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-white px-4 text-xs font-semibold text-slate-700 transition hover:border-emerald-600 hover:text-emerald-700"
            >
              <Database size={14} aria-hidden="true" />
              <span>Ajouter une cellule SQL</span>
            </button>
            <span className="sr-only">Compteur d&apos;exécutions : {execCounter}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
