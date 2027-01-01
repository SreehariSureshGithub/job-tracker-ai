"use client";

import { useEffect, useRef, useState } from "react";
import { CheckCircle2, CircleSlash, TriangleAlert } from "lucide-react";
import { toast } from "sonner";

import { Avatar, ThemeSwitch } from "@/components/account-menu";
import { useDemoReset } from "@/components/demo-banner";
import { useJoining, useSignOut, useUser } from "@/components/auth-gate";
import { GoogleWarning } from "@/components/google-warning";
import { ImportCard } from "@/components/import-card";
import { PrivacyLink } from "@/components/privacy-link";
import { useSync } from "@/components/sync-provider";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { formatDate } from "@/lib/format";
import { type GmailStatus, connectUrl, loadGmail, retryGmail, setGmailStatus, useGmail } from "@/lib/gmail-status";
import { cn } from "@/lib/utils";

const PERMISSIONS_URL = "https://myaccount.google.com/permissions";

/** What `/settings?gmail=<code>` says after the round trip to Google. */
export function noticeText(code: string, expected: string | undefined, owner = false): React.ReactNode {
  const account = expected ?? "the expected address";
  switch (code) {
    case "connected":
      return "Gmail is connected.";
    case "cancelled":
      return "Gmail was not connected, because the request was cancelled.";
    case "not_ticked":
      return "Gmail was not connected, because read access was not ticked. Try again and tick the Gmail permission on Google’s screen.";
    case "wrong_account":
      return `That was a different account. Connect ${account}. Nothing was saved, and the permission for the other account was removed.`;
    case "wrong_account_not_withdrawn":
      return (
        <>
          That was a different account. Connect {account}. Nothing was saved, but Google did not confirm that the
          permission was removed. You can remove it in that account.
          {owner && " But keep it if that account is your sending address: without it no invitation e-mails go out."}
          <PermissionsLink />
        </>
      );
    case "no_refresh_token":
      return (
        <>
          Google did not return a lasting permission. Remove ApplTrack in your Google account, then connect again.
          <PermissionsLink />
        </>
      );
    case "expired":
      return "The request expired. Please try again.";
    default:
      return "Gmail could not be connected. Please try again.";
  }
}

export function PermissionsLink() {
  return (
    <a href={PERMISSIONS_URL} target="_blank" rel="noreferrer" className="flex min-h-11 w-fit items-center font-medium underline underline-offset-2 md:min-h-0">
      Google account permissions
    </a>
  );
}

