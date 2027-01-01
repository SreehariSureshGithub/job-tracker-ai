"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { toast } from "sonner";

import { useJoining } from "@/components/auth-gate";
import { ConfirmByAddress } from "@/components/confirm-by-address";
import { type Invitation, type Sending, SendingLine, trouble } from "@/components/sending-line";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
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

/** The one line under the address: the dates that matter in this person's state. */
function history(p: Person): string {
  const on = (ts: string) => formatDate(dayKey(ts));
  const lines = [];
  if (p.joined_at) lines.push(`Joined ${on(p.joined_at)}`);
  else if (waiting(p) && p.invitation?.state === "sent") lines.push(`Invitation sent ${on(p.invitation.at)}`);
  else if (p.invited_at) lines.push(`Invited ${on(p.invited_at)}`);
  if (p.last_sign_in_at) lines.push(`Last sign-in ${formatDateTime(p.last_sign_in_at)}`);
  return lines.join(" · ") || "Not signed in yet";
}

/** Invited, and neither joined nor blocked: only these can be sent the invitation. */
const waiting = (p: Person) => p.role !== "owner" && p.status === "invited";

const sentTo = (p: Person) => `Invitation sent to ${p.email}. Ask them to look in Spam too.`;

/** What the form says once somebody is on the list. */
function addedLine(p: Person): string {
  if (p.invitation?.state === "sent") return sentTo(p);
  if (p.invitation) return `${p.email} is invited. ${trouble(p.invitation)}`;
  return `${p.email} is invited, but no e-mail was sent: invitation e-mails are off. Use “Copy invitation text” in their menu.`;
}

const menuId = (p: Person) => `person-menu-${p.id}`;
const ITEM = "min-h-11 px-2 md:min-h-8";

