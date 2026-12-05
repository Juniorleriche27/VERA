import type { NotebookExecutionResult } from "@/lib/pyodide-runtime";

export type NotebookCellLanguage = "python" | "sql" | "markdown";

export interface NotebookCell {
  id: string;
  language: NotebookCellLanguage;
  code: string;
  executionCount: number | null;
  output: NotebookExecutionResult | null;
  running?: boolean;
}

function splitLinesPreservingNewlines(text: string): string[] {
  if (!text) return [];
  const raw = text.split("\n");
  return raw.map((line, idx) => (idx < raw.length - 1 ? `${line}\n` : line));
}

function slugBaseName(filename: string): string {
  return filename
    .replace(/\.[^.]+$/, "")
    .replace(/[^a-zA-Z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "") || "vera_notebook";
}

export function exportToPythonScript(
  cells: NotebookCell[],
  datasetFilename: string,
  sheetName?: string | null
): string {
  const lines: string[] = [
    `# -*- coding: utf-8 -*-`,
    `"""`,
    `Notebook exporté depuis VERA (KORYXA)`,
    `Fichier source : ${datasetFilename}${sheetName ? ` (onglet : ${sheetName})` : ""}`,
    `"""`,
    ``,
    `import sqlite3`,
    `import matplotlib.pyplot as plt`,
    `import numpy as np`,
    `import pandas as pd`,
    ``,
    `# Chargement du jeu de données (adaptez le chemin si nécessaire)`,
    datasetFilename.toLowerCase().endsWith(".xlsx")
      ? `df = pd.read_excel(${JSON.stringify(datasetFilename)}${sheetName ? `, sheet_name=${JSON.stringify(sheetName)}` : ""})`
      : `df = pd.read_csv(${JSON.stringify(datasetFilename)})`,
    `sql_conn = sqlite3.connect(":memory:")`,
    `df.to_sql("data", sql_conn, if_exists="replace", index=False)`,
    ``,
  ];

  cells.forEach((cell, idx) => {
    const num = idx + 1;
    if (cell.language === "markdown") {
      lines.push(`# %% [markdown] — Note ${num}`);
      for (const l of cell.code.split("\n")) {
        lines.push(`# ${l}`);
      }
      lines.push("");
    } else if (cell.language === "sql") {
      lines.push(`# %% Cellule ${num} (SQL -> df_sql)`);
      lines.push(`_sql_query_${num} = """`);
      lines.push(cell.code.trim());
      lines.push(`"""`);
      lines.push(`df_sql = pd.read_sql_query(_sql_query_${num}, sql_conn)`);
      lines.push(`print(df_sql.head(20))`);
      lines.push("");
    } else {
      lines.push(`# %% Cellule ${num} (Python)`);
      lines.push(cell.code);
      lines.push("");
    }
  });

  return lines.join("\n");
}

export function exportToJupyterIpynb(
  cells: NotebookCell[],
  datasetFilename: string,
  sheetName?: string | null
): string {
  const setupCell = {
    cell_type: "code",
    execution_count: null,
    metadata: {},
    outputs: [],
    source: splitLinesPreservingNewlines(
      [
        `# Configuration initiale générée par VERA (KORYXA)`,
        `import sqlite3`,
        `import matplotlib.pyplot as plt`,
        `import numpy as np`,
        `import pandas as pd`,
        ``,
        datasetFilename.toLowerCase().endsWith(".xlsx")
          ? `df = pd.read_excel(${JSON.stringify(datasetFilename)}${sheetName ? `, sheet_name=${JSON.stringify(sheetName)}` : ""})`
          : `df = pd.read_csv(${JSON.stringify(datasetFilename)})`,
        `sql_conn = sqlite3.connect(":memory:")`,
        `df.to_sql("data", sql_conn, if_exists="replace", index=False)`,
        `df.shape`,
      ].join("\n")
    ),
  };

  const nbCells = [
    setupCell,
    ...cells.map((cell) => {
      if (cell.language === "markdown") {
        return {
          cell_type: "markdown",
          metadata: {},
          source: splitLinesPreservingNewlines(cell.code),
        };
      }

      const sourceCode =
        cell.language === "sql"
          ? `df_sql = pd.read_sql_query("""\n${cell.code.trim()}\n""", sql_conn)\ndf_sql`
          : cell.code;

      const outputs: Record<string, unknown>[] = [];
      if (cell.output) {
        if (cell.output.stdout) {
          outputs.push({
            output_type: "stream",
            name: "stdout",
            text: splitLinesPreservingNewlines(cell.output.stdout),
          });
        }
        if (cell.output.stderr) {
          outputs.push({
            output_type: "stream",
            name: "stderr",
            text: splitLinesPreservingNewlines(cell.output.stderr),
          });
        }
        if (cell.output.result_text) {
          outputs.push({
            output_type: "execute_result",
            execution_count: cell.executionCount,
            metadata: {},
            data: {
              "text/plain": splitLinesPreservingNewlines(cell.output.result_text),
            },
          });
        }
        for (const b64 of cell.output.images || []) {
          outputs.push({
            output_type: "display_data",
            metadata: {},
            data: {
              "image/png": b64,
              "text/plain": ["<Figure matplotlib>"],
            },
          });
        }
        if (cell.output.error) {
          outputs.push({
            output_type: "error",
            ename: "ExecutionError",
            evalue: cell.output.error.split("\n").slice(-2).join(" "),
            traceback: cell.output.error.split("\n"),
          });
        }
      }

      return {
        cell_type: "code",
        execution_count: cell.executionCount,
        metadata: { vera_language: cell.language },
        outputs,
        source: splitLinesPreservingNewlines(sourceCode),
      };
    }),
  ];

  const ipynb = {
    nbformat: 4,
    nbformat_minor: 5,
    metadata: {
      kernelspec: {
        display_name: "Python 3 (VERA)",
        language: "python",
        name: "python3",
      },
      language_info: {
        name: "python",
        version: "3.12",
      },
      vera_source: {
        filename: datasetFilename,
        sheet_name: sheetName || null,
      },
    },
    cells: nbCells,
  };

  return JSON.stringify(ipynb, null, 2);
}

export function triggerFileDownload(
  content: string,
  filename: string,
  mimeType: string
): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function buildExportFilename(
  datasetFilename: string,
  ext: "py" | "ipynb"
): string {
  return `${slugBaseName(datasetFilename)}_vera.${ext}`;
}
