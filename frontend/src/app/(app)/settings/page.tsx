"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useSettings } from "@/components/settings-context";

/**
 * Settings is a window over the app; an old /settings link opens it over the dashboard. Connecting Gmail comes back here
 * as /settings?gmail=<code>, which opens the Gmail section with a message; replacing the address drops the code.
 */
export default function SettingsPage() {
  const settings = useSettings();
  const router = useRouter();
  useEffect(() => {
    // read here rather than with useSearchParams, which would need a Suspense boundary around the page
    const code = new URLSearchParams(window.location.search).get("gmail");
    router.replace("/");
    if (code) settings.open("gmail", code);
    else settings.open("account");
  }, [router, settings]);
  return null;
}
