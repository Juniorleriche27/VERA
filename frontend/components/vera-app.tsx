"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Loader2 } from "lucide-react";
import { AssistantTab, type ChatTurn } from "@/components/assistant-tab";
import { ImportHub } from "@/components/import-hub";
import { OverviewTab } from "@/components/overview-tab";
import { PreparationTab } from "@/components/preparation-tab";
import { Sidebar, type WorkspaceTab } from "@/components/sidebar";
import { StudioTab } from "@/components/studio-tab";
import { TopBar } from "@/components/top-bar";

const NotebookTab = dynamic(
  () => import("@/components/notebook-tab").then((m) => m.NotebookTab),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-full items-center justify-center p-8 text-sm text-slate-500">
        Chargement du Notebook Python &amp; SQL...
      </div>
    ),
  }
);
import { readableError, veraApi } from "@/lib/vera-api";
import type {
  AnalysisEvent,
  AuthIdentity,
  DatasetListItem,
  DatasetOverviewResponse,
  DatasetUploadResponse,
  StudioCatalogResponse,
  StudioRunResult,
  V1StatusResponse,
} from "@/types/vera";

const VALID_TABS: readonly WorkspaceTab[] = [
  "overview",
  "preparation",
  "assistant",
  "studio",
  "notebook",
];

const TAB_LABELS: Record<WorkspaceTab, string> = {
  overview: "Vue d'ensemble",
  preparation: "SANA — Préparation",
  assistant: "Assistant",
  studio: "Studio d'analyses",
  notebook: "Notebook",
};

function parseTabParam(raw: string | null): WorkspaceTab {
  if (raw && (VALID_TABS as readonly string[]).includes(raw)) {
    return raw as WorkspaceTab;
  }
  return "overview";
}

function syncBrowserUrl(
  datasetId: string | null,
  tab: WorkspaceTab,
  mode: "push" | "replace" = "push"
) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (datasetId) {
    url.searchParams.set("dataset", datasetId);
    url.searchParams.set("tab", tab);
  } else {
    url.searchParams.delete("dataset");
    url.searchParams.delete("tab");
  }
  const target = `${url.pathname}${url.search}${url.hash}`;
  const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (target === current) return;
  if (mode === "replace") {
    window.history.replaceState({ datasetId, tab }, "", target);
  } else {
    window.history.pushState({ datasetId, tab }, "", target);
  }
}

