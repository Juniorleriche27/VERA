const KORYXA_ACCOUNTS_ORIGIN = "https://accounts.koryxa.fr";
const TOKEN_STORAGE_KEY = "vera_koryxa_jwt";

type TokenGetter = () => Promise<string | null>;
let activeTokenGetter: TokenGetter | null = null;

export function isClerkPublishableKeyConfigured(): boolean {
  return Boolean(process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY?.trim());
}

export function registerKoryxaTokenGetter(getter: TokenGetter | null): void {
  activeTokenGetter = getter;
}

export function getKoryxaSignInUrl(origin?: string): string {
  const base = (
    process.env.NEXT_PUBLIC_CLERK_SIGN_IN_URL ||
    `${KORYXA_ACCOUNTS_ORIGIN}/sign-in`
  ).replace(/\/$/, "");
  if (!origin) return base;
  const url = new URL(base);
  url.searchParams.set("redirect_url", origin);
  return url.toString();
}

export function getKoryxaSignUpUrl(origin?: string): string {
  const base = (
    process.env.NEXT_PUBLIC_CLERK_SIGN_UP_URL ||
    `${KORYXA_ACCOUNTS_ORIGIN}/sign-up`
  ).replace(/\/$/, "");
  if (!origin) return base;
  const url = new URL(base);
  url.searchParams.set("redirect_url", origin);
  return url.toString();
}

export function getStoredKoryxaToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export async function resolveKoryxaToken(): Promise<string | null> {
  if (activeTokenGetter) {
    try {
      const fresh = await activeTokenGetter();
      if (fresh) return fresh;
    } catch {
      // fall back cleanly
    }
  }
  return getStoredKoryxaToken();
}

export function setStoredKoryxaToken(token: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (token) window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    else window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}
