"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useSettings } from "@/components/settings-context";

/** Settings is a window over the app; an old /settings link opens it over the dashboard. */
export default function SettingsPage() {
  const settings = useSettings();
  const router = useRouter();
  useEffect(() => {
    router.replace("/");
    settings.open("account");
  }, [router, settings]);
  return null;
}
