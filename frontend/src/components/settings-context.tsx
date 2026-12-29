"use client";

import { createContext, useContext } from "react";

export type SettingsSection = "account" | "appearance" | "gmail" | "ai" | "people";

export const SettingsContext = createContext<{ open: (section?: SettingsSection, gmailNotice?: string) => void } | null>(null);

/** Open the Settings window (a modal over the current page) at a section. `gmailNotice`: a `?gmail=` code to explain. */
export function useSettings() {
  const v = useContext(SettingsContext);
  if (!v) throw new Error("useSettings must be used inside <SettingsProvider>");
  return v;
}
