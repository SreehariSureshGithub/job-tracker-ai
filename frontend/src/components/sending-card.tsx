"use client";

import { useRef, useState } from "react";
import { CheckCircle2, TriangleAlert } from "lucide-react";

import { useUser } from "@/components/auth-gate";
import { PermissionsLink } from "@/components/settings-view";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { API_URL, api } from "@/lib/api";
import { loadGmail } from "@/lib/gmail-status";
import { APP_HOST } from "@/lib/site";
import { cn } from "@/lib/utils";

/** The Google account that invitation e-mails go out from. `also_used_by`: who else that account is in this app. */
export type Sending = {
  state: "off" | "on" | "stopped";
  email: string | null;
  connected_at: string | null;
  also_used_by: null | "you" | "person";
};

/** What came of the last try to send somebody the invitation. */
export type Invitation = { state: "sent" | "not_sent" | "unclear"; at: string; reason: string | null };

const REASONS: Record<string, string> = {
  stopped: "Sending has stopped. Connect the address again.",
  unreachable: "Google could not be reached. Try again later.",
  refused: "Google did not accept the e-mail.",
  limit: "The limit of 50 e-mails in 24 hours is reached. Try again later.",
  too_soon: "An e-mail went to this address less than 10 minutes ago. Wait a little, then send it again.",
  address: "ApplTrack cannot write an e-mail to this address. Send them the link yourself.",
};

export const UNCLEAR =
  "Not sure if the e-mail was sent. Look in the Sent folder of the sending address before you send it again.";

export const notSent = (i: Invitation) => ["E-mail not sent.", REASONS[i.reason ?? ""]].filter(Boolean).join(" ");

/** What `/settings?sending=<code>` says after the round trip to Google. */
function noticeText(code: string): React.ReactNode {
  switch (code) {
    case "connected":
      return "The sending address is connected.";
    case "cancelled":
      return "The address was not connected, because the request was cancelled.";
    case "not_granted":
      return "The address was not connected, because the permission to send was not given. Try again and allow sending e-mail on Google’s screen.";
    case "expired":
      return "The request expired. Please try again.";
    case "no_refresh_token":
      return (
        <>
          Google did not return a lasting permission. Remove ApplTrack in that Google account, then connect it again. If the
          account also reads Gmail for ApplTrack, that ends too.
          <PermissionsLink />
        </>
      );
    default:
      return "The address could not be connected. Please try again.";
  }
}

/** What came of a test or a disconnect. `state`: of the sending address then; once that changes, it is out of date. */
export type Result = { text: React.ReactNode; bad?: boolean; state: Sending["state"] };

