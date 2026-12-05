"use client";

import { useEffect } from "react";
import { UserButton, useAuth } from "@clerk/nextjs";
import { LogIn, UserCheck } from "lucide-react";
import {
  getKoryxaSignInUrl,
  isClerkPublishableKeyConfigured,
  registerKoryxaTokenGetter,
} from "@/lib/koryxa-auth";
import type { AuthIdentity } from "@/types/vera";

interface KoryxaUserControlProps {
  identity: AuthIdentity | null;
  onSessionChange?: (signedIn: boolean) => void;
}

function SignInButton() {
  function handleSignIn(e: React.MouseEvent<HTMLAnchorElement>) {
    e.preventDefault();
    window.location.href = getKoryxaSignInUrl(window.location.href);
  }

  return (
    <a
      href={getKoryxaSignInUrl()}
      onClick={handleSignIn}
      className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-[#1D4ED8] px-3.5 text-xs font-semibold text-white shadow-xs transition hover:bg-[#1E40AF]"
    >
      <LogIn size={14} aria-hidden="true" />
      <span>Connexion</span>
    </a>
  );
}

function ClerkUserControl({
  onSessionChange,
}: {
  onSessionChange?: (signedIn: boolean) => void;
}) {
  const { isLoaded, isSignedIn, getToken } = useAuth();

  useEffect(() => {
    registerKoryxaTokenGetter(async () => {
      try {
        return await getToken();
      } catch {
        return null;
      }
    });
    return () => registerKoryxaTokenGetter(null);
  }, [getToken]);

  useEffect(() => {
    if (isLoaded && onSessionChange) {
      onSessionChange(Boolean(isSignedIn));
    }
  }, [isLoaded, isSignedIn, onSessionChange]);

  if (!isLoaded) {
    return (
      <div
        aria-hidden="true"
        className="size-9 animate-pulse rounded-full bg-slate-200"
      />
    );
  }

  if (isSignedIn) {
    return (
      <div className="flex min-h-[40px] items-center">
        <UserButton
          appearance={{
            elements: {
              avatarBox: "size-9 ring-2 ring-slate-200/80",
            },
          }}
        />
      </div>
    );
  }

  return <SignInButton />;
}

export function KoryxaUserControl({
  identity,
  onSessionChange,
}: KoryxaUserControlProps) {
  if (isClerkPublishableKeyConfigured()) {
    return <ClerkUserControl onSessionChange={onSessionChange} />;
  }

  if (identity?.authenticated) {
    return (
      <div className="inline-flex min-h-[40px] items-center gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/70 px-3 text-xs font-semibold text-emerald-800">
        <UserCheck size={14} aria-hidden="true" />
        <span>Compte KORYXA</span>
      </div>
    );
  }

  return <SignInButton />;
}
