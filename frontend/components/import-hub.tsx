"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Clock,
  FileSpreadsheet,
  FolderOpen,
  Link2,
  Lock,
  ShieldCheck,
  Trash2,
  Upload,
} from "lucide-react";
import { sourceLabelFr } from "@/lib/format-fr";
import type { DatasetListItem, DemoItem } from "@/types/vera";

const TAGLINE = "Moteur d'analyse de données";

interface ImportHubProps {
  demos: DemoItem[];
  recentDatasets: DatasetListItem[];
  busy: boolean;
  error: string | null;
  engineToolCount: number;
  onUploadFile: (file: File) => void;
  onImportGoogleSheet: (url: string, name?: string) => void;
  onLoadDemo: (demoKey: string) => void;
  onOpenRecent: (item: DatasetListItem) => void;
  onDeleteRecent: (datasetId: string) => void;
}

export function ImportHub({
  demos,
  recentDatasets,
  busy,
  error,
  onUploadFile,
  onImportGoogleSheet,
  onLoadDemo,
  onOpenRecent,
  onDeleteRecent,
}: ImportHubProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [sheetUrl, setSheetUrl] = useState("");
  const [sheetName, setSheetName] = useState("");
  const [typedLength, setTypedLength] = useState(TAGLINE.length);

  useEffect(() => {
    if (
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }
    let idx = 0;
    let intervalId: number | undefined;
    const startTimer = window.setTimeout(() => {
      setTypedLength(0);
      intervalId = window.setInterval(() => {
        idx += 1;
        setTypedLength(idx);
        if (idx >= TAGLINE.length && intervalId !== undefined) {
          window.clearInterval(intervalId);
        }
      }, 34);
    }, 50);
    return () => {
      window.clearTimeout(startTimer);
      if (intervalId !== undefined) window.clearInterval(intervalId);
    };
  }, []);

  const visibleTitle = TAGLINE.slice(0, typedLength);
  const isTyping = typedLength < TAGLINE.length;

  function handleFiles(files: FileList | null) {
    const file = files?.[0];
    if (file) onUploadFile(file);
  }

  function handleSheetSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!sheetUrl.trim() || busy) return;
    onImportGoogleSheet(sheetUrl.trim(), sheetName.trim() || undefined);
  }

  return (
    <div className="mx-auto max-w-[1160px] px-4 py-8 sm:px-6 sm:py-10 lg:px-8">
      <section className="mx-auto flex min-h-[52px] items-center justify-center text-center">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-[30px]">
          <span>{visibleTitle}</span>
          <span
            aria-hidden="true"
            className={`typing-cursor transition-opacity duration-500 ${
              isTyping ? "opacity-100" : "opacity-60"
            }`}
          />
        </h1>
      </section>

      {error && (
        <div
          role="alert"
          className="mx-auto mt-5 flex max-w-2xl items-start gap-3 rounded-2xl border border-red-200/80 bg-red-50/80 px-4 py-3.5 text-sm text-red-800"
        >
          <AlertCircle size={18} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      <section
        aria-label="Choisir une source de données"
        className="mt-8 grid gap-5 lg:grid-cols-3"
      >
        {/* 1. Excel / CSV */}
        <div className="card flex flex-col justify-between p-6">
          <div>
            <div className="flex size-10 items-center justify-center rounded-xl bg-blue-50 text-[#1D4ED8]">
              <FileSpreadsheet size={20} aria-hidden="true" />
            </div>
            <h2 className="mt-4 text-base font-bold text-slate-950">
              Importer Excel ou CSV
            </h2>
            <p className="mt-1.5 text-sm text-slate-500">
              Compatible <code className="font-mono-code text-xs">.xlsx</code> et{" "}
              <code className="font-mono-code text-xs">.csv</code> (séparateur
              virgule ou point-virgule, dates FR/ISO, devises nettoyées).
            </p>
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              handleFiles(e.dataTransfer.files);
            }}
            className={`mt-5 rounded-xl border border-dashed p-5 text-center transition ${
              dragging
                ? "border-[#1D4ED8] bg-blue-50/70"
                : "border-slate-300 bg-slate-50/60 hover:border-blue-400"
            }`}
          >
            <input
              ref={inputRef}
              type="file"
              accept=".csv,.xlsx"
              className="sr-only"
              onChange={(e) => handleFiles(e.target.files)}
              disabled={busy}
            />
            <Upload
              size={20}
              className="mx-auto text-slate-400"
              aria-hidden="true"
            />
            <p className="mt-2 text-xs text-slate-500">
              Glissez un fichier ici ou
            </p>
            <button
              type="button"
              disabled={busy}
              onClick={() => inputRef.current?.click()}
              className="mt-3 inline-flex min-h-[44px] w-full items-center justify-center rounded-xl bg-[#1D4ED8] px-4 text-sm font-semibold text-white transition hover:bg-[#1E40AF] disabled:opacity-60"
            >
              {busy ? "Import en cours..." : "Choisir un fichier"}
            </button>
          </div>
        </div>

        {/* 2. Google Sheets */}
        <form
          onSubmit={handleSheetSubmit}
          className="card flex flex-col justify-between p-6"
        >
          <div>
            <div className="flex size-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700">
              <Link2 size={20} aria-hidden="true" />
            </div>
            <h2 className="mt-4 text-base font-bold text-slate-950">
              Connecter un Google Sheet
            </h2>
            <p className="mt-1.5 text-sm text-slate-500">
              Collez le lien d&apos;une feuille partagée en lecture, puis
              actualisez vos analyses en un clic.
            </p>

            <div className="mt-4 space-y-3">
              <div>
                <label
                  htmlFor="gsheet-url"
                  className="block text-xs font-semibold text-slate-700"
                >
                  Lien Google Sheets
                </label>
                <input
                  id="gsheet-url"
                  type="url"
                  required
                  value={sheetUrl}
                  onChange={(e) => setSheetUrl(e.target.value)}
                  placeholder="https://docs.google.com/spreadsheets/d/..."
                  className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-200 bg-white px-3.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#1D4ED8]"
                />
              </div>
              <div>
                <label
                  htmlFor="gsheet-name"
                  className="block text-xs font-semibold text-slate-700"
                >
                  Nom (optionnel)
                </label>
                <input
                  id="gsheet-name"
                  type="text"
                  value={sheetName}
                  onChange={(e) => setSheetName(e.target.value)}
                  placeholder="Ex. Ventes boutique"
                  className="mt-1 min-h-[44px] w-full rounded-xl border border-slate-200 bg-white px-3.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#1D4ED8]"
                />
              </div>
            </div>
          </div>

          <button
            type="submit"
            disabled={busy || !sheetUrl.trim()}
            className="mt-5 inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-50"
          >
            <span>{busy ? "Connexion..." : "Analyser ce Google Sheet"}</span>
            <ArrowRight size={15} aria-hidden="true" />
          </button>
        </form>

        {/* 3. Built-in Demos */}
        <div className="card flex flex-col justify-between p-6">
          <div>
            <div className="flex size-10 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
              <FolderOpen size={20} aria-hidden="true" />
            </div>
            <h2 className="mt-4 text-base font-bold text-slate-950">
              Essayer sur un exemple
            </h2>
            <p className="mt-1.5 text-sm text-slate-500">
              Ouvrez un jeu de données réaliste pour tester immédiatement ou
              animer une formation.
            </p>
          </div>

          <div className="mt-5 space-y-2.5">
            {(demos.length
              ? demos
              : [
                  {
                    key: "whatsapp_tiktok",
                    title: "Boutique WhatsApp & TikTok (60 jours)",
                    description: "Ventes, coûts, budget pub et bénéfices sur 3 canaux.",
                  },
                  {
                    key: "sales_campaign",
                    title: "Campagne Marketing & Ventes",
                    description: "Ventes multi-régions avec série de contrôle.",
                  },
                ]
            ).map((demo) => (
              <button
                key={demo.key}
                type="button"
                disabled={busy}
                onClick={() => onLoadDemo(demo.key)}
                className="group flex min-h-[56px] w-full items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-slate-50/60 px-4 py-3 text-left transition hover:border-blue-300 hover:bg-blue-50/50 disabled:opacity-60"
              >
                <div>
                  <span className="block text-sm font-semibold text-slate-900 group-hover:text-[#1D4ED8]">
                    {demo.title}
                  </span>
                  <span className="mt-0.5 block text-xs text-slate-500">
                    {demo.description}
                  </span>
                </div>
                <ArrowRight
                  size={15}
                  className="shrink-0 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-[#1D4ED8]"
                  aria-hidden="true"
                />
              </button>
            ))}
          </div>
        </div>
      </section>

      {recentDatasets.length > 0 && (
        <section className="mt-10" aria-label="Fichiers récents">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500">
            <Clock size={14} aria-hidden="true" />
            <h2>Fichiers récents</h2>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {recentDatasets.slice(0, 6).map((item) => (
              <div
                key={item.dataset_id}
                className="card flex items-center justify-between gap-2 px-4 py-3"
              >
                <button
                  type="button"
                  onClick={() => onOpenRecent(item)}
                  className="min-h-[44px] min-w-0 flex-1 text-left"
                >
                  <span className="block truncate text-sm font-semibold text-slate-900 hover:text-[#1D4ED8]">
                    {item.filename}
                  </span>
                  <span className="block text-xs text-slate-500">
                    {sourceLabelFr(item.source_type)} ·{" "}
                    {item.row_count.toLocaleString("fr-FR")} lignes
                  </span>
                </button>
                <button
                  type="button"
                  aria-label={`Supprimer ${item.filename}`}
                  onClick={() => onDeleteRecent(item.dataset_id)}
                  className="flex size-10 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-50 hover:text-red-600"
                >
                  <Trash2 size={15} aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      <footer className="mt-14 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 border-t border-slate-200/70 pt-6 text-xs font-medium text-slate-500">
        <span className="inline-flex items-center gap-2">
          <Lock size={14} className="text-emerald-600" aria-hidden="true" />
          Vos données brutes restent confidentielles et locales
        </span>
        <span className="inline-flex items-center gap-2">
          <ShieldCheck size={14} className="text-[#1D4ED8]" aria-hidden="true" />
          Calculs mathématiques vérifiés et traçables
        </span>
      </footer>
    </div>
  );
}
