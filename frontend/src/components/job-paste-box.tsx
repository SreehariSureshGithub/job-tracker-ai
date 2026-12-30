"use client";

import { useEffect, useState } from "react";
import { Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { PLATFORMS, type Extracted } from "@/lib/types";
import type { FormValues } from "@/components/application-form";

const SOURCE: Record<Extracted["source"], string> = {
  page: "Filled from the page. Check it before saving.",
  ai: "Filled by AI from the text. Check it before saving.",
  "page+ai": "Filled from the page, gaps filled by AI. Check it before saving.",
  none: "Nothing recognisable was found.",
};

/** "Paste a job link or the job text" -> prefill company, role, location, platform. Nothing is saved here. */
export function JobPasteBox({ onFill }: { onFill: (patch: Partial<FormValues>) => void }) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [samples, setSamples] = useState<string[]>([]);
  useEffect(() => {
    if (!DEMO) return;
    api<{ sample_links: string[] }>("/demo/info")
      .then((r) => setSamples(r.sample_links))
      .catch(() => {});
  }, []);

  async function fill() {
    const value = input.trim();
    if (!value) return;
    const isUrl = /^https?:\/\/\S+$/i.test(value);
    setBusy(true);
    setMessage(null);
    try {
      const r = await api<Extracted>("/extract-job", { method: "POST", body: isUrl ? { url: value } : { text: value } });
      const f = r.fields;
      const patch: Partial<FormValues> = {};
      if (f.company) patch.company = f.company;
      if (f.role) patch.role = f.role;
      if (f.location) patch.location = f.location;
      if (f.platform) patch.platform = (PLATFORMS as readonly string[]).includes(f.platform) ? f.platform : "Other";
      if (isUrl) patch.job_ref = value;
      onFill(patch);
      setMessage({ text: [SOURCE[r.source], r.note].filter(Boolean).join(" ") });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-2 rounded-lg border border-dashed p-3">
      <Label htmlFor="job-paste">Fill from a job link or the job text (optional)</Label>
      <Textarea
        id="job-paste"
        autoComplete="off"
        rows={2}
        placeholder="https://… or paste the job description"
        value={input}
        onChange={(e) => setInput(e.target.value)}
      />
      {samples.length > 0 && (
        <div className="grid gap-1">
          <span className="meta">Demo: link extraction only works for these sample links.</span>
          <div className="flex flex-wrap gap-1.5">
            {samples.map((u) => (
              <button
                key={u}
                type="button"
                onClick={() => setInput(u)}
                className="inline-flex min-h-11 max-w-full items-center truncate rounded-md border bg-background px-2 text-[0.6875rem] text-muted-foreground hover:bg-accent hover:text-foreground md:min-h-7"
              >
                {new URL(u).hostname.replace(/^www\./, "")}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" className="h-11 md:h-8" disabled={busy || !input.trim()} onClick={() => void fill()}>
          <Sparkles /> {busy ? "Reading…" : "Fill in"}
        </Button>
        {message && (
          <p role="status" className={`text-sm ${message.error ? "text-red-700 dark:text-red-300" : "text-muted-foreground"}`}>
            {message.text}
          </p>
        )}
      </div>
    </div>
  );
}
