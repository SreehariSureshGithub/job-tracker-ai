"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { CheckCircle2 } from "lucide-react";
import { toast } from "sonner";

import { useJoining, useUser } from "@/components/auth-gate";
import { GeminiKeyCard } from "@/components/gemini-key-card";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { api } from "@/lib/api";
import type { AiKey } from "@/lib/types";

/**
 * Offers a member, once, to add their own Gemini key when they first reach the app after the welcome steps. The server
 * says whether it is still to be shown (`offer`) and remembers that it was closed, for every device.
 * `wait`: the Settings window is open, which the pop-up must not lie on; the server is asked again afterwards, as a key may
 * have been added there.
 */
export function KeyOffer({ wait }: { wait: boolean }) {
  const user = useUser();
  const theirs = useJoining() && user?.role === "member" && user.welcome === false;
  const [info, setInfo] = useState<AiKey | null>(null);
  const [over, setOver] = useState(false);
  const closed = useRef(false);
  const popup = useRef<HTMLDivElement>(null);
  const saved = useId();

  useEffect(() => {
    if (!theirs || wait || over) return;
    let stale = false;
    api<AiKey>("/ai/key")
      .then((k) => {
        if (stale) return;
        if (k.offer === true) setInfo(k);
        else setOver(true);
      })
      .catch(() => {}); // nothing to offer now; the next visit asks again
    return () => {
      stale = true;
    };
  }, [theirs, wait, over]);

  const take = useCallback((k: AiKey) => {
    setInfo(k);
    if (closed.current && k.saved) toast.success("Your key is saved."); // it was still being checked when this was closed
  }, []);

  function close() {
    closed.current = true;
    setOver(true);
    // saving a key has told the server already; if this fails, the pop-up may come once more at the next visit
    if (!info?.saved) api("/ai/key/later", { method: "POST" }).catch(() => {});
  }

  if (!info) return null;
  return (
    // a click outside does not close it: a pasted key would be lost
    <Dialog open={!over && !wait} onOpenChange={(open) => !open && close()} disablePointerDismissal>
      <DialogContent
        ref={popup}
        initialFocus={popup}
        className="flex max-h-[calc(100dvh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-lg"
      >
        <DialogTitle className="shrink-0 border-b py-4 pr-14 pl-4 leading-snug">Add your Gemini key (optional)</DialogTitle>
        {/* relative: text for screen readers only is placed in here, and cannot scroll the title away */}
        <div className="relative grid min-h-0 flex-1 auto-rows-max grid-cols-1 gap-3 overflow-y-auto overscroll-contain p-4">
          {info.saved ? (
            <>
              <DialogDescription className="flex items-start gap-2 text-foreground">
                <CheckCircle2 aria-hidden className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
                <span id={saved}>
                  Your key is saved. It ends in <strong className="font-mono">{info.last4}</strong>. You can replace or remove it in
                  Settings, AI usage.
                </span>
              </DialogDescription>
              {info.message && <p>{info.message}</p>}
            </>
          ) : (
            <>
              <DialogDescription>
                With a key, Google&apos;s Gemini reads mail that ApplTrack cannot read for sure. Without one, that mail waits in Needs
                review. You can add a key later in Settings, AI usage.
              </DialogDescription>
              <GeminiKeyCard start={info} onInfo={take} />
            </>
          )}
        </div>
        <div className="flex shrink-0 justify-end border-t bg-muted/50 px-4 py-3">
          {/* one button for each state, so that the new one takes the focus of the form that is gone;
              a screen reader then says with it that the key is saved */}
          {info.saved ? (
            <DialogClose key="close" autoFocus aria-describedby={saved} render={<Button />}>
              Close
            </DialogClose>
          ) : (
            <DialogClose key="later" render={<Button variant="outline" />}>
              Later
            </DialogClose>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
