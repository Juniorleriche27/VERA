"use client";

import {
  BarChart3,
  LogIn,
  Menu,
  RefreshCw,
  UserCheck,
} from "lucide-react";
import { getKoryxaSignInUrl } from "@/lib/koryxa-auth";
import { sourceLabelFr } from "@/lib/format-fr";
import type {
  AuthIdentity,
  DatasetUploadResponse,
} from "@/types/vera";

interface TopBarProps {
  identity: AuthIdentity | null;
  dataset: DatasetUploadResponse | null;
  refreshing: boolean;
  onRefreshSheet: () => void;
  onGoHome: () => void;
  onToggleMobileMenu?: () => void;
}

export function TopBar({
  identity,
  dataset,
  refreshing,
  onRefreshSheet,
  onGoHome,
  onToggleMobileMenu,
}: TopBarProps) {
  function handleKoryxaSignIn(e: React.MouseEvent<HTMLAnchorElement>) {
    e.preventDefault();
    window.location.href = getKoryxaSignInUrl(window.location.href);
  }

  return (
    <header className="no-print sticky top-0 z-40 h-16 border-b border-slate-200/80 bg-white/90 backdrop-blur-md">
      <div className="mx-auto flex h-full max-w-[1160px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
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
            <span className="flex size-9 items-center justify-center rounded-xl bg-[#1D4ED8] text-white shadow-xs">
              <BarChart3 size={18} aria-hidden="true" />
            </span>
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
            <div className="hidden min-w-0 items-center gap-2.5 border-l border-slate-200/80 pl-3.5 md:flex">
              <span className="max-w-[230px] truncate text-xs font-semibold text-slate-800">
                {dataset.filename}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
                {sourceLabelFr(dataset.source_type)}
              </span>
              <span className="text-xs text-slate-400">
                {dataset.profile.row_count.toLocaleString("fr-FR")} lignes
              </span>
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

          {identity?.authenticated ? (
            <div className="inline-flex min-h-[40px] items-center gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/70 px-3 text-xs font-semibold text-emerald-800">
              <UserCheck size={14} aria-hidden="true" />
              <span>Compte KORYXA</span>
            </div>
          ) : (
            <a
              href={getKoryxaSignInUrl()}
              onClick={handleKoryxaSignIn}
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-[#1D4ED8] px-3.5 text-xs font-semibold text-white shadow-xs transition hover:bg-[#1E40AF]"
            >
              <LogIn size={14} aria-hidden="true" />
              <span>Connexion</span>
            </a>
          )}
        </div>
      </div>
    </header>
  );
}
