import { resolveKoryxaToken } from "@/lib/koryxa-auth";
import type {
  AnalysisEvent,
  AnalysisResponse,
  AuthIdentity,
  CoherenceCheckResponse,
  CoherenceRuleConfig,
  DatasetListItem,
  DatasetOverviewResponse,
  DatasetPreview,
  DatasetUploadResponse,
  GranularitySummaryResponse,
  ImputationBenchmarkResponse,
  PreprocessingApplyResponse,
  PreprocessingPlanResponse,
  PreprocessingSimulationResponse,
  ReconciliationResponse,
  StudioCatalogResponse,
  StudioRunResult,
  V1StatusResponse,
  WorkspaceRuleItem,
} from "@/types/vera";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_VERA_API_URL || "http://localhost:8000"
).replace(/\/$/, "");

export class VeraApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "VeraApiError";
    this.status = status;
  }
}

async function authHeaders(
  extra?: Record<string, string>
): Promise<Record<string, string>> {
  const headers: Record<string, string> = { ...(extra || {}) };
  const token = await resolveKoryxaToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

async function parseError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
  } catch {
    // fallback
  }
  if (response.status === 401) {
    return "Connectez-vous avec votre compte KORYXA pour effectuer cette action.";
  }
  if (response.status === 503) {
    return "Le service d'analyse est temporairement indisponible. Réessayez dans un instant.";
  }
  return `Erreur serveur (${response.status}). Veuillez réessayer.`;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = await authHeaders(
    init?.headers as Record<string, string> | undefined
  );
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  });
  if (!response.ok) {
    throw new VeraApiError(await parseError(response), response.status);
  }
  return (await response.json()) as T;
}

export function readableError(error: unknown): string {
  if (error instanceof VeraApiError) return error.message;
  if (error instanceof Error) {
    if (error.message.includes("Failed to fetch")) {
      return `Impossible de joindre le serveur VERA (${API_BASE_URL}). Vérifiez que le backend est démarré.`;
    }
    return error.message;
  }
  return "Une erreur inattendue est survenue.";
}

