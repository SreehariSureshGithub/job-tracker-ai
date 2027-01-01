"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useSettings } from "@/components/settings-context";

/**
 * Settings is a window over the app; an old /settings link opens it over the dashboard. Connecting Gmail comes back here
 * as /settings?gmail=<code>, which opens the Gmail section with a message; replacing the address drops the code. The
 * sending address for invitations does the same with ?sending=<code> and the People section.
 */
export default function SettingsPage() {
  const settings = useSettings();
  const router = useRouter();
  useEffect(() => {
    // read here rather than with useSearchParams, which would need a Suspense boundary around the page
    const query = new URLSearchParams(window.location.search);
    const gmail = query.get("gmail");
    const sending = query.get("sending");
    router.replace("/");
    if (gmail) settings.open("gmail", gmail);
    else if (sending) settings.open("people", sending);
    else settings.open("account");
  }, [router, settings]);
  return null;
}
