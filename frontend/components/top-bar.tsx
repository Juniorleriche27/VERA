"use client";

import { ArrowLeft, Home, Menu, RefreshCw } from "lucide-react";
import { KoryxaUserControl } from "@/components/koryxa-user-control";
import { VeraLogo } from "@/components/vera-logo";
import { sourceLabelFr } from "@/lib/format-fr";
import type {
  AuthIdentity,
  DatasetUploadResponse,
} from "@/types/vera";

interface TopBarProps {
  identity: AuthIdentity | null;
  dataset: DatasetUploadResponse | null;
  activeTabLabel?: string;
  canGoBack?: boolean;
  refreshing: boolean;
  onRefreshSheet: () => void;
  onBack?: () => void;
  onGoHome: () => void;
  onToggleMobileMenu?: () => void;
  onSessionChange?: (signedIn: boolean) => void;
}

export function TopBar({
  identity,
  dataset,
  activeTabLabel,
  canGoBack = false,
  refreshing,
  onRefreshSheet,
  onBack,
  onGoHome,
  onToggleMobileMenu,
  onSessionChange,
}: TopBarProps) {
  return (
    <header className="no-print sticky top-0 z-40 h-16 border-b border-slate-300/80 bg-white/95 shadow-[0_1px_3px_rgba(15,23,42,0.05)] backdrop-blur-md">
      <div className="flex h-full w-full items-center justify-between gap-3 px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          {dataset && onToggleMobileMenu && (
            <button
              type="button"
              onClick={onToggleMobileMenu}
              aria-label="Ouvrir le menu"
              className="flex size-11 items-center justify-center rounded-xl border border-slate-200/80 bg-white text-slate-700 transition hover:bg-slate-50 md:hidden"
            >
              <Menu size={19} aria-hidden="true" />
            </button>
          )}

          <button
            type="button"
            onClick={onGoHome}
            className="flex min-h-[44px] items-center gap-2.5 rounded-xl pr-2 text-left transition hover:opacity-80"
            aria-label="Accueil VERA"
          >
            <VeraLogo size={36} />
            <span className="flex items-baseline gap-1.5">
              <span className="text-[16px] font-bold tracking-tight text-slate-950">
                VERA
              </span>
              <span className="text-[11px] font-medium text-slate-400">
                KORYXA
              </span>
            </span>
          </button>

          {dataset && (
            <div className="flex min-w-0 items-center gap-2 border-l border-slate-200/90 pl-3">
              {onBack && (
                <button
                  type="button"
                  onClick={onBack}
                  aria-label={canGoBack ? "Revenir à la vue précédente" : "Retour à l'accueil"}
                  className="inline-flex min-h-[40px] shrink-0 items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-[#2563EB] hover:bg-blue-50/50 hover:text-[#1D4ED8] motion-reduce:transition-none"
                >
                  <ArrowLeft size={14} aria-hidden="true" />
                  <span>Retour</span>
                </button>
              )}
              <button
                type="button"
                onClick={onGoHome}
                title="Retour à l'accueil (choisir un fichier)"
                aria-label="Accueil"
                className="hidden min-h-[40px] shrink-0 items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50/80 px-2.5 text-xs font-semibold text-slate-600 transition hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900 sm:inline-flex motion-reduce:transition-none"
              >
                <Home size={14} aria-hidden="true" />
                <span className="hidden lg:inline">Accueil</span>
              </button>
              <div className="hidden min-w-0 items-center gap-2 pl-1 md:flex">
                <span className="max-w-[200px] truncate text-xs font-bold text-slate-900">
                  {dataset.filename}
                </span>
                <span className="shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
                  {sourceLabelFr(dataset.source_type)}
                </span>
                {dataset.sheet_name && (
                  <span
                    title={`Onglet actif : ${dataset.sheet_name}`}
                    className="max-w-[140px] truncate rounded-full border border-blue-200/80 bg-blue-50/70 px-2.5 py-0.5 text-[11px] font-semibold text-[#1D4ED8]"
                  >
                    {dataset.sheet_name}
                  </span>
                )}
                {activeTabLabel && (
                  <span className="hidden shrink-0 whitespace-nowrap rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-slate-600 xl:inline-flex">
                    {activeTabLabel}
                  </span>
                )}
                <span className="shrink-0 whitespace-nowrap text-xs font-medium text-slate-500">
                  {dataset.profile.row_count.toLocaleString("fr-FR")} lignes
                </span>
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2.5">
          {dataset?.source_type === "google_sheets" && (
            <button
              type="button"
              onClick={onRefreshSheet}
              disabled={refreshing}
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-slate-200/90 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:border-blue-300 hover:text-[#1D4ED8] disabled:opacity-60"
            >
              <RefreshCw
                size={14}
                className={refreshing ? "animate-spin" : ""}
                aria-hidden="true"
              />
              <span>Actualiser</span>
            </button>
          )}

          <KoryxaUserControl
            identity={identity}
            onSessionChange={onSessionChange}
          />
        </div>
      </div>
    </header>
  );
}