/** Settings, People: which Google account the invitations are sent from. Only for a backend that can send them. */
export function SendingCard({
  sending,
  setSending,
  notice,
  clearNotice,
  result: last,
  setResult,
}: {
  sending: Sending;
  setSending: (s: Sending) => void;
  notice: string | null;
  clearNotice: () => void;
  /** kept by the section, which drops it when something else is done there */
  result: Result | null;
  setResult: (r: Result | null) => void;
}) {
  const user = useUser();
  const [stateAtFirst] = useState(sending.state); // the one that the notice is about
  const result = last?.state === sending.state ? last : null;
  const [testing, setTesting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const disconnectRef = useRef<HTMLButtonElement>(null);
  const connectRef = useRef<HTMLAnchorElement>(null);

  async function test() {
    if (testing) return;
    setTesting(true);
    setResult(null);
    clearNotice();
    try {
      const r = await api<{ invitation: Invitation; sending: Sending }>("/people/sending/test", { method: "POST" });
      setSending(r.sending);
      // the button just used is gone then. One frame later than the Settings window, which takes the lost focus itself
      if (r.sending.state !== "on") requestAnimationFrame(() => requestAnimationFrame(() => connectRef.current?.focus()));
      const state = r.sending.state;
      if (r.invitation.state === "sent") setResult({ state, text: `Test e-mail sent to ${user?.email}.` });
      else if (r.invitation.state === "unclear") setResult({ state, text: UNCLEAR });
      // that sending has stopped is what the card itself says then
      else setResult({ state, bad: true, text: r.invitation.reason === "stopped" ? "The test e-mail was not sent." : notSent(r.invitation) });
    } catch (e) {
      setResult({ state: sending.state, bad: true, text: (e as Error).message });
    } finally {
      setTesting(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    setFailure(null);
    try {
      const r = await api<{ sending: Sending; withdrawn: boolean }>("/people/sending/disconnect", { method: "POST" });
      clearNotice();
      if (sending.also_used_by === "you") void loadGmail(0); // Google may have ended that connection with it
      setResult({
        state: r.sending.state,
        text: r.withdrawn ? (
          "Disconnected. ApplTrack sends no more invitation e-mails."
        ) : (
          <>
            Disconnected, and ApplTrack sends no more invitation e-mails. But Google did not confirm that the permission was
            removed. You can remove it in that Google account.
            <PermissionsLink />
          </>
        ),
      });
      setSending(r.sending);
      setConfirming(false);
    } catch (e) {
      setFailure((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const connect = (
    <a ref={connectRef} href={`${API_URL}/auth/connect-sending`} className={cn(buttonVariants(), "w-fit")}>
      Connect sending address
    </a>
  );
  const warning = (
    <p className="meta [overflow-wrap:anywhere]">
      Google shows its warning here too: press &ldquo;Advanced&rdquo;, then &ldquo;Go to {APP_HOST} (unsafe)&rdquo;.
    </p>
  );
  const disconnectButton = (
    <Button
      ref={disconnectRef}
      variant="outline"
      disabled={testing}
      aria-label="Disconnect the sending address"
      onClick={() => {
        setFailure(null);
        setConfirming(true);
      }}
    >
      Disconnect
    </Button>
  );

  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Invitation e-mails</h3>
      {notice && sending.state === stateAtFirst && (
        <div role="status" className="rounded-md bg-muted p-3 text-[0.8125rem] [overflow-wrap:anywhere]">
          {noticeText(notice)}
        </div>
      )}
      {sending.state === "off" && (
        <>
          <p className="text-[0.8125rem]">
            ApplTrack can e-mail the invitation when you add a person. Choose the Google account it is sent from: any one will do. ApplTrack
            may then send from it, but not read its mail.
          </p>
          {warning}
          {connect}
        </>
      )}
      {sending.state === "on" && (
        <>
          <p className="flex min-w-0 items-start gap-2 text-[0.8125rem]">
            <CheckCircle2 aria-hidden className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              Sent from <strong>{sending.email}</strong>
            </span>
          </p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" className="data-disabled:opacity-50" disabled={testing} focusableWhenDisabled onClick={() => void test()}>
              {testing ? "Sending…" : "Send me a test e-mail"}
            </Button>
            {disconnectButton}
          </div>
        </>
      )}
      {sending.state === "stopped" && (
        <>
          <p className="flex items-start gap-2 rounded-md bg-amber-500/10 p-3 text-[0.8125rem] text-amber-900 dark:text-amber-200">
            <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              Sending has stopped. Connect the address again.{" "}
              <strong className="block">{sending.email}</strong>
            </span>
          </p>
          {warning}
          <div className="flex flex-wrap gap-2">
            {connect}
            {disconnectButton}
          </div>
        </>
      )}
      {/* always there, so that a screen reader says what comes into it */}
      <div role="status" className={cn("text-[0.8125rem] [overflow-wrap:anywhere]", (!result || result.bad) && "absolute")}>
        {result && !result.bad && result.text}
      </div>
      {result?.bad && (
        <p role="alert" className="text-sm text-red-700 [overflow-wrap:anywhere] dark:text-red-300">
          {result.text}
        </p>
      )}

      <Dialog open={confirming} onOpenChange={(next) => !busy && setConfirming(next)}>
        <DialogContent
          showCloseButton={false}
          overlayProps={{ forceRender: true }}
          // once disconnected, the button that opened this is gone: go to "Connect sending address" instead
          finalFocus={() => (disconnectRef.current?.isConnected ? disconnectRef.current : connectRef.current)}
        >
          <DialogHeader>
            <DialogTitle>Disconnect the sending address?</DialogTitle>
            <DialogDescription className="[overflow-wrap:anywhere]">
              ApplTrack will send no more invitation e-mails from {sending.email}. You can connect an address again at any time.
            </DialogDescription>
          </DialogHeader>
          {sending.also_used_by === "you" && (
            <p>
              <strong>This is also the Gmail that ApplTrack reads for you.</strong> Disconnecting can stop that as well. You would then have
              to connect Gmail again.
            </p>
          )}
          {sending.also_used_by === "person" && (
            <p>
              <strong>Somebody on your list signs in with this account.</strong> If they have connected Gmail, disconnecting can stop that as
              well. They would then have to connect it again.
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
              {busy ? "Disconnecting…" : "Disconnect"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
