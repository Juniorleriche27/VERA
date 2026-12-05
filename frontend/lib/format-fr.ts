export function formatNumberFr(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const abs = Math.abs(value);
  if (abs >= 1_000_000) {
    return `${(value / 1_000_000).toLocaleString("fr-FR", { maximumFractionDigits: 2 })} M`;
  }
  return value.toLocaleString("fr-FR", {
    minimumFractionDigits: digits,
    maximumFractionDigits: abs >= 100 ? digits : Math.max(digits, 2),
  });
}

export function formatExactFr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value.toLocaleString("fr-FR", { maximumFractionDigits: 2 });
}

export function formatPercentFr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`;
}

export function sourceLabelFr(sourceType?: string): string {
  switch (sourceType) {
    case "xlsx":
      return "Excel (.xlsx)";
    case "csv":
      return "Fichier CSV";
    case "google_sheets":
      return "Google Sheets";
    case "demo":
      return "Jeu d'exemple";
    default:
      return "Tableau";
  }
}
