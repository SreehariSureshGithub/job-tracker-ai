"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useJoining } from "@/components/auth-gate";
import { ConfirmByAddress } from "@/components/confirm-by-address";
import { type Invitation, type Result, type Sending, SendingCard, UNCLEAR, notSent } from "@/components/sending-card";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { dayKey, formatDate, formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

/** GET /people: who may sign in, and nothing about anybody's applications. */
type Person = {
  id: string;
  email: string;
  role: "owner" | "member";
  status: "invited" | "active" | "blocked";
  invited_at: string | null;
  joined_at: string | null;
  last_sign_in_at: string | null;
  /** the last try to e-mail the invitation; null: none was made. Missing: a backend that cannot send e-mail */
  invitation?: Invitation | null;
  /** this person's Google account is the sending address */
  sends_invitations?: boolean;
};

type People = { people: Person[]; sending?: Sending; invitation_text?: string };

const STATE: Record<Person["status"], { label: string; cls: string }> = {
  invited: { label: "Invited", cls: "bg-muted text-muted-foreground" },
  active: { label: "Active", cls: "bg-emerald-500/10 text-emerald-800 dark:text-emerald-300" },
  blocked: { label: "Blocked", cls: "bg-red-500/10 text-red-800 dark:text-red-300" },
};

function history(p: Person): string {
  const on = (ts: string) => formatDate(dayKey(ts));
  const lines = [
    p.joined_at ? `Joined ${on(p.joined_at)}` : p.invited_at ? `Invited ${on(p.invited_at)}, not signed in yet` : "Not signed in yet",
  ];
  if (p.last_sign_in_at) lines.push(`Last sign-in ${formatDateTime(p.last_sign_in_at)}`);
  return lines.join(" · ");
}

/** The last try to send the invitation, for a person who has not joined. */
function invitationLine(i: Invitation): string {
  if (i.state === "sent") return `Invitation sent ${formatDate(dayKey(i.at))}`;
  return i.state === "unclear" ? UNCLEAR : notSent(i);
}

/** Invited, and neither joined nor blocked: only these can be sent the invitation. */
const waiting = (p: Person) => p.role !== "owner" && p.status === "invited";

/** What the form says once somebody is on the list. */
function addedLine(p: Person): string {
  if (!p.invitation) return `${p.email} is added. Now send them the link yourself.`;
  if (p.invitation.state === "sent") return `${p.email} is added, and the invitation is sent.`;
  return `${p.email} is added. ${invitationLine(p.invitation)}`;
}

/** Settings, People: for the owner only (the server checks that itself). `notice`: what came of connecting the sending address. */
export function PeopleSection({ notice, clearNotice }: { notice: string | null; clearNotice: () => void }) {
  const [people, setPeople] = useState<Person[] | null>(null);
  // undefined: a backend that cannot send e-mail. Everything here is then as it was before
  const [sending, setSending] = useState<Sending>();
  const [text, setText] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [added, setAdded] = useState<Person | null>(null);
  const [mailing, setMailing] = useState<string | null>(null);
  /** `at`: a person's row by id, or "form" */
  const [error, setError] = useState<{ at: string; text: string } | null>(null);
  const changes = useRef(0); // a list asked for before the latest change is out of date
  const [loadError, setLoadError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [blocking, setBlocking] = useState<Person | null>(null);
  const [removing, setRemoving] = useState<Person | null>(null);
  const removable = useJoining();
  // where the focus goes once a row is gone: the same button of the row next to it
  const neighbour = useRef<HTMLElement | null>(null);
  const removeButton = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const fetchList = useCallback(async () => {
    const asked = ++changes.current;
    const r = await api<People>("/people");
    if (asked !== changes.current) return;
    setPeople(r.people);
    setSending(r.sending);
    setText(r.invitation_text ?? "");
    setLoadError(null);
  }, []);
  const load = useCallback(() => {
    fetchList().catch((e: Error) => setLoadError(e.message));
  }, [fetchList]);
  useEffect(() => load(), [load]);
  /** What the sending address is to others, and whether it still works, can change with the list. */
  const refresh = () => {
    if (sending) fetchList().catch(() => {});
  };

  /**
   * What the card of the sending address says about something earlier goes when something new is done. Once that has been
   * answered, not at the press: the list moves up, and the second press of a double click would meet another button.
   */
  const quiet = () => {
    clearNotice();
    setResult(null);
  };

  const put = (p: Person) => {
    changes.current++;
    setPeople((list) => (list ?? []).map((x) => (x.id === p.id ? p : x)));
  };

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const address = email.trim();
    if (!address || adding) return;
    setAdding(true);
    setAddError(null);
    setAdded(null);
    try {
      const p = await api<Person>("/people", { method: "POST", body: { email: address } });
      changes.current++;
      setPeople((list) => [...(list ?? []), p]);
      setEmail("");
      if (p.invitation === undefined) toast.success("Added. Now send them the link yourself.");
      else setAdded(p);
      refresh();
    } catch (err) {
      const invalid = err instanceof ApiError && err.status === 422;
      setAddError(invalid ? "That does not look like an e-mail address." : (err as Error).message);
    } finally {
      quiet();
      setAdding(false);
    }
  }

  async function remove(p: Person, confirm: string) {
    const r = await api<{ permission_may_remain?: boolean }>(`/people/${p.id}/remove`, { method: "POST", body: { confirm } });
    changes.current++;
    setPeople((list) => (list ?? []).filter((x) => x.id !== p.id));
    setRemoving(null);
    quiet();
    if (added?.id === p.id) setAdded(null);
    refresh();
    toast.success("Removed, together with their data.");
    if (r.permission_may_remain)
      toast.warning(`Google did not confirm that the Gmail permission is gone. Ask ${p.email} to remove it at myaccount.google.com/permissions.`, {
        duration: Infinity,
        closeButton: true,
      });
  }

  async function sendAgain(p: Person) {
    if (mailing) return;
    setMailing(p.id);
    // no line of this row goes before the answer: the buttons would move, and a double click would meet "Remove"
    try {
      put(await api<Person>(`/people/${p.id}/invitation`, { method: "POST" }));
      setError(null);
    } catch (e) {
      setError({ at: p.id, text: (e as Error).message });
    } finally {
      quiet();
      setAdded(null);
      setMailing(null);
      refresh();
    }
  }

  async function copyText(p: Person, at: string) {
    try {
      await navigator.clipboard.writeText(text.replaceAll("{address}", () => p.email));
      setError(null);
      toast.success("Invitation text copied. Send it to them yourself.");
    } catch {
      setError({ at, text: "Could not copy the text. Allow this site to use the clipboard, then try again." });
    }
  }

  async function change(p: Person, action: "block" | "unblock") {
    setBusy(true);
    setFailure(null);
    try {
      put(await api<Person>(`/people/${p.id}/${action}`, { method: "POST" }));
      setBlocking(null);
    } catch (e) {
      // the block dialog says it where the button is; unblocking has no dialog
      if (action === "block") setFailure((e as Error).message);
      else toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!people && !loadError)
    return (
      <>
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-28 w-full" />
      </>
    );
  const on = sending?.state === "on";
  // the text to send by hand, for whom no e-mail can go out
  const copyButton = (p: Person, at = p.id) =>
    sending &&
    text &&
    (!on || p.invitation?.reason === "address") && (
      <Button variant="outline" aria-label={`Copy invitation text for ${p.email}`} onClick={() => void copyText(p, at)}>
        Copy invitation text
      </Button>
    );
  return (
    <>
      {sending && (
        <SendingCard
          sending={sending}
          setSending={(s) => {
            changes.current++;
            setSending(s);
          }}
          notice={notice}
          clearNotice={clearNotice}
          result={result}
          setResult={setResult}
        />
      )}
      <section className="surface grid min-w-0 gap-3 p-4">
        <h3 className="section-title">
          <label htmlFor="invite-email">Add a person</label>
        </h3>
        <form onSubmit={add} noValidate className="flex min-w-0 flex-wrap items-center gap-2">
          <Input
            id="invite-email"
            type="email"
            autoComplete="off"
            placeholder="name@gmail.com"
            value={email}
            aria-invalid={!!addError}
            aria-describedby={addError ? "invite-error" : undefined}
            onChange={(e) => {
              setEmail(e.target.value);
              setAddError(null);
              setAdded(null);
            }}
            className="min-w-0 flex-1 basis-48"
          />
          <Button type="submit" className="data-disabled:opacity-50" disabled={adding || !email.trim()} focusableWhenDisabled>
            {adding ? "Adding…" : "Add"}
          </Button>
        </form>
        {addError && (
          <p id="invite-error" role="alert" className="text-sm text-red-700 dark:text-red-300">
            {addError}
          </p>
        )}
        {/* always there, so that a screen reader says what comes into it */}
        <p role="status" className={cn("text-[0.8125rem] [overflow-wrap:anywhere]", !added && "absolute")}>
          {added && addedLine(added)}
        </p>
        {added && copyButton(added) && <div>{copyButton(added, "form")}</div>}
        {added && error?.at === "form" && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {error.text}
          </p>
        )}
        {on ? (
          <p className="meta">They get an e-mail with the link.</p>
        ) : (
          people && (
            <p className="meta [overflow-wrap:anywhere]">
              No e-mail is sent. Send them the link yourself: <span className="font-medium text-foreground">{window.location.origin}</span>
            </p>
          )
        )}
      </section>

      <section className="surface grid min-w-0 gap-2 p-4">
        <h3 className="section-title">Who can sign in</h3>
        {loadError && (
          <>
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              Could not load the list: {loadError}
            </p>
            <Button variant="outline" className="w-fit" onClick={load}>
              Retry
            </Button>
          </>
        )}
        {people && (
          <ul className="grid min-w-0 divide-y">
            {people.map((p) => (
              <li key={p.id} className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 py-3 first:pt-1 last:pb-0">
                <div className="grid min-w-0 flex-1 basis-56 gap-1">
                  <span className="text-sm font-medium [overflow-wrap:anywhere]">{p.email}</span>
                  <span className="flex flex-wrap items-center gap-1.5 text-xs">
                    <span className={cn("rounded-full px-2 py-0.5 font-medium", STATE[p.status].cls)}>{STATE[p.status].label}</span>
                    {p.role === "owner" && <span className="rounded-full bg-primary/10 px-2 py-0.5 font-medium text-primary">Owner</span>}
                  </span>
                  <span className="meta">{history(p)}</span>
                  {waiting(p) && (
                    <span
                      role="status"
                      className={cn(
                        "text-xs [overflow-wrap:anywhere]",
                        p.invitation?.state === "sent" ? "text-muted-foreground" : "text-amber-800 dark:text-amber-300",
                        !p.invitation && "absolute", // empty: takes no room
                      )}
                    >
                      {p.invitation && invitationLine(p.invitation)}
                      {mailing === p.id && <span className="sr-only">Sending the e-mail…</span>}
                    </span>
                  )}
                  {error?.at === p.id && (
                    <span role="alert" className="text-xs text-red-700 dark:text-red-300">
                      {error.text}
                    </span>
                  )}
                </div>
                {p.role !== "owner" && (
                  <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
                    {waiting(p) && sending && sending.state !== "off" && (
                      <Button
                        variant="outline"
                        className="min-w-24 data-disabled:opacity-50"
                        disabled={busy || mailing !== null}
                        focusableWhenDisabled
                        aria-label={`${p.invitation ? "Send again" : "Send e-mail"} to ${p.email}`}
                        onClick={() => void sendAgain(p)}
                      >
                        {mailing === p.id ? "Sending…" : p.invitation ? "Send again" : "Send e-mail"}
                      </Button>
                    )}
                    {waiting(p) && copyButton(p)}
                    <Button
                      variant="outline"
                      className="min-w-24"
                      disabled={busy}
                      focusableWhenDisabled
                      aria-label={`${p.status === "blocked" ? "Unblock" : "Block"} ${p.email}`}
                      onClick={() => {
                        setFailure(null);
                        if (p.status === "blocked") void change(p, "unblock");
                        else setBlocking(p);
                      }}
                    >
                      {p.status === "blocked" ? "Unblock" : "Block"}
                    </Button>
                    {removable && (
                      <Button variant="ghost" className="text-destructive" disabled={busy} aria-label={`Remove ${p.email}`} onClick={(e) => {
                          const row = e.currentTarget.closest("li");
                          const near = [row?.nextElementSibling, row?.previousElementSibling].map((r) => r?.querySelector<HTMLElement>('[aria-label^="Remove "]'));
                          neighbour.current = near.find(Boolean) ?? null;
                          removeButton.current = e.currentTarget;
                          setRemoving(p);
                        }}
                      >
                        Remove
                      </Button>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <Dialog open={blocking !== null} onOpenChange={(next) => !next && !busy && setBlocking(null)}>
        <DialogContent showCloseButton={false} overlayProps={{ forceRender: true }}>
          <DialogHeader>
            <DialogTitle>Block this person?</DialogTitle>
            <DialogDescription className="[overflow-wrap:anywhere]">
              {blocking?.email} is signed out at once and their sync stops. Their data is kept, and you can unblock them
              later.
            </DialogDescription>
          </DialogHeader>
          {failure && (
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              Could not block: {failure}
            </p>
          )}
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />} disabled={busy}>
              Cancel
            </DialogClose>
            <Button variant="destructive" disabled={busy} focusableWhenDisabled onClick={() => blocking && void change(blocking, "block")}>
              {busy ? "Blocking…" : "Block"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmByAddress
        open={removing !== null}
        onClose={() => setRemoving(null)}
        title="Remove this person?"
        description={
          <>
            All of this person&apos;s data is deleted and cannot be brought back. They are no longer invited.
            {removing?.sends_invitations && (
              <strong className="mt-2 block font-medium text-foreground">
                Their Google account is also the sending address, which is disconnected with it. No invitation e-mails go out until you
                connect an address again.
              </strong>
            )}
          </>
        }
        address={removing?.email ?? ""}
        action="Remove"
        busyLabel="Removing…"
        // once removed, the row and its button are gone
        finalFocus={() => (removeButton.current?.isConnected ? removeButton.current : neighbour.current)}
        onConfirm={(typed) => (removing ? remove(removing, typed) : Promise.resolve())}
      />
    </>
  );
}