/** Settings, People: for the owner only (the server checks that itself). `notice`: what came of connecting the sending address. */
export function PeopleSection({ notice, clearNotice }: { notice: string | null; clearNotice: () => void }) {
  const [people, setPeople] = useState<Person[] | null>(null);
  // undefined: a backend that cannot send e-mail. Everything here is then as it was before
  const [sending, setSending] = useState<Sending>();
  const [text, setText] = useState("");
  const [added, setAdded] = useState<Person | null>(null);
  const [mailing, setMailing] = useState<string | null>(null);
  /** `at`: whose row, by id */
  const [error, setError] = useState<{ at: string; text: string } | null>(null);
  const changes = useRef(0); // a list asked for before the latest change is out of date
  const [loadError, setLoadError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [blocking, setBlocking] = useState<Person | null>(null);
  const [removing, setRemoving] = useState<Person | null>(null);
  const removable = useJoining();
  // where the focus goes after a dialog: the person's menu, or the next one's once the row is gone
  const back = useRef<string[]>([]);
  const focusBack = () => back.current.map((id) => document.getElementById(id)).find(Boolean) ?? null;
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
  useEffect(() => {
    if (notice !== "connected") return;
    toast.success("Invitation e-mails are on.", { id: "sending-connected" });
    clearNotice();
  }, [notice, clearNotice]);
  /** What the sending address is to others, and whether it still works, can change with the list. */
  const refresh = () => {
    if (sending) fetchList().catch(() => {});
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
      clearNotice(); // not at the press: the list moves up
      setAdding(false);
    }
  }

  async function remove(p: Person, confirm: string) {
    const r = await api<{ permission_may_remain?: boolean }>(`/people/${p.id}/remove`, { method: "POST", body: { confirm } });
    changes.current++;
    setPeople((list) => (list ?? []).filter((x) => x.id !== p.id));
    setRemoving(null);
    clearNotice();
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
    try {
      const now = await api<Person>(`/people/${p.id}/invitation`, { method: "POST" });
      put(now);
      setError(null);
      if (now.invitation?.state === "sent") toast.success(sentTo(now));
    } catch (e) {
      setError({ at: p.id, text: (e as Error).message });
    } finally {
      clearNotice();
      setAdded(null);
      setMailing(null);
      refresh();
    }
  }

  async function copyText(p: Person) {
    try {
      await navigator.clipboard.writeText(text.replaceAll("{address}", () => p.email));
      setError(null);
      toast.success("Invitation text copied. Send it to them yourself.");
    } catch {
      setError({ at: p.id, text: "Could not copy the text. Allow this site to use the clipboard, then try again." });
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
  const openDialog = (p: Person, show: (p: Person) => void) => {
    const others = (people ?? []).filter((x) => x.role !== "owner");
    const i = others.indexOf(p);
    back.current = [p, others[i + 1], others[i - 1]].filter(Boolean).map(menuId).concat("invite-email");
    setFailure(null);
    show(p);
  };
  return (
    <>
      <section className="surface grid min-w-0 gap-3 p-4">
        <h3 className="section-title">
          <label htmlFor="invite-email">Invite a person</label>
        </h3>
        {sending && <SendingLine state={sending.state} notice={notice} />}
        <form onSubmit={add} noValidate className="flex min-w-0 items-center gap-2">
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
            className="min-w-0 flex-1"
          />
          <Button type="submit" className="data-disabled:opacity-50" disabled={adding || !email.trim()} focusableWhenDisabled>
            {adding ? "Inviting…" : "Invite"}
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
        {/* a backend that cannot send e-mail */}
        {people && !sending && (
          <p className="meta [overflow-wrap:anywhere]">
            No e-mail is sent. Send them the link yourself: <span className="font-medium text-foreground">{window.location.origin}</span>
          </p>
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
              <li key={p.id} className="flex min-w-0 items-start gap-2 py-3 first:pt-1 last:pb-0">
                <div className="grid min-w-0 flex-1 gap-1">
                  <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{p.email}</span>
                    <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", STATE[p.status].cls)}>{STATE[p.status].label}</span>
                    {p.role === "owner" && <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">Owner</span>}
                  </div>
                  <div role={waiting(p) ? "status" : undefined} className="grid gap-1">
                    <span className="meta">{mailing === p.id ? "Sending the e-mail…" : history(p)}</span>
                    {waiting(p) && trouble(p.invitation) && (
                      <span className="text-xs text-amber-800 [overflow-wrap:anywhere] dark:text-amber-300">{trouble(p.invitation)}</span>
                    )}
                  </div>
                  {error?.at === p.id && (
                    <span role="alert" className="text-xs text-red-700 dark:text-red-300">
                      {error.text}
                    </span>
                  )}
                </div>
                {p.role !== "owner" && (
                  <DropdownMenu>
                    <DropdownMenuTrigger
                      id={menuId(p)}
                      aria-label={`Actions for ${p.email}`}
                      className={cn(buttonVariants({ variant: "ghost", size: "icon" }), "-mr-2 -mt-2.5 text-muted-foreground md:-mt-1")}
                    >
                      <MoreHorizontal aria-hidden />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-auto min-w-48">
                      {waiting(p) && on && (
                        <DropdownMenuItem className={ITEM} disabled={mailing !== null} onClick={() => void sendAgain(p)}>
                          {p.invitation ? "Send again" : "Send invitation"}
                        </DropdownMenuItem>
                      )}
                      {waiting(p) && sending && text && (
                        <DropdownMenuItem className={ITEM} onClick={() => void copyText(p)}>
                          Copy invitation text
                        </DropdownMenuItem>
                      )}
                      <DropdownMenuItem
                        className={ITEM}
                        disabled={busy}
                        onClick={() => (p.status === "blocked" ? void change(p, "unblock") : openDialog(p, setBlocking))}
                      >
                        {p.status === "blocked" ? "Unblock" : "Block"}
                      </DropdownMenuItem>
                      {removable && (
                        <DropdownMenuItem variant="destructive" className={ITEM} onClick={() => openDialog(p, setRemoving)}>
                          Remove
                        </DropdownMenuItem>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </li>
            ))}
          </ul>
        )}
        {people?.every((p) => p.role === "owner") && <p className="meta">Nobody is invited yet.</p>}
      </section>

      <Dialog open={blocking !== null} onOpenChange={(next) => !next && !busy && setBlocking(null)}>
        <DialogContent showCloseButton={false} overlayProps={{ forceRender: true }} finalFocus={focusBack}>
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
        finalFocus={focusBack}
        onConfirm={(typed) => (removing ? remove(removing, typed) : Promise.resolve())}
      />
    </>
  );
}
