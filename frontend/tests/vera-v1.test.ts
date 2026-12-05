import test from "node:test";
import assert from "node:assert/strict";
import {
  formatExactFr,
  formatNumberFr,
  formatPercentFr,
  sourceLabelFr,
} from "../lib/format-fr";
import { getKoryxaSignInUrl, getKoryxaSignUpUrl } from "../lib/koryxa-auth";
import {
  buildExportFilename,
  exportToJupyterIpynb,
  exportToPythonScript,
  type NotebookCell,
} from "../lib/notebook-export";

test("French number formatting handles large amounts and percentages cleanly", () => {
  assert.equal(formatNumberFr(null), "—");
  assert.match(formatNumberFr(1_500_000), /1,5 M/);
  assert.equal(formatPercentFr(12.4), "+12,4 %");
  assert.equal(formatPercentFr(-8.5), "-8,5 %");
  assert.equal(formatExactFr(42), "42");
});

test("Source labels map cleanly to French UI strings", () => {
  assert.equal(sourceLabelFr("xlsx"), "Excel (.xlsx)");
  assert.equal(sourceLabelFr("csv"), "Fichier CSV");
  assert.equal(sourceLabelFr("google_sheets"), "Google Sheets");
  assert.equal(sourceLabelFr("demo"), "Jeu d'exemple");
});

test("KORYXA Identity auth URLs point to accounts.koryxa.fr with redirect_url", () => {
  const signIn = getKoryxaSignInUrl("https://vera.koryxa.fr/");
  const signUp = getKoryxaSignUpUrl("https://vera.koryxa.fr/");
  assert.equal(
    signIn,
    "https://accounts.koryxa.fr/sign-in?redirect_url=https%3A%2F%2Fvera.koryxa.fr%2F"
  );
  assert.equal(
    signUp,
    "https://accounts.koryxa.fr/sign-up?redirect_url=https%3A%2F%2Fvera.koryxa.fr%2F"
  );
});

test("Notebook exporters generate valid .py script and Jupyter v4.5 .ipynb JSON", () => {
  const sampleCells: NotebookCell[] = [
    { id: "c1", language: "markdown", code: "# Test", executionCount: null, output: null },
    {
      id: "c2",
      language: "python",
      code: "print(df.shape)",
      executionCount: 1,
      output: {
        stdout: "(25000, 15)\n",
        stderr: "",
        result_text: null,
        table: null,
        images: ["iVBORw0KGgo="],
        error: null,
        durationMs: 42,
      },
    },
    {
      id: "c3",
      language: "sql",
      code: "SELECT COUNT(*) FROM data;",
      executionCount: 2,
      output: null,
    },
  ];

  const py = exportToPythonScript(sampleCells, "ventes_25k.xlsx", "Données_Ventes");
  assert.match(py, /pd\.read_excel\("ventes_25k\.xlsx", sheet_name="Données_Ventes"\)/);
  assert.match(py, /pd\.read_sql_query/);

  const ipynbRaw = exportToJupyterIpynb(sampleCells, "ventes_25k.xlsx", "Données_Ventes");
  const nb = JSON.parse(ipynbRaw) as { nbformat: number; cells: { cell_type: string; outputs?: unknown[] }[] };
  assert.equal(nb.nbformat, 4);
  assert.equal(nb.cells.length, 4); // setup + 3 user cells
  assert.equal(nb.cells[1].cell_type, "markdown");
  assert.equal(nb.cells[2].outputs?.length, 2); // stdout + png image
  assert.equal(buildExportFilename("grand jeu 25k.xlsx", "ipynb"), "grand_jeu_25k_vera.ipynb");
});