export const veraApi = {
  health: () => requestJson<{ status: string; service: string }>("/health"),
  status: () => requestJson<V1StatusResponse>("/v1/status"),
  authMe: () => requestJson<AuthIdentity>("/v1/auth/me"),

  loadDemo: (demoKey: string) =>
    requestJson<DatasetUploadResponse>(`/v1/demos/${encodeURIComponent(demoKey)}/load`, {
      method: "POST",
    }),

  uploadDataset: async (
    file: File,
    sheetName?: string
  ): Promise<DatasetUploadResponse> => {
    const form = new FormData();
    form.append("file", file);
    if (sheetName) {
      form.append("sheet_name", sheetName);
    }
    const response = await fetch(`${API_BASE_URL}/v1/datasets/upload`, {
      method: "POST",
      body: form,
      headers: await authHeaders(),
    });
    if (!response.ok) {
      throw new VeraApiError(await parseError(response), response.status);
    }
    return (await response.json()) as DatasetUploadResponse;
  },

  switchExcelSheet: (datasetId: string, sheetName: string) =>
    requestJson<DatasetUploadResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/sheet`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sheet_name: sheetName }),
      }
    ),

  importGoogleSheet: (url: string, name?: string) =>
    requestJson<DatasetUploadResponse>("/v1/datasets/google-sheets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, name: name || undefined }),
    }),

  refreshGoogleSheet: (datasetId: string) =>
    requestJson<DatasetUploadResponse>(`/v1/datasets/${encodeURIComponent(datasetId)}/refresh`, {
      method: "POST",
    }),

  listDatasets: () =>
    requestJson<{ datasets: DatasetListItem[] }>("/v1/datasets"),

  getDataset: (datasetId: string) =>
    requestJson<DatasetUploadResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}`
    ),

  deleteDataset: (datasetId: string) =>
    requestJson<{ deleted: boolean }>(`/v1/datasets/${encodeURIComponent(datasetId)}`, {
      method: "DELETE",
    }),

  getPreview: (
    datasetId: string,
    opts?: { offset?: number; limit?: number }
  ) => {
    const params = new URLSearchParams();
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    const qs = params.toString() ? `?${params.toString()}` : "";
    return requestJson<DatasetPreview>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preview${qs}`
    );
  },

  getDatasetCsv: async (
    datasetId: string,
    opts?: {
      filters?: Record<string, string>;
      time_column?: string;
      date_from?: string;
      date_to?: string;
    }
  ): Promise<string> => {
    const params = new URLSearchParams();
    if (opts?.filters && Object.keys(opts.filters).length > 0) {
      params.set("filters", JSON.stringify(opts.filters));
    }
    if (opts?.time_column) params.set("time_column", opts.time_column);
    if (opts?.date_from) params.set("date_from", opts.date_from);
    if (opts?.date_to) params.set("date_to", opts.date_to);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const headers = await authHeaders();
    const response = await fetch(
      `${API_BASE_URL}/v1/datasets/${encodeURIComponent(datasetId)}/csv${qs}`,
      { headers }
    );
    if (!response.ok) {
      throw new VeraApiError(await parseError(response), response.status);
    }
    return response.text();
  },

  getOverview: (
    datasetId: string,
    opts?: {
      metric_column?: string;
      time_column?: string;
      group_column?: string;
      granularity?: "day" | "week" | "month";
      filters?: Record<string, string>;
      date_from?: string;
      date_to?: string;
    }
  ) => {
    const params = new URLSearchParams();
    if (opts?.metric_column) params.set("metric_column", opts.metric_column);
    if (opts?.time_column) params.set("time_column", opts.time_column);
    if (opts?.group_column) params.set("group_column", opts.group_column);
    if (opts?.granularity) params.set("granularity", opts.granularity);
    if (opts?.filters && Object.keys(opts.filters).length > 0) {
      params.set("filters", JSON.stringify(opts.filters));
    }
    if (opts?.date_from) params.set("date_from", opts.date_from);
    if (opts?.date_to) params.set("date_to", opts.date_to);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return requestJson<DatasetOverviewResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/overview${qs}`
    );
  },

  updateColumnRoles: (
    datasetId: string,
    roles: Record<string, "measure" | "time" | "dimension" | "ignore">
  ) =>
    requestJson<DatasetUploadResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/columns/roles`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ roles }),
      }
    ),

  getStudioCatalog: () => requestJson<StudioCatalogResponse>("/v1/studio/catalog"),

  getPreprocessingPlan: (
    datasetId: string,
    opts?: { workspace_id?: string; file_type?: string }
  ) => {
    const params = new URLSearchParams();
    if (opts?.workspace_id) params.set("workspace_id", opts.workspace_id);
    if (opts?.file_type) params.set("file_type", opts.file_type);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return requestJson<PreprocessingPlanResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/plan${qs}`
    );
  },

  checkGranularity: (
    datasetId: string,
    payload: {
      granularity: string;
      amount_column: string;
      amount_scope: "invoice_total" | "line_item";
      document_key?: string | null;
      unit?: string;
    }
  ) =>
    requestJson<GranularitySummaryResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/granularity`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  checkCoherence: (datasetId: string, rule: CoherenceRuleConfig) =>
    requestJson<CoherenceCheckResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/coherence`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(rule),
      }
    ),

  simulatePreprocessingPlan: (
    datasetId: string,
    payload: {
      actions: { column: string | null; method: string; rule?: Record<string, unknown> }[];
      granularity_config?: Record<string, unknown> | null;
      coherence_rule?: Record<string, unknown> | null;
      rule_versions_used?: Record<string, unknown>[];
    }
  ) =>
    requestJson<PreprocessingSimulationResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/simulate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  benchmarkImputation: (
    datasetId: string,
    payload: {
      target_col: string;
      group_col?: string | null;
      seed?: number;
      forecast_mode?: boolean;
      unit?: string;
    }
  ) =>
    requestJson<ImputationBenchmarkResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/benchmark`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  reconcileSources: (payload: {
    left_dataset_id: string;
    right_dataset_id: string;
    left_mapping: Record<string, string | null>;
    right_mapping: Record<string, string | null>;
    date_tolerance_days: number;
    amount_tolerance: number;
    unit?: string;
  }) =>
    requestJson<ReconciliationResponse>("/v1/reconcile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listWorkspaceRules: (workspaceId: string, fileType?: string) => {
    const qs = fileType ? `?file_type=${encodeURIComponent(fileType)}` : "";
    return requestJson<{ workspace_id: string; rules: WorkspaceRuleItem[] }>(
      `/v1/workspaces/${encodeURIComponent(workspaceId)}/rules${qs}`
    );
  },

  saveWorkspaceRule: (
    workspaceId: string,
    payload: {
      rule_id?: string;
      file_type: string;
      name: string;
      rule_type: "granularity" | "coherence" | "column_roles" | "composite_key" | "reconciliation";
      config: Record<string, unknown>;
      change_note?: string;
      active?: boolean;
    }
  ) =>
    requestJson<{ rule: WorkspaceRuleItem }>(
      `/v1/workspaces/${encodeURIComponent(workspaceId)}/rules`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  setWorkspaceRuleActive: (workspaceId: string, ruleId: string, active: boolean) =>
    requestJson<{ rule: WorkspaceRuleItem }>(
      `/v1/workspaces/${encodeURIComponent(workspaceId)}/rules/${encodeURIComponent(ruleId)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active }),
      }
    ),

  getWorkspaceRuleHistory: (workspaceId: string, ruleId: string) =>
    requestJson<{
      workspace_id: string;
      rule_id: string;
      versions: { version_id: string; version: number; change_note: string; created_at: string; config: Record<string, unknown> }[];
    }>(
      `/v1/workspaces/${encodeURIComponent(workspaceId)}/rules/${encodeURIComponent(ruleId)}/history`
    ),

  applyPreprocessingPlan: (
    datasetId: string,
    actions: { column: string | null; method: string; rule?: Record<string, unknown> }[],
    extras?: {
      granularity_config?: Record<string, unknown> | null;
      coherence_rule?: Record<string, unknown> | null;
      rule_versions_used?: Record<string, unknown>[];
      expected_preview_token?: string | null;
    }
  ) =>
    requestJson<PreprocessingApplyResponse>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/apply`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actions, ...(extras || {}) }),
      }
    ),

  restorePreprocessingRaw: (datasetId: string) =>
    requestJson<{ restored: boolean; dataset: DatasetUploadResponse }>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/preprocessing/restore`,
      { method: "POST" }
    ),

  runStudioTool: (
    datasetId: string,
    tool: string,
    bindings: Record<string, unknown>,
    parameters: Record<string, unknown> = {}
  ) =>
    requestJson<StudioRunResult>(
      `/v1/datasets/${encodeURIComponent(datasetId)}/studio/run`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool, bindings, parameters }),
      }
    ),

  getAnalysis: (analysisId: string) =>
    requestJson<AnalysisResponse>(`/analyses/${encodeURIComponent(analysisId)}`),

  listAnalyses: (datasetId: string) =>
    requestJson<{
      analyses: {
        analysis_id: string;
        dataset_id: string;
        question: string;
        succeeded: boolean;
        created_at: string;
      }[];
    }>(`/v1/analyses?dataset_id=${encodeURIComponent(datasetId)}`),

  streamAnalysis: async (
    datasetId: string,
    question: string,
    onEvent: (event: AnalysisEvent) => void,
    signal?: AbortSignal
  ): Promise<AnalysisResponse> => {
    const response = await fetch(`${API_BASE_URL}/v1/assistant/stream`, {
      method: "POST",
      headers: await authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ dataset_id: datasetId, question }),
      signal,
    });
    if (!response.ok) {
      throw new VeraApiError(await parseError(response), response.status);
    }
    if (!response.body) {
      throw new VeraApiError("Flux de réponse indisponible.", 500);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let analysisId = "";
    let failedCode = "";

    const handleBlock = (block: string) => {
      const dataLines = block
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim());
      if (!dataLines.length) return;
      try {
        const parsed = JSON.parse(dataLines.join("\n")) as AnalysisEvent;
        if (parsed.analysis_id) analysisId = parsed.analysis_id;
        if (parsed.event === "analysis_failed") {
          failedCode = String(parsed.payload?.code || "analysis_error");
        }
        onEvent(parsed);
      } catch {
        // ignore partial non-json frames
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) handleBlock(part);
    }
    if (buffer.trim()) handleBlock(buffer);

    if (failedCode) {
      throw new VeraApiError(
        "Je n'ai pas pu finaliser cette analyse avec cette formulation. Essayez de préciser la colonne ou la période souhaitée.",
        502
      );
    }

    if (!analysisId) {
      throw new VeraApiError("L'analyse s'est terminée sans identifiant de résultat.", 500);
    }
    return veraApi.getAnalysis(analysisId);
  },
};
