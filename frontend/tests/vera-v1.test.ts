import test from "node:test";
import assert from "node:assert/strict";
import {
  formatExactFr,
  formatNumberFr,
  formatPercentFr,
  sourceLabelFr,
} from "../lib/format-fr";
import { getKoryxaSignInUrl, getKoryxaSignUpUrl } from "../lib/koryxa-auth";

test("French number formatting handles large amounts and percentages cleanly", () => {
  assert.equal(formatNumberFr(null), "—");
  assert.match(formatNumberFr(1_500_000), /1,5 M/);
  assert.equal(formatPercentFr(12.4), "+12,4 %");
  assert.equal(formatPercentFr(-8.5), "-8,5 %");
  assert.equal(formatExactFr(42), "42");
});

test("Source labels map cleanly to French UI strings", () => {
  assert.equal(sourceLabelFr("xlsx"), "Excel (.xlsx)");
  assert.equal(sourceLabelFr("csv"), "Fichier CSV");
  assert.equal(sourceLabelFr("google_sheets"), "Google Sheets");
  assert.equal(sourceLabelFr("demo"), "Jeu d'exemple");
});

test("KORYXA Identity auth URLs point to accounts.koryxa.fr with redirect_url", () => {
  const signIn = getKoryxaSignInUrl("https://vera.koryxa.fr/");
  const signUp = getKoryxaSignUpUrl("https://vera.koryxa.fr/");
  assert.equal(
    signIn,
    "https://accounts.koryxa.fr/sign-in?redirect_url=https%3A%2F%2Fvera.koryxa.fr%2F"
  );
  assert.equal(
    signUp,
    "https://accounts.koryxa.fr/sign-up?redirect_url=https%3A%2F%2Fvera.koryxa.fr%2F"
  );
});
