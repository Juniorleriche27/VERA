/**
 * VERA Notebook Worker — Isolated browser-side Python & SQL runtime via Pyodide WebAssembly.
 * Runs 100% locally in the user's browser (zero VPS security risk, zero server compute cost).
 */

const PYODIDE_INDEX_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.5/full/";
let pyodide = null;
let initialized = false;
let initPromise = null;

const BOOTSTRAP_PYTHON = `
import ast
import base64
import io
import json
import sqlite3
import sys
import traceback
import warnings

warnings.filterwarnings("ignore")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

_VERA_FIGURES = []
_VERA_SQL_CONN = sqlite3.connect(":memory:")
_VERA_USER_NS = {
    "pd": pd,
    "np": np,
    "plt": plt,
    "sqlite3": sqlite3,
}

def _vera_capture_open_figures():
    for num in list(plt.get_fignums()):
        fig = plt.figure(num)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=144, bbox_inches="tight", facecolor="white")
        buf.seek(0)
        _VERA_FIGURES.append(base64.b64encode(buf.read()).decode("ascii"))
        plt.close(fig)

def _vera_show(*args, **kwargs):
    _vera_capture_open_figures()

plt.show = _vera_show

def _vera_json_safe(val):
    if val is None:
        return None
    if isinstance(val, (pd.Timestamp,)):
        return val.strftime("%Y-%m-%d")
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    if isinstance(val, (np.integer, int)):
        return int(val)
    if isinstance(val, (np.floating, float)):
        f = float(val)
        return round(f, 4) if np.isfinite(f) else None
    if isinstance(val, (np.bool_, bool)):
        return bool(val)
    return str(val)

def _vera_frame_to_table(obj, max_rows=50):
    if isinstance(obj, pd.Series):
        name = obj.name if obj.name is not None else "valeur"
        df_obj = obj.to_frame(name=str(name)).reset_index()
    elif isinstance(obj, pd.DataFrame):
        df_obj = obj.copy()
        if not isinstance(df_obj.index, pd.RangeIndex):
            df_obj = df_obj.reset_index()
    else:
        return None

    total_rows = int(len(df_obj))
    total_cols = int(len(df_obj.columns))
    head = df_obj.head(max_rows)
    columns = [str(c) for c in head.columns]
    rows = [
        {columns[i]: _vera_json_safe(row[i]) for i in range(len(columns))}
        for row in head.itertuples(index=False, name=None)
    ]
    return {
        "columns": columns,
        "rows": rows,
        "total_rows": total_rows,
        "shown_rows": len(rows),
        "total_cols": total_cols,
    }

def _vera_load_dataset_csv(csv_text, time_columns_json):
    global _VERA_SQL_CONN
    time_cols = json.loads(time_columns_json) if time_columns_json else []
    df = pd.read_csv(io.StringIO(csv_text))
    for col in time_cols:
        if col in df.columns:
            try:
                df[col] = pd.to_datetime(df[col], errors="coerce")
            except Exception:
                pass
    _VERA_USER_NS["df"] = df
    _VERA_USER_NS["data"] = df
    try:
        _VERA_SQL_CONN.close()
    except Exception:
        pass
    _VERA_SQL_CONN = sqlite3.connect(":memory:")
    sql_df = df.copy()
    for col in sql_df.columns:
        if pd.api.types.is_datetime64_any_dtype(sql_df[col]):
            sql_df[col] = sql_df[col].dt.strftime("%Y-%m-%d")
    sql_df.to_sql("data", _VERA_SQL_CONN, if_exists="replace", index=False)
    _VERA_USER_NS["sql_conn"] = _VERA_SQL_CONN
    return json.dumps({
        "rows": int(len(df)),
        "cols": int(len(df.columns)),
        "columns": [str(c) for c in df.columns],
    })

def _vera_exec_python(code):
    global _VERA_FIGURES
    _VERA_FIGURES = []
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = stdout_buf, stderr_buf
    result_text = None
    table_payload = None
    error_text = None

    try:
        parsed = ast.parse(code, mode="exec")
        last_expr = None
        if parsed.body and isinstance(parsed.body[-1], ast.Expr):
            last_expr = parsed.body.pop()
        if parsed.body:
            exec(compile(parsed, "<vera-cell>", "exec"), _VERA_USER_NS)
        if last_expr is not None:
            val = eval(compile(ast.Expression(last_expr.value), "<vera-cell>", "eval"), _VERA_USER_NS)
            if val is not None:
                if isinstance(val, (pd.DataFrame, pd.Series)):
                    table_payload = _vera_frame_to_table(val)
                else:
                    result_text = repr(val)
        _vera_capture_open_figures()
    except Exception:
        error_text = traceback.format_exc()
    finally:
        sys.stdout, sys.stderr = old_out, old_err

    return json.dumps({
        "stdout": stdout_buf.getvalue(),
        "stderr": stderr_buf.getvalue(),
        "result_text": result_text,
        "table": table_payload,
        "images": _VERA_FIGURES,
        "error": error_text,
    })

def _vera_exec_sql(query):
    try:
        clean_q = (query or "").strip()
        if not clean_q:
            return json.dumps({"stdout": "", "stderr": "", "result_text": None, "table": None, "images": [], "error": None})
        res_df = pd.read_sql_query(clean_q, _VERA_SQL_CONN)
        _VERA_USER_NS["df_sql"] = res_df
        table_payload = _vera_frame_to_table(res_df, max_rows=100)
        return json.dumps({
            "stdout": f"Requête exécutée ({len(res_df)} ligne(s) × {len(res_df.columns)} colonne(s)). Résultat disponible dans la variable Python 'df_sql'.",
            "stderr": "",
            "result_text": None,
            "table": table_payload,
            "images": [],
            "error": None,
        })
    except Exception as exc:
        return json.dumps({
            "stdout": "",
            "stderr": "",
            "result_text": None,
            "table": None,
            "images": [],
            "error": f"Erreur SQL : {exc}",
        })

def _vera_reset_namespace():
    df_backup = _VERA_USER_NS.get("df")
    _VERA_USER_NS.clear()
    _VERA_USER_NS.update({
        "pd": pd,
        "np": np,
        "plt": plt,
        "sqlite3": sqlite3,
        "sql_conn": _VERA_SQL_CONN,
    })
    if df_backup is not None:
        _VERA_USER_NS["df"] = df_backup
        _VERA_USER_NS["data"] = df_backup
`;

