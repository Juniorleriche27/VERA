import type { Metadata } from "next";
import { ClerkProvider } from "@clerk/nextjs";
import { Fira_Code, Fira_Sans } from "next/font/google";
import "./globals.css";

const firaSans = Fira_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-sans",
  display: "swap",
});

const firaCode = Fira_Code({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "VERA — Moteur d'analyse de données",
  description:
    "Importez vos fichiers Excel, CSV ou Google Sheets et obtenez des analyses fiables, des prévisions et des réponses vérifiées.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const publishableKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY?.trim();
  const signInUrl =
    process.env.NEXT_PUBLIC_CLERK_SIGN_IN_URL ||
    "https://accounts.koryxa.fr/sign-in";
  const signUpUrl =
    process.env.NEXT_PUBLIC_CLERK_SIGN_UP_URL ||
    "https://accounts.koryxa.fr/sign-up";

  const content = (
    <html lang="fr" className={`${firaSans.variable} ${firaCode.variable}`}>
      <body>{children}</body>
    </html>
  );

  if (!publishableKey) {
    return content;
  }

  return (
    <ClerkProvider
      publishableKey={publishableKey}
      signInUrl={signInUrl}
      signUpUrl={signUpUrl}
    >
      {content}
    </ClerkProvider>
  );
}
