"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2 } from "lucide-react";

import { useUser } from "@/components/auth-gate";
import { GeminiKeyCard } from "@/components/gemini-key-card";
import { ImportCard } from "@/components/import-card";
import { PrivacyLink } from "@/components/privacy-link";
import { noticeText } from "@/components/settings-view";
import { useSync } from "@/components/sync-provider";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { API_URL, api } from "@/lib/api";
import { leavePage } from "@/lib/session";
import type { Welcome, WelcomeStep } from "@/lib/types";
import { cn } from "@/lib/utils";

const STEPS: { id: WelcomeStep; title: string }[] = [
  { id: "about", title: "Welcome to ApplTrack" },
  { id: "gmail", title: "Connect Gmail" },
  { id: "import", title: "Bring in your recent mail" },
  { id: "key", title: "Add a Gemini key (optional)" },
  { id: "done", title: "You are ready" },
];

/** Go to a step; the server is told first. */
type Move = (step: WelcomeStep) => void;

function Actions({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2 pt-1">{children}</div>;
}

function About({ go, busy }: { go: Move; busy: boolean }) {
  return (
    <>
      <ul className="grid list-disc gap-1.5 pl-5">
        <li>ApplTrack keeps track of your job applications in one place.</li>
        <li>If you connect Gmail, it reads your mail to find replies from employers. It cannot send, change or delete anything.</li>
        <li>It keeps a short summary of mail about jobs, not the full text.</li>
      </ul>
      <PrivacyLink className="text-muted-foreground">What happens with your data</PrivacyLink>
      <Actions>
        <Button disabled={busy} focusableWhenDisabled onClick={() => go("gmail")}>
          Get started
        </Button>
        <Button variant="ghost" disabled={busy} onClick={() => go("gmail")}>
          Skip
        </Button>
      </Actions>
    </>
  );
}

function Gmail({ info, notice, go, busy }: { info: Welcome; notice: string | null; go: Move; busy: boolean }) {
  const { state, expected_email } = info.gmail;
  const connected = state === "connected";
  return (
    <>
      {/* "connected" is what the line below says */}
      {notice && !(connected && notice === "connected") && (
        <div role="status" className="rounded-md bg-muted p-3 text-[0.8125rem] [overflow-wrap:anywhere]">
          {noticeText(notice, expected_email)}
        </div>
      )}
      {connected ? (
        <p className="flex items-start gap-2 [overflow-wrap:anywhere]">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
          Gmail is connected. ApplTrack can read it and nothing else.
        </p>
      ) : (
        <>
          <p className="[overflow-wrap:anywhere]">
            Choose <strong>{expected_email}</strong> on Google&apos;s screen and allow reading your mail. ApplTrack cannot send or delete
            anything.
          </p>
          <div className="grid gap-1.5 rounded-md border p-3 text-[0.8125rem]">
            <p className="font-medium">Google may say &ldquo;Google hasn&apos;t verified this app&rdquo;</p>
            <p>
              This is a small private app, so Google has not reviewed it. First check that the address is the one of the app you were
              invited to. If it is, press &ldquo;Advanced&rdquo; and then &ldquo;Go to … (unsafe)&rdquo;. If you are not sure, stop and
              ask the person who invited you.
            </p>
          </div>
        </>
      )}
      <Actions>
        {connected ? (
          <Button disabled={busy} focusableWhenDisabled onClick={() => go("import")}>
            Continue
          </Button>
        ) : (
          <a href={`${API_URL}/auth/connect-gmail?from=welcome`} className={buttonVariants()}>
            Connect Gmail
          </a>
        )}
        {!connected && (
          <Button variant="ghost" disabled={busy} onClick={() => go("import")}>
            Skip
          </Button>
        )}
      </Actions>
    </>
  );
}

function Import({ info, go, busy }: { info: Welcome; go: Move; busy: boolean }) {
  const { importRun, syncing } = useSync();
  if (info.gmail.state !== "connected")
    return (
      <>
        <p>There is nothing to import until Gmail is connected. You can also do this later in Settings.</p>
        <Actions>
          <Button disabled={busy} focusableWhenDisabled onClick={() => go("gmail")}>
            Back to Connect Gmail
          </Button>
          <Button variant="ghost" disabled={busy} onClick={() => go("key")}>
            Skip
          </Button>
        </Actions>
      </>
    );
  const finished = !!importRun?.finished_at && !syncing;
  return (
    <>
      <p>ApplTrack looks through your older mail for applications and replies.</p>
      {/* until the server has said whether an import is under way, offering to start one could be wrong */}
      {importRun === undefined ? <Skeleton className="h-40 w-full" /> : <ImportCard limits={info.import_limits} />}
      <Actions>
        {finished ? (
          <Button disabled={busy} focusableWhenDisabled onClick={() => go("key")}>
            Continue
          </Button>
        ) : (
          <Button variant="ghost" disabled={busy} onClick={() => go("key")}>
            {syncing ? "Skip: the import goes on" : "Skip"}
          </Button>
        )}
      </Actions>
    </>
  );
}

function Key({ go, busy }: { go: Move; busy: boolean }) {
  return (
    <>
      <p>
        With a Gemini key of your own, Google&apos;s Gemini can read mail that ApplTrack cannot read for sure. Without one, that mail is
        shown to you and you say what it is.
      </p>
      <p>
        Use a key from a Google project with billing switched on: Google&apos;s terms do not allow personal information on the free
        service. You must be 18 or older. Without such a key, skip this step. The app works without it.
      </p>
      <GeminiKeyCard />
      <Actions>
        <Button variant="outline" disabled={busy} focusableWhenDisabled onClick={() => go("done")}>
          Continue
        </Button>
        <Button variant="ghost" disabled={busy} onClick={() => go("done")}>
          Skip
        </Button>
      </Actions>
    </>
  );
}

function Done({ info, leave, busy }: { info: Welcome; leave: (to: "/" | "/review") => void; busy: boolean }) {
  const { syncing } = useSync();
  const { applications, mails, questions } = info.found;
  const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  return (
    <>
      <ul className="grid gap-1.5">
        <li>{count(applications, "application", "applications")} in your list</li>
        <li>{count(mails, "e-mail about a job", "e-mails about jobs")} found</li>
        <li>{count(questions, "question needs", "questions need")} your answer</li>
      </ul>
      {syncing && (
        <p role="status" className="text-muted-foreground">
          The import is still running. It goes on in the app.
        </p>
      )}
      <Actions>
        {questions > 0 && (
          <Button disabled={busy} focusableWhenDisabled onClick={() => leave("/review")}>
            Answer in Needs review
          </Button>
        )}
        <Button variant={questions > 0 ? "outline" : "default"} disabled={busy} focusableWhenDisabled onClick={() => leave("/")}>
          Go to my applications
        </Button>
      </Actions>
    </>
  );
}

/**
 * The five steps for a newly invited person. Where they are is kept on the server, so a closed tab, and the way to Google
 * and back, come to the same step.
 */
export function WelcomeView() {
  const user = useUser();
  const { syncing } = useSync();
  const [info, setInfo] = useState<Welcome | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);
  const step = info?.step;

  // somebody with nothing to set up (or a backend without these steps) belongs in the app, and nothing is asked for them
  const theirs = user?.welcome === true;
  const notForThem = !!user && user.welcome !== true;
  useEffect(() => {
    if (notForThem) leavePage("/");
  }, [notForThem]);

  const take = useCallback((w: Welcome) => {
    if (!w.show) return leavePage("/");
    setInfo(w);
    setError(null);
  }, []);

  const load = useCallback(() => {
    api<Welcome>("/welcome")
      .then((w) => {
        // back from Google: show what came of it, on the Gmail step
        const result = new URLSearchParams(window.location.search).get("gmail");
        if (result) {
          setNotice(result);
          window.history.replaceState(null, "", window.location.pathname);
        }
        take(result && w.show ? { ...w, step: "gmail" } : w);
      })
      .catch((e: Error) => setError(e.message));
  }, [take]);
  useEffect(() => {
    if (theirs) load();
  }, [theirs, load]);

  // the numbers of the last step, and again once an import that was still running has finished
  useEffect(() => {
    if (step !== "done" || syncing) return;
    api<Welcome>("/welcome")
      .then(take)
      .catch(() => {});
  }, [step, syncing, take]);

  useEffect(() => {
    if (moved.current) heading.current?.focus();
  }, [step]);

  async function go(next: WelcomeStep) {
    setBusy(true);
    try {
      const w = await api<Welcome>("/welcome", { method: "POST", body: { step: next } });
      moved.current = true;
      setNotice(null);
      take(w);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function leave(to: "/" | "/review") {
    setBusy(true);
    try {
      await api("/welcome", { method: "POST", body: { step: "finished" } });
      leavePage(to);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const at = STEPS.findIndex((s) => s.id === step);
  const props = { go: (next: WelcomeStep) => void go(next), busy };
  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-xl content-start gap-4 px-4 py-6 md:py-12">
      <div className="flex min-h-11 items-center justify-between gap-3">
        <p className="meta tabular-nums">{info ? `Step ${at + 1} of ${STEPS.length}` : "Loading…"}</p>
        {/* a plain button: it leaves the steps unfinished, so they can be continued from Settings */}
        <Button variant="ghost" onClick={() => leavePage("/")}>
          Finish later
        </Button>
      </div>
      <ol aria-label="Steps" className="grid grid-cols-5 gap-1.5">
        {STEPS.map((s, i) => (
          <li key={s.id} aria-current={i === at ? "step" : undefined} className={cn("h-1.5 rounded-full", i <= at ? "bg-primary" : "bg-muted")}>
            <span className="sr-only">{s.title}</span>
          </li>
        ))}
      </ol>
      <section className="surface grid min-w-0 grid-cols-1 gap-3 p-4 text-sm md:p-6">
        {error && (
          <div className="grid gap-2">
            <p role="alert" className="text-red-700 dark:text-red-300">
              {error}
            </p>
            {!info && (
              <Button variant="outline" className="w-fit" onClick={load}>
                Retry
              </Button>
            )}
          </div>
        )}
        {!info && !error && <Skeleton className="h-48 w-full" />}
        {info && (
          <>
            <h1 ref={heading} tabIndex={-1} className="page-title outline-none">
              {STEPS[at]?.title}
            </h1>
            {step === "about" && <About {...props} />}
            {step === "gmail" && <Gmail info={info} notice={notice} {...props} />}
            {step === "import" && <Import info={info} {...props} />}
            {step === "key" && <Key {...props} />}
            {step === "done" && <Done info={info} leave={(to) => void leave(to)} busy={busy} />}
          </>
        )}
      </section>
    </main>
  );
}
