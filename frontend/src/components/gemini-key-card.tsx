"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, ExternalLink, TriangleAlert } from "lucide-react";

import { PrivacyLink } from "@/components/privacy-link";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { dayKey, formatDate } from "@/lib/format";
import type { AiKey } from "@/lib/types";

/**
 * The person's own Gemini key, in the pop-up that offers it and in Settings. The key lives in one field until it is sent,
 * and that field is emptied after every try: it is never stored, logged, shown again or put in a message.
 * `start`: what the server said already, so it is not asked again. `onInfo` (a stable function) hears every later answer.
 */
export function GeminiKeyCard({ start, onInfo }: { start?: AiKey; onInfo?: (info: AiKey) => void }) {
  const [info, setInfo] = useState<AiKey | null>(start ?? null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [key, setKey] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [billing, setBilling] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const card = useRef<HTMLDivElement>(null);

  const take = useCallback(
    (k: AiKey) => {
      setInfo(k);
      onInfo?.(k);
    },
    [onInfo],
  );
  const load = useCallback(() => {
    api<AiKey>("/ai/key")
      .then((k) => {
        take(k);
        setLoadError(null);
      })
      .catch((e: Error) => setLoadError(e.message));
  }, [take]);
  const known = !!start;
  useEffect(() => {
    if (!known) load();
  }, [known, load]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!info) return;
    setDone(null);
    const value = key.trim();
    if (!value) return setFailure("Paste your key first.");
    if (!agreed) return setFailure("Tick the box to say that you agree.");
    if (!billing) return setFailure("Tick the box about billing. Without such a key, leave this out: the app works without it.");
    setFailure(null);
    setBusy(true);
    try {
      const next = await api<AiKey>("/ai/key", { method: "POST", body: { key: value, agreed, billing, version: info.consent.version } });
      take(next);
      setReplacing(false);
      setAgreed(false);
      setBilling(false);
      setDone("Your key is saved.");
      card.current?.focus(); // the form is gone
    } catch (err) {
      setFailure((err as Error).message);
      // the text to agree to may be what changed
      if (err instanceof ApiError && err.status === 422) {
        setAgreed(false);
        setBilling(false);
        load();
      }
    } finally {
      setKey("");
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    setFailure(null);
    setDone(null);
    try {
      take(await api<AiKey>("/ai/key/remove", { method: "POST" }));
      setReplacing(false);
      setDone("Your key is removed. Nothing is sent to Gemini any more.");
      requestAnimationFrame(() => field.current?.focus()); // the button that was used is gone
    } catch (e) {
      setFailure((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (loadError)
    return (
      <div className="grid gap-2">
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          Could not load your key settings: {loadError}
        </p>
        <Button variant="outline" className="w-fit" onClick={load}>
          Retry
        </Button>
      </div>
    );
  if (!info) return <Skeleton className="h-40 w-full" />;
  if (!info.allowed) return null;

  const form = !info.saved || replacing;
  const trouble = info.saved && (info.state === "used_up" || info.state === "refused");
  return (
    <div ref={card} tabIndex={-1} className="-m-1.5 grid min-w-0 gap-3 rounded-md p-1.5 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
      {done && (
        <p role="status" className="flex items-start gap-2">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
          {done}
        </p>
      )}
      {info.saved && (
        <p className="[overflow-wrap:anywhere]">
          Key saved, ending in <strong className="font-mono">{info.last4}</strong>
          {info.added_at ? ` (added ${formatDate(dayKey(info.added_at))})` : ""}.
        </p>
      )}
      {trouble && info.message && (
        <p role="status" className="flex items-start gap-2 rounded-md bg-amber-500/10 p-3 text-amber-900 dark:text-amber-200">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" />
          {info.message}
        </p>
      )}
      {info.saved && (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" aria-expanded={replacing} disabled={busy} onClick={() => (setReplacing((r) => !r), setFailure(null), setKey(""))}>
            {replacing ? "Keep this key" : "Replace key"}
          </Button>
          <Button variant="outline" disabled={busy} focusableWhenDisabled onClick={() => void remove()}>
            Remove key
          </Button>
        </div>
      )}
      {form && (
        <form onSubmit={save} noValidate className="grid min-w-0 gap-3">
          <ol className="grid list-decimal gap-1 pl-5">
            <li>
              <a href={info.key_page} target="_blank" rel="noopener noreferrer" className="flex min-h-11 w-fit items-center gap-1 font-medium text-primary underline underline-offset-2 md:min-h-0">
                Open Google&apos;s key page <ExternalLink aria-hidden className="size-3.5 shrink-0" />
              </a>
              Sign in there.
            </li>
            <li>Press &ldquo;Create API key&rdquo;, choose a project with billing switched on, and copy the key.</li>
            <li>Paste it below and save.</li>
          </ol>
          <div className="grid gap-1.5 rounded-md bg-muted p-3 text-[0.8125rem]">
            <p className="font-medium">Before you save, please read this</p>
            <ul className="grid list-disc gap-1 pl-4">
              {info.consent.points.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
            <PrivacyLink className="text-muted-foreground">Read the privacy page</PrivacyLink>
          </div>
          <label className="flex min-h-11 cursor-pointer items-center gap-2.5">
            <input type="checkbox" className="size-5 shrink-0 accent-[var(--primary)] md:size-4" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
            I have read this and I agree.
          </label>
          <label className="flex min-h-11 cursor-pointer items-center gap-2.5">
            <input type="checkbox" className="size-5 shrink-0 accent-[var(--primary)] md:size-4" checked={billing} onChange={(e) => setBilling(e.target.checked)} />
            {info.consent.billing}
          </label>
          <label className="grid gap-1.5 font-medium">
            Your Gemini key
            {/* no name: a form that is sent before the page is ready would put a named field in the address */}
            <Input
              ref={field}
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              // it goes in by pasting and does not come out again; browsers differ in what they block by themselves
              onCopy={(e) => e.preventDefault()}
              onCut={(e) => e.preventDefault()}
              onDragStart={(e) => e.preventDefault()}
              // not a password of this site: password managers are asked not to offer to keep it
              data-1p-ignore
              data-bwignore
              data-lpignore="true"
              data-form-type="other"
              className="[&::-ms-reveal]:hidden" // Edge has a button of its own that shows the text
            />
          </label>
          {failure && (
            <p role="alert" className="text-red-700 dark:text-red-300">
              {failure}
            </p>
          )}
          <Button type="submit" className="w-fit" disabled={busy} focusableWhenDisabled>
            {busy ? "Checking the key…" : "Save key"}
          </Button>
        </form>
      )}
      {!form && failure && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {failure}
        </p>
      )}
    </div>
  );
}
