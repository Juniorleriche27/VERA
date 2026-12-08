"use client";

import {
  Code2,
  FileSpreadsheet,
  FolderPlus,
  LayoutDashboard,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  ShieldCheck,
  SlidersHorizontal,
  Wand2,
  X,
} from "lucide-react";
import type { DatasetListItem, DatasetUploadResponse } from "@/types/vera";

export type WorkspaceTab = "overview" | "preparation" | "assistant" | "studio" | "notebook";

interface SidebarProps {
  activeTab: WorkspaceTab;
  onSelectTab: (tab: WorkspaceTab) => void;
  dataset: DatasetUploadResponse;
  recentDatasets: DatasetListItem[];
  engineToolCount: number;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onNewDataset: () => void;
  onOpenRecent: (item: DatasetListItem) => void;
}

export function Sidebar({
  activeTab,
  onSelectTab,
  dataset,
  recentDatasets,
  engineToolCount,
  collapsed,
  onToggleCollapsed,
  mobileOpen,
  onCloseMobile,
  onNewDataset,
  onOpenRecent,
}: SidebarProps) {
  const navItems: {
    id: WorkspaceTab;
    label: string;
    hint: string;
    icon: typeof LayoutDashboard;
  }[] = [
    {
      id: "overview",
      label: "Vue d'ensemble",
      hint: "Indicateurs & prévisions",
      icon: LayoutDashboard,
    },
    {
      id: "preparation",
      label: "SANA",
      hint: "Préparation & contrôle",
      icon: Wand2,
    },
    {
      id: "assistant",
      label: "Assistant",
      hint: "Poser une question",
      icon: MessageSquare,
    },
    {
      id: "studio",
      label: "Studio d'analyses",
      hint: "Méthodes directes",
      icon: SlidersHorizontal,
    },
    {
      id: "notebook",
      label: "Notebook",
      hint: "Python & SQL",
      icon: Code2,
    },
  ];

  const renderContent = (isCompact: boolean) => (
    <div className="flex h-full flex-col bg-white">
      {/* Top row: New dataset + Collapse button */}
      <div
        className={`flex shrink-0 items-center gap-2 border-b border-slate-100 p-3 ${
          isCompact ? "flex-col" : "justify-between"
        }`}
      >
        <button
          type="button"
          title="Nouvelles données"
          aria-label="Nouvelles données"
          onClick={() => {
            onCloseMobile();
            onNewDataset();
          }}
          className={`flex min-h-[40px] items-center justify-center gap-2 rounded-xl border border-slate-200/90 bg-slate-50/70 text-xs font-semibold text-slate-800 transition hover:border-blue-300 hover:bg-blue-50/50 hover:text-[#1D4ED8] ${
            isCompact ? "w-11 px-0" : "flex-1 px-3"
          }`}
        >
          <FolderPlus size={16} aria-hidden="true" />
          {!isCompact && <span>Nouvelles données</span>}
        </button>

        {/* Desktop collapse/expand toggle */}
        <button
          type="button"
          onClick={onToggleCollapsed}
          title={isCompact ? "Agrandir le menu" : "Réduire le menu"}
          aria-label={isCompact ? "Agrandir le menu" : "Réduire le menu"}
          className="hidden size-10 shrink-0 items-center justify-center rounded-xl text-slate-500 transition hover:bg-slate-100 hover:text-slate-900 md:flex"
        >
          {isCompact ? (
            <PanelLeftOpen size={17} aria-hidden="true" />
          ) : (
            <PanelLeftClose size={17} aria-hidden="true" />
          )}
        </button>

        {/* Mobile close button */}
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Fermer le menu"
          className="flex size-10 shrink-0 items-center justify-center rounded-xl text-slate-500 hover:bg-slate-100 md:hidden"
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>

      {/* Scrollable Nav + Recents */}
      <div className="flex-1 overflow-y-auto px-2.5 py-3">
        <nav aria-label="Espace d'analyse">
          {!isCompact && (
            <p className="px-2.5 pb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Analyse
            </p>
          )}
          <div className="space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  title={isCompact ? item.label : undefined}
                  aria-label={item.label}
                  onClick={() => {
                    onSelectTab(item.id);
                    onCloseMobile();
                  }}
                  className={`flex min-h-[46px] w-full items-center rounded-xl border transition motion-reduce:transition-none ${
                    isCompact
                      ? "justify-center px-0"
                      : "gap-3 px-3 py-2 text-left"
                  } ${
                    active
                      ? "border-[#1D4ED8] bg-gradient-to-r from-[#2563EB] to-[#1D4ED8] text-white shadow-[0_2px_8px_rgba(37,99,235,0.28)]"
                      : "border-transparent text-slate-700 hover:border-slate-200 hover:bg-slate-100/80"
                  }`}
                >
                  <Icon
                    size={18}
                    className={active ? "text-white" : "text-slate-500"}
                    aria-hidden="true"
                  />
                  {!isCompact && (
                    <span className="min-w-0">
                      <span className="block text-[13px] font-semibold leading-tight">
                        {item.label}
                      </span>
                      <span
                        className={`block text-[11px] ${
                          active ? "text-blue-100" : "text-slate-500"
                        }`}
                      >
                        {item.hint}
                      </span>
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </nav>

        {/* Recent Files (only when expanded) */}
        {!isCompact && recentDatasets.length > 0 && (
          <div className="mt-6">
            <p className="px-2.5 pb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Fichiers récents
            </p>
            <div className="space-y-0.5">
              {recentDatasets.slice(0, 8).map((item) => {
                const current = item.dataset_id === dataset.dataset_id;
                return (
                  <button
                    key={item.dataset_id}
                    type="button"
                    onClick={() => {
                      onCloseMobile();
                      if (!current) onOpenRecent(item);
                    }}
                    className={`flex min-h-[38px] w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs transition ${
                      current
                        ? "bg-slate-100 font-semibold text-slate-900"
                        : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                    }`}
                  >
                    <FileSpreadsheet
                      size={14}
                      className="shrink-0 text-slate-400"
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.filename}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Bottom verified badge */}
      <div
        className={`shrink-0 border-t border-slate-100 py-3 ${
          isCompact ? "flex justify-center px-2" : "px-4"
        }`}
      >
        <div
          title={`${engineToolCount} méthodes vérifiées`}
          className="flex items-center gap-2 text-[11px] font-medium text-slate-500"
        >
          <ShieldCheck
            size={15}
            className="shrink-0 text-emerald-600"
            aria-hidden="true"
          />
          {!isCompact && <span>{engineToolCount} méthodes vérifiées</span>}
        </div>
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop collapsible sidebar with independent scroll */}
      <aside
        className={`no-print hidden h-full shrink-0 border-r border-slate-300/80 bg-white shadow-[1px_0_4px_rgba(15,23,42,0.03)] transition-[width] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] md:block ${
          collapsed ? "w-[68px]" : "w-[252px]"
        }`}
      >
        {renderContent(collapsed)}
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileOpen && (
        <div className="no-print fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-slate-900/25 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-[268px] max-w-[82vw] shadow-xl">
            {renderContent(false)}
          </aside>
        </div>
      )}
    </>
  );
}