/** Connect (or reconnect) Gmail. The demo has no Google to go to, so it asks its backend and syncs the sample mail. */
function ConnectGmail({ label, ref, onConnected }: { label: string; ref: React.Ref<HTMLElement>; onConnected: () => void }) {
  const { link } = useGmail();
  const { syncNow } = useSync();
  const [busy, setBusy] = useState(false);

  async function connectDemo() {
    setBusy(true);
    try {
      await api("/gmail/connect", { method: "POST" });
      await loadGmail(0);
      onConnected();
      void syncNow();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (DEMO && link)
    return (
      <Button ref={ref as React.Ref<HTMLButtonElement>} className="w-fit" disabled={busy} focusableWhenDisabled onClick={() => void connectDemo()}>
        {label}
      </Button>
    );
  return (
    <a ref={ref as React.Ref<HTMLAnchorElement>} href={connectUrl(link)} className={cn(buttonVariants(), "w-fit")}>
      {label}
    </a>
  );
}

export function GmailCard({ notice, clearNotice }: { notice?: string | null; clearNotice?: () => void }) {
  const { status, error } = useGmail();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const disconnectRef = useRef<HTMLButtonElement>(null);
  const joining = useJoining();
  const role = useUser()?.role;
  const member = role === "member";
  const connectRef = useRef<HTMLElement>(null);

  useEffect(() => void loadGmail(0), []);

  async function disconnect() {
    setBusy(true);
    setFailure(null);
    try {
      setGmailStatus(await api<GmailStatus>("/gmail/disconnect", { method: "POST" }));
      clearNotice?.();
      setConfirming(false);
    } catch (e) {
      setFailure((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  // `state` is missing on the backend that cannot disconnect yet
  const reconnect = status && !status.connected && (status.state ? status.state === "reconnect" : status.reconnect_required);
  const off = status?.state === "disconnected" || status?.state === "not_connected";
  const unreachable = status && !status.connected && !reconnect && !off;
  // the demo connects without leaving the page: the button just used is gone, so go to the one that took its place
  const focusDisconnect = () => requestAnimationFrame(() => disconnectRef.current?.focus());
  const disconnectButton = status?.state && (
    <Button ref={disconnectRef} variant="outline" className="w-fit" onClick={() => setConfirming(true)}>
      Disconnect Gmail
    </Button>
  );

  return (
    <>
      <section className="surface grid min-w-0 gap-3 p-4">
        <h3 className="section-title">Connection</h3>
        {notice && (
          <div role="status" className="rounded-md bg-muted p-3 text-[0.8125rem] [overflow-wrap:anywhere]">
            {noticeText(notice, status?.expected_email, role === "owner")}
          </div>
        )}
        {error && (
          <>
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              Could not check Gmail: {error}
            </p>
            <Button variant="outline" className="w-fit" onClick={retryGmail}>
              Retry
            </Button>
          </>
        )}
        {!status && !error && <Skeleton className="h-12 w-full" />}
        {status?.connected && (
          <>
            <p className="flex min-w-0 items-start gap-2 text-[0.8125rem]">
              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                Connected as <strong>{status.email}</strong> (read-only)
              </span>
            </p>
            <p className="meta">
              Mailbox: {status.messages_total?.toLocaleString()} messages in {status.threads_total?.toLocaleString()} threads.
            </p>
            {disconnectButton}
          </>
        )}
        {status && off && (
          <>
            <p className="flex items-start gap-2 text-[0.8125rem]">
              <CircleSlash className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <span>
                Gmail not connected{status.since ? ` since ${formatDate(status.since)}` : ""}
              </span>
            </p>
            {status.reminders_paused_on && (
              <p className="meta">Follow-up reminders and “Ghosted” are paused since {formatDate(status.reminders_paused_on)}.</p>
            )}
            {status.withdrawn === false && (
              <div className="text-[0.8125rem]">
                Google did not confirm that the access was removed. You can remove it in your Google account.
                <PermissionsLink />
              </div>
            )}
            {!DEMO && <GoogleWarning />}
            <ConnectGmail ref={connectRef} label="Connect Gmail" onConnected={focusDisconnect} />
          </>
        )}
        {reconnect && (
          <>
            <p className="flex items-start gap-2 rounded-md bg-amber-500/10 p-3 text-[0.8125rem] text-amber-900 dark:text-amber-200">
              <TriangleAlert className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                Gmail needs to be reconnected. Google test-mode tokens expire after about 7 days, or the access was
                revoked. <span className="opacity-75">({status.reason})</span>
              </span>
            </p>
            {!DEMO && <GoogleWarning />}
            <div className="flex flex-wrap gap-2">
              <ConnectGmail ref={connectRef} label="Reconnect Gmail" onConnected={focusDisconnect} />
              {disconnectButton}
            </div>
          </>
        )}
        {unreachable && (
          <>
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              {status.reason}
            </p>
            {/* disconnecting has to work exactly when Google cannot be reached */}
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" className="w-fit" onClick={retryGmail}>
                Retry
              </Button>
              {disconnectButton}
            </div>
          </>
        )}

        <Dialog open={confirming} onOpenChange={(next) => !busy && setConfirming(next)}>
          <DialogContent
            showCloseButton={false}
            overlayProps={{ forceRender: true }}
            // the button that opened this is gone once disconnected: go to "Connect Gmail" instead
            finalFocus={() => (disconnectRef.current?.isConnected ? disconnectRef.current : connectRef.current)}
          >
            <DialogHeader>
              <DialogTitle>Disconnect Gmail?</DialogTitle>
              <DialogDescription>
                ApplTrack will stop reading your Gmail. Your account, applications and history stay. You can connect again
                at any time.
              </DialogDescription>
            </DialogHeader>
            {status?.also_sends && (
              <p>
                <strong>This is also your sending address.</strong> Disconnecting can stop the invitation e-mails as well. You would then
                have to connect the address again in People.
              </p>
            )}
            {failure && (
              <p role="alert" className="text-sm text-red-700 dark:text-red-300">
                Could not disconnect: {failure}
              </p>
            )}
            <DialogFooter>
              <DialogClose render={<Button variant="outline" />} disabled={busy}>
                Cancel
              </DialogClose>
              <Button variant="destructive" disabled={busy} focusableWhenDisabled onClick={() => void disconnect()}>
                {busy ? "Disconnecting…" : "Disconnect Gmail"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </section>
      {joining && member && status?.connected && (
        <section className="surface grid min-w-0 gap-3 p-4">
          <h3 className="section-title">Import older mail</h3>
          <ImportCard />
        </section>
      )}
    </>
  );
}

export function AccountSection() {
  const user = useUser();
  const { signOut, busy: signingOut } = useSignOut();
  const demo = useDemoReset();
  const joining = useJoining();
  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Signed in as</h3>
      <div className="flex min-w-0 flex-wrap items-center gap-3">
        <Avatar size={40} />
        <div className="grid min-w-[10rem] flex-1 leading-tight">
          <span className="truncate text-sm font-medium">{user?.name || "Signed in"}</span>
          <span className="meta [overflow-wrap:anywhere]">{user?.email}</span>
        </div>
        {DEMO ? (
          <Button variant="outline" size="sm" className="h-11 w-full shrink-0 sm:w-auto md:h-8" disabled={demo.busy} onClick={() => void demo.reset()}>
            Reset demo data
          </Button>
        ) : (
          <Button variant="outline" size="sm" className="h-11 w-full shrink-0 sm:w-auto md:h-8" disabled={signingOut} onClick={() => void signOut()}>
            {signingOut ? "Signing out…" : "Sign out"}
          </Button>
        )}
      </div>
      {joining && user?.welcome && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
          <p className="text-[0.8125rem]">You have not finished setting up.</p>
          <a href="/welcome" className={cn(buttonVariants(), "w-fit")}>
            Continue setup
          </a>
        </div>
      )}
      {!joining && <PrivacyLink className="meta" />}
    </section>
  );
}

export function AppearanceSection() {
  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Theme</h3>
      <ThemeSwitch className="max-w-sm" />
      <p className="meta">System follows your computer&apos;s light or dark setting.</p>
    </section>
  );
}
