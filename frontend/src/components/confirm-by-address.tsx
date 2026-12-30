"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

/** For what cannot be undone: the button works only once the address it is about has been typed out. */
function Body({
  address,
  action,
  busyLabel,
  children,
  onConfirm,
  busy,
  setBusy,
}: {
  address: string;
  action: string;
  busyLabel: string;
  children?: React.ReactNode;
  onConfirm: (typed: string) => Promise<void>;
  busy: boolean;
  setBusy: (busy: boolean) => void;
}) {
  const [typed, setTyped] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const matches = typed.trim().toLowerCase() === address.trim().toLowerCase();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!matches || busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await onConfirm(typed);
    } catch (err) {
      setFailure((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="grid min-w-0 gap-3">
      {children}
      <label className="grid min-w-0 gap-1.5">
        <span className="[overflow-wrap:anywhere]">
          Type <strong>{address}</strong> to confirm.
        </span>
        <Input type="email" autoComplete="off" autoCapitalize="none" spellCheck={false} value={typed} onChange={(e) => setTyped(e.target.value)} />
      </label>
      {failure && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {failure}
        </p>
      )}
      <DialogFooter>
        <DialogClose render={<Button variant="outline" />} disabled={busy}>
          Cancel
        </DialogClose>
        <Button type="submit" variant="destructive" className="data-disabled:opacity-50" disabled={!matches || busy} focusableWhenDisabled>
          {busy ? busyLabel : action}
        </Button>
      </DialogFooter>
    </form>
  );
}

export function ConfirmByAddress({
  open,
  onClose,
  title,
  description,
  finalFocus,
  ...body
}: {
  /** where the focus goes on closing, when what opened the dialog may be gone */
  finalFocus?: React.ComponentProps<typeof DialogContent>["finalFocus"];
  open: boolean;
  onClose: () => void;
  title: string;
  description: React.ReactNode;
} & Omit<React.ComponentProps<typeof Body>, "busy" | "setBusy">) {
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={open} onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent showCloseButton={false} overlayProps={{ forceRender: true }} finalFocus={finalFocus} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="[overflow-wrap:anywhere]">{description}</DialogDescription>
        </DialogHeader>
        {/* mounted with the dialog, so nothing typed or said is left over the next time */}
        <Body {...body} busy={busy} setBusy={setBusy} />
      </DialogContent>
    </Dialog>
  );
}
