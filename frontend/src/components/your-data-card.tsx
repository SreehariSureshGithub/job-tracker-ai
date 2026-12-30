"use client";

import { useState } from "react";
import { Download } from "lucide-react";

import { useUser } from "@/components/auth-gate";
import { ConfirmByAddress } from "@/components/confirm-by-address";
import { PrivacyLink } from "@/components/privacy-link";
import { Button } from "@/components/ui/button";
import { ApiError, api } from "@/lib/api";
import { todayLocal } from "@/lib/format";
import { announceSignedOut, leavePage, stayOnPage } from "@/lib/session";

/** The zip goes through api(), so that a tab left over from another person is refused like everywhere else. */
function DownloadButton() {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setFailure(null);
    try {
      const url = URL.createObjectURL(await api<Blob>("/account/export", { blob: true }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `appltrack-data-${todayLocal()}.zip`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (e) {
      setFailure((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-2">
      <Button type="button" variant="outline" className="w-fit" disabled={busy} focusableWhenDisabled onClick={() => void download()}>
        <Download aria-hidden /> {busy ? "Preparing…" : "Download my data"}
      </Button>
      {failure && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          Could not download: {failure}
        </p>
      )}
    </div>
  );
}

/** Settings, Account: take everything away, or delete it all. */
export function YourDataCard() {
  const user = useUser();
  const [deleting, setDeleting] = useState(false);

  async function deleteAccount(confirm: string) {
    stayOnPage(true); // the sessions end before the answer arrives
    try {
      const r = await api<{ permission_withdrawn: boolean | null }>("/account/delete", { method: "POST", body: { confirm } });
      stayOnPage(false);
      announceSignedOut();
      leavePage(r.permission_withdrawn === false ? "/login?deleted=check" : "/login?deleted=done");
    } catch (e) {
      stayOnPage(false);
      if (e instanceof ApiError && e.status === 401) return leavePage("/login");
      throw e;
    }
  }

  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Your data</h3>
      <p className="text-[0.8125rem]">A zip file with your applications, their history, the mail summaries and your settings.</p>
      <DownloadButton />
      {user?.role === "member" && (
        <>
          <p className="border-t pt-3 text-[0.8125rem]">You can delete your account and everything the app holds about you.</p>
          <Button variant="destructive" className="w-fit" onClick={() => setDeleting(true)}>
            Delete my account…
          </Button>
        </>
      )}
      <PrivacyLink className="meta">How your data is handled</PrivacyLink>
      <ConfirmByAddress
        open={deleting}
        onClose={() => setDeleting(false)}
        title="Delete your account?"
        description="Your applications, history, notes, settings, Gmail permission and Gemini key are deleted. This cannot be undone. To use the app again you need a new invitation."
        address={user?.email ?? ""}
        action="Delete my account"
        busyLabel="Deleting…"
        onConfirm={deleteAccount}
      >
        <div className="grid gap-2 rounded-md bg-muted p-3">
          <p>You may want a copy first.</p>
          <DownloadButton />
        </div>
      </ConfirmByAddress>
    </section>
  );
}
