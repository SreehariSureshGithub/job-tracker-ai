"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { toast } from "sonner";

import { ApplicationForm, createPayload, type FormValues } from "@/components/application-form";
import { useUser } from "@/components/auth-gate";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { Application } from "@/lib/types";
import { cn } from "@/lib/utils";

export const APPLICATIONS_CHANGED = "applications:changed";

/** Open the dialog as usual, or prefilled with a custom save (the review page uses this for detected applications). */
export type AddOptions = {
  prefill?: Partial<FormValues>;
  title?: string;
  description?: string;
  submitLabel?: string;
  /** shown next to the form (above it on a phone), e.g. the e-mail being turned into an application */
  aside?: React.ReactNode;
  /** replaces the default POST /applications; must return the created application */
  save?: (payload: Record<string, unknown>) => Promise<Application>;
};

const Ctx = createContext<{ open: () => void; openWith: (o: AddOptions) => void }>({ open: () => {}, openWith: () => {} });
export const useAddApplication = () => useContext(Ctx);

export function AddApplicationProvider({ children }: { children: React.ReactNode }) {
  const [isOpen, setOpen] = useState(false);
  const [opts, setOpts] = useState<AddOptions>({});
  const [saving, setSaving] = useState(false);
  const router = useRouter();
  const user = useUser(); // the form opens on "today", which needs the person's time zone
  const open = useCallback(() => {
    setOpts({});
    setOpen(true);
  }, []);
  const openWith = useCallback((o: AddOptions) => {
    setOpts(o);
    setOpen(true);
  }, []);
  const value = useMemo(() => ({ open, openWith }), [open, openWith]);

  async function submit(values: FormValues) {
    setSaving(true);
    try {
      const payload = createPayload(values);
      const created = opts.save ? await opts.save(payload) : await api<Application>("/applications", { method: "POST", body: payload });
      toast.success(`Added ${created.app_code}: ${created.company}`);
      window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
      setOpen(false);
      router.push(`/applications/${created.app_code}`);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Ctx.Provider value={value}>
      {children}
      <Dialog open={isOpen} onOpenChange={setOpen}>
        <DialogContent
          className={cn(
            "max-md:top-0 max-md:left-0 max-md:h-dvh max-md:max-w-none max-md:translate-x-0 max-md:translate-y-0 max-md:overflow-y-auto max-md:rounded-none md:max-h-[90vh] md:overflow-y-auto",
            opts.aside ? "sm:max-w-5xl" : "sm:max-w-2xl",
          )}
        >
          <DialogHeader>
            <DialogTitle>{opts.title ?? "Add application"}</DialogTitle>
            <DialogDescription>{opts.description ?? "Saved with you as the author. Company and role are required."}</DialogDescription>
          </DialogHeader>
          <div className={cn("grid min-w-0 grid-cols-1 gap-4", opts.aside && "md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] md:items-start")}>
            {/* stays in view while the form scrolls on a laptop */}
            {opts.aside && <div className="min-w-0 md:sticky md:top-0">{opts.aside}</div>}
            {/* remount on open so the form resets */}
            {isOpen && !user && <Skeleton className="h-96 w-full" />}
            {isOpen && user && (
              <ApplicationForm
                mode="create"
                prefill={opts.prefill}
                submitting={saving}
                submitLabel={opts.submitLabel ?? "Add application"}
                onSubmit={submit}
                onCancel={() => setOpen(false)}
              />
            )}
          </div>
        </DialogContent>
      </Dialog>
    </Ctx.Provider>
  );
}
