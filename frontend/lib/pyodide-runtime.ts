export interface NotebookTableOutput {
  columns: string[];
  rows: Record<string, string | number | boolean | null>[];
  total_rows: number;
  shown_rows: number;
  total_cols: number;
}

export interface NotebookExecutionResult {
  stdout: string;
  stderr: string;
  result_text: string | null;
  table: NotebookTableOutput | null;
  images: string[]; // base64 PNG strings
  error: string | null;
  durationMs: number;
}

export interface KernelDatasetInfo {
  rows: number;
  cols: number;
  columns: string[];
}

type PendingResolver = {
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
};

export class PyodideKernelClient {
  private worker: Worker | null = null;
  private nextId = 1;
  private pending = new Map<number, PendingResolver>();
  private onStatus?: (message: string) => void;

  constructor(onStatus?: (message: string) => void) {
    this.onStatus = onStatus;
  }

  private ensureWorker(): Worker {
    if (!this.worker) {
      this.worker = new Worker("/pyodide-worker.js");
      this.worker.onmessage = (event: MessageEvent) => {
        const data = event.data as {
          id?: number;
          type?: string;
          ok?: boolean;
          result?: unknown;
          error?: string;
          message?: string;
        };
        if (data.type === "status" && data.message) {
          this.onStatus?.(data.message);
          return;
        }
        if (typeof data.id === "number") {
          const entry = this.pending.get(data.id);
          if (!entry) return;
          this.pending.delete(data.id);
          if (data.ok) {
            entry.resolve(data.result);
          } else {
            entry.reject(new Error(data.error || "Erreur d'exécution du noyau."));
          }
        }
      };
      this.worker.onerror = (err) => {
        const message = err.message || "Le noyau Python a rencontré une erreur.";
        for (const [, entry] of this.pending) {
          entry.reject(new Error(message));
        }
        this.pending.clear();
      };
    }
    return this.worker;
  }

  private call<T>(type: string, payload?: unknown): Promise<T> {
    const worker = this.ensureWorker();
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, {
        resolve: resolve as (v: unknown) => void,
        reject,
      });
      worker.postMessage({ id, type, payload });
    });
  }

  init(): Promise<{ ready: boolean }> {
    return this.call<{ ready: boolean }>("init");
  }

  loadCsv(csvText: string, timeColumns: string[]): Promise<KernelDatasetInfo> {
    return this.call<KernelDatasetInfo>("load_csv", { csvText, timeColumns });
  }

  runCell(
    language: "python" | "sql",
    code: string
  ): Promise<NotebookExecutionResult> {
    return this.call<NotebookExecutionResult>("run", { language, code });
  }

  reset(): Promise<{ reset: boolean }> {
    return this.call<{ reset: boolean }>("reset");
  }

  dispose(): void {
    if (this.worker) {
      this.worker.terminate();
      this.worker = null;
    }
    for (const [, entry] of this.pending) {
      entry.reject(new Error("Noyau arrêté."));
    }
    this.pending.clear();
  }
}
