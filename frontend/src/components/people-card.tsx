"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useJoining } from "@/components/auth-gate";
import { ConfirmByAddress } from "@/components/confirm-by-address";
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
};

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

/** Settings, People: for the owner only (the server checks that itself). */
export function PeopleSection() {
  const [people, setPeople] = useState<Person[] | null>(null);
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

  const load = useCallback(() => {
    api<{ people: Person[] }>("/people")
      .then((r) => {
        setPeople(r.people);
        setLoadError(null);
      })
      .catch((e: Error) => setLoadError(e.message));
  }, []);
  useEffect(() => load(), [load]);

  const put = (p: Person) => setPeople((list) => (list ?? []).map((x) => (x.id === p.id ? p : x)));

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const address = email.trim();
    if (!address) return;
    setAdding(true);
    setAddError(null);
    try {
      const p = await api<Person>("/people", { method: "POST", body: { email: address } });
      setPeople((list) => [...(list ?? []), p]);
      setEmail("");
      toast.success("Added. Now send them the link yourself.");
    } catch (err) {
      const invalid = err instanceof ApiError && err.status === 422;
      setAddError(invalid ? "That does not look like an e-mail address." : (err as Error).message);
    } finally {
      setAdding(false);
    }
  }

  async function remove(p: Person, confirm: string) {
    const r = await api<{ permission_may_remain?: boolean }>(`/people/${p.id}/remove`, { method: "POST", body: { confirm } });
    setPeople((list) => (list ?? []).filter((x) => x.id !== p.id));
    setRemoving(null);
    toast.success("Removed, together with their data.");
    if (r.permission_may_remain)
      toast.warning(`Google did not confirm that the Gmail permission is gone. Ask ${p.email} to remove it at myaccount.google.com/permissions.`, {
        duration: Infinity,
        closeButton: true,
      });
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

  return (
    <>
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
            }}
            className="min-w-0 flex-1 basis-48"
          />
          <Button type="submit" disabled={adding || !email.trim()}>
            {adding ? "Adding…" : "Add"}
          </Button>
        </form>
        {addError && (
          <p id="invite-error" role="alert" className="text-sm text-red-700 dark:text-red-300">
            {addError}
          </p>
        )}
        <p className="meta [overflow-wrap:anywhere]">
          No e-mail is sent. Send them the link yourself: <span className="font-medium text-foreground">{window.location.origin}</span>
        </p>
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
        {!people && !loadError && <Skeleton className="h-20 w-full" />}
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
                </div>
                {p.role !== "owner" && (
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
                )}
                {p.role !== "owner" && removable && (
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
        description="All of this person's data is deleted and cannot be brought back. They are no longer invited."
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