async function ensureInitialized(id) {
  if (initialized && pyodide) return;
  if (!initPromise) {
    initPromise = (async () => {
      self.postMessage({
        id,
        type: "status",
        status: "loading",
        message: "Chargement du moteur Python (WebAssembly)...",
      });
      if (!self.loadPyodide) {
        importScripts(PYODIDE_INDEX_URL + "pyodide.js");
      }
      if (!pyodide) {
        pyodide = await self.loadPyodide({ indexURL: PYODIDE_INDEX_URL });
      }
      self.postMessage({
        id,
        type: "status",
        status: "loading",
        message: "Installation de pandas, numpy, matplotlib et sqlite3...",
      });
      await pyodide.loadPackage(["pandas", "numpy", "matplotlib", "scipy", "sqlite3"]);
      await pyodide.runPythonAsync(BOOTSTRAP_PYTHON);
      initialized = true;
    })().catch((err) => {
      initPromise = null;
      throw err;
    });
  }
  await initPromise;
}

self.onmessage = async (event) => {
  const { id, type, payload } = event.data || {};
  try {
    if (type === "init") {
      await ensureInitialized(id);
      self.postMessage({ id, ok: true, result: { ready: true } });
      return;
    }

    await ensureInitialized(id);

    if (type === "load_csv") {
      const csvText = payload?.csvText || "";
      const timeColumns = JSON.stringify(payload?.timeColumns || []);
      pyodide.globals.set("__vera_csv_in", csvText);
      pyodide.globals.set("__vera_time_cols_in", timeColumns);
      const raw = await pyodide.runPythonAsync("_vera_load_dataset_csv(__vera_csv_in, __vera_time_cols_in)");
      pyodide.globals.delete("__vera_csv_in");
      pyodide.globals.delete("__vera_time_cols_in");
      self.postMessage({ id, ok: true, result: JSON.parse(raw) });
      return;
    }

    if (type === "run") {
      const lang = payload?.language || "python";
      const code = payload?.code || "";
      const t0 = performance.now();

      if (lang === "python") {
        try {
          await pyodide.loadPackagesFromImports(code);
        } catch {
          // Let Python raise a clean ModuleNotFoundError if package is unavailable
        }
        pyodide.globals.set("__vera_code_in", code);
        const raw = await pyodide.runPythonAsync("_vera_exec_python(__vera_code_in)");
        pyodide.globals.delete("__vera_code_in");
        const parsed = JSON.parse(raw);
        parsed.durationMs = Math.round(performance.now() - t0);
        self.postMessage({ id, ok: true, result: parsed });
        return;
      }

      if (lang === "sql") {
        pyodide.globals.set("__vera_sql_in", code);
        const raw = await pyodide.runPythonAsync("_vera_exec_sql(__vera_sql_in)");
        pyodide.globals.delete("__vera_sql_in");
        const parsed = JSON.parse(raw);
        parsed.durationMs = Math.round(performance.now() - t0);
        self.postMessage({ id, ok: true, result: parsed });
        return;
      }

      self.postMessage({ id, ok: false, error: `Langage non supporté : ${lang}` });
      return;
    }

    if (type === "reset") {
      await pyodide.runPythonAsync("_vera_reset_namespace()");
      self.postMessage({ id, ok: true, result: { reset: true } });
      return;
    }

    self.postMessage({ id, ok: false, error: `Action inconnue : ${type}` });
  } catch (err) {
    self.postMessage({
      id,
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