export function VeraApp() {
  const [status, setStatus] = useState<V1StatusResponse | null>(null);
  const [identity, setIdentity] = useState<AuthIdentity | null>(null);
  const [recentDatasets, setRecentDatasets] = useState<DatasetListItem[]>([]);
  const [studioCatalog, setStudioCatalog] =
    useState<StudioCatalogResponse | null>(null);

  const [dataset, setDataset] = useState<DatasetUploadResponse | null>(null);
  const [overview, setOverview] = useState<DatasetOverviewResponse | null>(
    null
  );
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [restoringSession, setRestoringSession] = useState(() => {
    if (typeof window === "undefined") return false;
    return Boolean(new URLSearchParams(window.location.search).get("dataset"));
  });

  const [importBusy, setImportBusy] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [switchingSheet, setSwitchingSheet] = useState(false);

  const [tab, setTab] = useState<WorkspaceTab>("overview");
  const [tabHistory, setTabHistory] = useState<WorkspaceTab[]>([]);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  // Assistant conversational state
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [analysisBusy, setAnalysisBusy] = useState(false);
  const [events, setEvents] = useState<AnalysisEvent[]>([]);
  const controllerRef = useRef<AbortController | null>(null);

  // Studio state
  const [studioBusy, setStudioBusy] = useState(false);
  const [studioError, setStudioError] = useState<string | null>(null);
  const [studioResult, setStudioResult] = useState<StudioRunResult | null>(
    null
  );
  const [pendingNotebookSnippet, setPendingNotebookSnippet] = useState<{
    id: string;
    code: string;
  } | null>(null);

  const selectTab = useCallback(
    (nextTab: WorkspaceTab) => {
      setTab((prev) => {
        if (prev !== nextTab) {
          setTabHistory((hist) => [...hist.slice(-10), prev]);
        }
        return nextTab;
      });
      if (dataset) {
        syncBrowserUrl(dataset.dataset_id, nextTab, "push");
      }
    },
    [dataset]
  );

  const goHome = useCallback(() => {
    setDataset(null);
    setOverview(null);
    setTab("overview");
    setTabHistory([]);
    setImportError(null);
    setMobileMenuOpen(false);
    syncBrowserUrl(null, "overview", "push");
  }, []);

  const handleBack = useCallback(() => {
    if (tabHistory.length > 0) {
      const prevTab = tabHistory[tabHistory.length - 1];
      setTabHistory((hist) => hist.slice(0, -1));
      setTab(prevTab);
      if (dataset) {
        syncBrowserUrl(dataset.dataset_id, prevTab, "push");
      }
      return;
    }
    if (tab !== "overview" && dataset) {
      setTab("overview");
      syncBrowserUrl(dataset.dataset_id, "overview", "push");
      return;
    }
    goHome();
  }, [tabHistory, tab, dataset, goHome]);

  const restoreDatasetById = useCallback(
    async (
      datasetId: string,
      targetTab: WorkspaceTab,
      fallbackList?: DatasetListItem[]
    ) => {
      setRestoringSession(true);
      try {
        let loadedDataset: DatasetUploadResponse | null = null;
        try {
          loadedDataset = await veraApi.getDataset(datasetId);
        } catch {
          // Fallback if older backend doesn't have GET /v1/datasets/:id
          const item = (fallbackList || []).find((i) => i.dataset_id === datasetId);
          if (!item) {
            throw new Error("Jeu de données introuvable.");
          }
          const ovFallback = await veraApi.getOverview(datasetId);
          loadedDataset = {
            dataset_id: item.dataset_id,
            filename: item.filename,
            source_type: item.source_type,
            source_url: item.source_url,
            is_demo: item.is_demo,
            sheet_name: item.sheet_name ?? ovFallback.dataset_meta?.sheet_name ?? null,
            sheets: item.sheets?.length ? item.sheets : ovFallback.dataset_meta?.sheets,
            profile: {
              row_count: item.row_count,
              column_count: item.column_count,
              columns: [
                ...ovFallback.available_columns.times.map((name) => ({
                  name,
                  dtype: "datetime64",
                  role: "time",
                  missing_count: 0,
                  missing_rate: 0,
                  unique_count: 0,
                })),
                ...ovFallback.available_columns.measures.map((name) => ({
                  name,
                  dtype: "float64",
                  role: "measure",
                  missing_count: 0,
                  missing_rate: 0,
                  unique_count: 0,
                })),
                ...ovFallback.available_columns.dimensions.map((name) => ({
                  name,
                  dtype: "object",
                  role: "dimension",
                  missing_count: 0,
                  missing_rate: 0,
                  unique_count: 0,
                })),
              ],
            },
            warnings: item.warnings?.length
              ? item.warnings
              : ovFallback.dataset_meta?.warnings,
          };
          setDataset(loadedDataset);
          setOverview(ovFallback);
          setTab(targetTab);
          syncBrowserUrl(datasetId, targetTab, "replace");
          return;
        }

        const ov = await veraApi.getOverview(datasetId);
        setDataset(loadedDataset);
        setOverview(ov);
        setTab(targetTab);
        syncBrowserUrl(datasetId, targetTab, "replace");
        void veraApi
          .listAnalyses(datasetId)
          .then(async ({ analyses }) => {
            const recentSucceeded = analyses
              .filter((a) => a.succeeded)
              .slice(0, 5)
              .reverse();
            if (recentSucceeded.length === 0) return;
            const fullList = await Promise.all(
              recentSucceeded.map((it) => veraApi.getAnalysis(it.analysis_id))
            );
            setTurns(
              fullList.map((analysis) => ({
                id: analysis.analysis_id,
                question: analysis.question,
                pending: false,
                analysis,
              }))
            );
          })
          .catch(() => {
            // ignore history restore failure
          });
      } catch {
        // Dataset no longer exists: cleanly return to home without broken URL
        syncBrowserUrl(null, "overview", "replace");
        setDataset(null);
        setOverview(null);
      } finally {
        setRestoringSession(false);
      }
    },
    []
  );

  useEffect(() => {
    let active = true;
    void Promise.all([
      veraApi.status(),
      veraApi.authMe(),
      veraApi.listDatasets(),
      veraApi.getStudioCatalog(),
    ])
      .then(([st, me, rec, cat]) => {
        if (!active) return;
        setStatus(st);
        setIdentity(me);
        setRecentDatasets(rec.datasets);
        setStudioCatalog(cat);
        if (typeof window !== "undefined") {
          const params = new URLSearchParams(window.location.search);
          const urlDatasetId = params.get("dataset");
          const urlTab = parseTabParam(params.get("tab"));
          if (urlDatasetId) {
            void restoreDatasetById(urlDatasetId, urlTab, rec.datasets);
          }
        }
      })
      .catch(() => {
        if (active) setRestoringSession(false);
      });
    return () => {
      active = false;
      controllerRef.current?.abort();
    };
  }, [restoreDatasetById]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onPopState = () => {
      const params = new URLSearchParams(window.location.search);
      const urlDatasetId = params.get("dataset");
      const urlTab = parseTabParam(params.get("tab"));
      if (!urlDatasetId) {
        setDataset(null);
        setOverview(null);
        setTab("overview");
        setTabHistory([]);
        return;
      }
      if (dataset?.dataset_id === urlDatasetId) {
        setTab(urlTab);
      } else {
        void restoreDatasetById(urlDatasetId, urlTab, recentDatasets);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [dataset?.dataset_id, recentDatasets, restoreDatasetById]);

  const fetchOverview = useCallback(
    async (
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
      setOverviewLoading(true);
      try {
        const data = await veraApi.getOverview(datasetId, opts);
        setOverview(data);
      } catch (err) {
        setImportError(readableError(err));
      } finally {
        setOverviewLoading(false);
      }
    },
    []
  );

  const loadSavedTurns = useCallback(async (datasetId: string) => {
    try {
      const { analyses } = await veraApi.listAnalyses(datasetId);
      const recentSucceeded = analyses.filter((a) => a.succeeded).slice(0, 5).reverse();
      if (recentSucceeded.length === 0) return;
      const fullList = await Promise.all(
        recentSucceeded.map((item) => veraApi.getAnalysis(item.analysis_id))
      );
      setTurns(
        fullList.map((analysis) => ({
          id: analysis.analysis_id,
          question: analysis.question,
          pending: false,
          analysis,
        }))
      );
    } catch {
      // ignore history load error
    }
  }, []);

  const openDataset = useCallback(
    async (loaded: DatasetUploadResponse) => {
      setDataset(loaded);
      setTurns([]);
      setQuestion("");
      setEvents([]);
      setStudioResult(null);
      setStudioError(null);
      setTab("overview");
      setTabHistory([]);
      syncBrowserUrl(loaded.dataset_id, "overview", "push");
      await fetchOverview(loaded.dataset_id);
      void loadSavedTurns(loaded.dataset_id);
      try {
        const rec = await veraApi.listDatasets();
        setRecentDatasets(rec.datasets);
      } catch {
        // ignore list refresh failure
      }
    },
    [fetchOverview, loadSavedTurns]
  );

  async function handleUploadFile(file: File) {
    setImportBusy(true);
    setImportError(null);
    try {
      const loaded = await veraApi.uploadDataset(file);
      await openDataset(loaded);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setImportBusy(false);
    }
  }

  async function handleImportGoogleSheet(url: string, name?: string) {
    setImportBusy(true);
    setImportError(null);
    try {
      const loaded = await veraApi.importGoogleSheet(url, name);
      await openDataset(loaded);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setImportBusy(false);
    }
  }

  async function handleLoadDemo(demoKey: string) {
    setImportBusy(true);
    setImportError(null);
    try {
      const loaded = await veraApi.loadDemo(demoKey);
      await openDataset(loaded);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setImportBusy(false);
    }
  }

  async function handleOpenRecent(item: DatasetListItem) {
    setImportBusy(true);
    setImportError(null);
    try {
      const ov = await veraApi.getOverview(item.dataset_id);
      const cols = [
        ...ov.available_columns.times.map((name) => ({
          name,
          dtype: "datetime64",
          role: "time",
          missing_count: 0,
          missing_rate: 0,
          unique_count: 0,
        })),
        ...ov.available_columns.measures.map((name) => ({
          name,
          dtype: "float64",
          role: "measure",
          missing_count: 0,
          missing_rate: 0,
          unique_count: 0,
        })),
        ...ov.available_columns.dimensions.map((name) => ({
          name,
          dtype: "object",
          role: "dimension",
          missing_count: 0,
          missing_rate: 0,
          unique_count: 0,
        })),
      ];
      setDataset({
        dataset_id: item.dataset_id,
        filename: item.filename,
        source_type: item.source_type,
        source_url: item.source_url,
        is_demo: item.is_demo,
        sheet_name: item.sheet_name ?? ov.dataset_meta?.sheet_name ?? null,
        sheets: item.sheets?.length ? item.sheets : ov.dataset_meta?.sheets,
        profile: {
          row_count: item.row_count,
          column_count: item.column_count,
          columns: cols,
        },
        warnings: item.warnings?.length
          ? item.warnings
          : ov.dataset_meta?.warnings,
      });
      setOverview(ov);
      setTurns([]);
      setQuestion("");
      setStudioResult(null);
      setTab("overview");
      setTabHistory([]);
      syncBrowserUrl(item.dataset_id, "overview", "push");
      void loadSavedTurns(item.dataset_id);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setImportBusy(false);
    }
  }

  async function handleDeleteRecent(datasetId: string) {
    try {
      await veraApi.deleteDataset(datasetId);
      setRecentDatasets((items) =>
        items.filter((i) => i.dataset_id !== datasetId)
      );
    } catch (err) {
      setImportError(readableError(err));
    }
  }

  async function handleRefreshSheet() {
    if (!dataset) return;
    setRefreshing(true);
    try {
      const updated = await veraApi.refreshGoogleSheet(dataset.dataset_id);
      setDataset(updated);
      await fetchOverview(updated.dataset_id);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setRefreshing(false);
    }
  }

  async function handleUpdateColumnRoles(
    roles: Record<string, "measure" | "time" | "dimension" | "ignore">
  ) {
    if (!dataset) return;
    setOverviewLoading(true);
    try {
      const updated = await veraApi.updateColumnRoles(dataset.dataset_id, roles);
      setDataset(updated);
      await fetchOverview(updated.dataset_id);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setOverviewLoading(false);
    }
  }

  async function handleSwitchExcelSheet(nextSheet: string) {
    if (!dataset || switchingSheet) return;
    setSwitchingSheet(true);
    setImportError(null);
    try {
      const updated = await veraApi.switchExcelSheet(
        dataset.dataset_id,
        nextSheet
      );
      await openDataset(updated);
    } catch (err) {
      setImportError(readableError(err));
    } finally {
      setSwitchingSheet(false);
    }
  }

  async function handleRunAssistant(customQuestion?: string) {
    const q = (customQuestion ?? question).trim();
    if (!dataset || !q || analysisBusy) return;

    controllerRef.current?.abort();
    const ctrl = new AbortController();
    controllerRef.current = ctrl;

    const turnId = `turn-${Date.now()}`;
    setQuestion("");
    setAnalysisBusy(true);
    setEvents([]);
    setTurns((prev) => [...prev, { id: turnId, question: q, pending: true }]);

    try {
      const result = await veraApi.streamAnalysis(
        dataset.dataset_id,
        q,
        (ev) => {
          if (!ctrl.signal.aborted) {
            setEvents((prev) => [...prev, ev]);
          }
        },
        ctrl.signal
      );
      if (!ctrl.signal.aborted) {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId ? { ...t, pending: false, analysis: result } : t
          )
        );
      }
    } catch (err) {
      if (!ctrl.signal.aborted) {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId
              ? { ...t, pending: false, error: readableError(err) }
              : t
          )
        );
      }
    } finally {
      if (controllerRef.current === ctrl) {
        controllerRef.current = null;
        setAnalysisBusy(false);
      }
    }
  }

  async function handleRunStudioTool(
    tool: string,
    bindings: Record<string, unknown>,
    parameters: Record<string, unknown>
  ) {
    if (!dataset) return;
    setStudioBusy(true);
    setStudioError(null);
    try {
      const res = await veraApi.runStudioTool(
        dataset.dataset_id,
        tool,
        bindings,
        parameters
      );
      setStudioResult(res);
    } catch (err) {
      setStudioError(readableError(err));
    } finally {
      setStudioBusy(false);
    }
  }

  const handleSessionChange = useCallback(() => {
    void Promise.all([veraApi.authMe(), veraApi.listDatasets()])
      .then(([me, rec]) => {
        setIdentity(me);
        setRecentDatasets(rec.datasets);
      })
      .catch(() => {
        // ignore transient auth refresh error
      });
  }, []);

  return (
    <div
      className={
        dataset && overview
          ? "flex h-screen flex-col overflow-hidden bg-[#EEF2F7]"
          : "min-h-screen bg-[#EEF2F7]"
      }
    >
      <TopBar
        identity={identity}
        dataset={dataset}
        activeTabLabel={dataset ? TAB_LABELS[tab] : undefined}
        canGoBack={tabHistory.length > 0 || tab !== "overview"}
        refreshing={refreshing}
        onRefreshSheet={() => void handleRefreshSheet()}
        onBack={handleBack}
        onGoHome={goHome}
        onToggleMobileMenu={() => setMobileMenuOpen((v) => !v)}
        onSessionChange={handleSessionChange}
      />

      {restoringSession && (!dataset || !overview) ? (
        <main className="flex min-h-[calc(100vh-64px)] items-center justify-center p-6">
          <div className="card flex items-center gap-3 px-6 py-4 text-sm font-semibold text-slate-800">
            <Loader2
              size={18}
              className="animate-spin text-[#2563EB] motion-reduce:animate-none"
              aria-hidden="true"
            />
            <span>Reprise de votre espace de travail...</span>
          </div>
        </main>
      ) : !dataset || !overview ? (
        <main>
          <ImportHub
            demos={status?.demos || []}
            recentDatasets={recentDatasets}
            busy={importBusy}
            error={importError}
            engineToolCount={status?.engine_tool_count || 102}
            onUploadFile={(f) => void handleUploadFile(f)}
            onImportGoogleSheet={(u, n) => void handleImportGoogleSheet(u, n)}
            onLoadDemo={(k) => void handleLoadDemo(k)}
            onOpenRecent={(item) => void handleOpenRecent(item)}
            onDeleteRecent={(id) => void handleDeleteRecent(id)}
          />
        </main>
      ) : (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <Sidebar
            activeTab={tab}
            onSelectTab={selectTab}
            dataset={dataset}
            recentDatasets={recentDatasets}
            engineToolCount={status?.engine_tool_count || 102}
            collapsed={sidebarCollapsed}
            onToggleCollapsed={() => setSidebarCollapsed((v) => !v)}
            mobileOpen={mobileMenuOpen}
            onCloseMobile={() => setMobileMenuOpen(false)}
            onNewDataset={goHome}
            onOpenRecent={(item) => void handleOpenRecent(item)}
          />

          <main className="min-h-0 min-w-0 flex-1 overflow-hidden">
            {tab === "preparation" && (
              <PreparationTab
                key={`${dataset.dataset_id}:${dataset.sheet_name || "default"}`}
                dataset={dataset}
                onDatasetUpdated={async (updated) => {
                  setDataset(updated);
                  await fetchOverview(updated.dataset_id);
                }}
                onGoToOverview={() => selectTab("overview")}
                onSendPlanToNotebook={(code) => {
                  setPendingNotebookSnippet({ id: String(Date.now()), code });
                  selectTab("notebook");
                }}
              />
            )}

            {tab === "assistant" && (
              <AssistantTab
                datasetName={dataset.filename}
                question={question}
                setQuestion={setQuestion}
                suggestedQuestions={overview.suggested_questions}
                turns={turns}
                busy={analysisBusy}
                events={events}
                onRun={(q) => void handleRunAssistant(q)}
              />
            )}

            {tab === "studio" && (
              <StudioTab
                profile={dataset.profile}
                dimensionValues={overview.dimension_values}
                catalog={studioCatalog}
                busy={studioBusy}
                error={studioError}
                result={studioResult}
                onClearResult={() => {
                  setStudioResult(null);
                  setStudioError(null);
                }}
                onRunTool={(t, b, p) => void handleRunStudioTool(t, b, p)}
              />
            )}

            {tab === "notebook" && (
              <NotebookTab
                key={`${dataset.dataset_id}:${dataset.sheet_name || "default"}`}
                dataset={dataset}
                overview={overview}
                pendingSnippet={pendingNotebookSnippet}
                onConsumeSnippet={() => setPendingNotebookSnippet(null)}
              />
            )}

            {tab === "overview" && (
              <div className="h-full overflow-y-auto">
                <div className="mx-auto w-full max-w-[1600px] px-4 py-5 sm:px-6 lg:px-7">
                  <OverviewTab
                    datasetId={dataset.dataset_id}
                    datasetName={dataset.filename}
                    profile={dataset.profile}
                    overview={overview}
                    loading={overviewLoading}
                    sheets={dataset.sheets}
                    activeSheet={dataset.sheet_name}
                    warnings={dataset.warnings}
                    switchingSheet={switchingSheet}
                    onSwitchSheet={(s) => void handleSwitchExcelSheet(s)}
                    onUpdateColumnRoles={(r) => void handleUpdateColumnRoles(r)}
                    onOpenCleaningInNotebook={(code) => {
                      setPendingNotebookSnippet({ id: String(Date.now()), code });
                      selectTab("notebook");
                    }}
                    onSelectColumns={(next) =>
                      void fetchOverview(dataset.dataset_id, next)
                    }
                    onAskSuggested={(q) => {
                      selectTab("assistant");
                      void handleRunAssistant(q);
                    }}
                  />
                </div>
              </div>
            )}
          </main>
        </div>
      )}
    </div>
  );
}
