"use client";

import { Dialog as DialogPrimitive } from "@base-ui/react/dialog";
import { useMemo, useState } from "react";
import { Mail, Palette, Sparkles, UserRound, UsersRound, X } from "lucide-react";

import { AiUsageCard } from "@/components/ai-usage-card";
import { useJoining, useUser } from "@/components/auth-gate";
import { GeminiKeyCard } from "@/components/gemini-key-card";
import { KeyOffer } from "@/components/key-offer";
import { PeopleSection } from "@/components/people-card";
import { SettingsContext, type SettingsSection } from "@/components/settings-context";
import { AccountSection, AppearanceSection, GmailCard } from "@/components/settings-view";
import { TimeZoneSection } from "@/components/time-zone-card";
import { YourDataCard } from "@/components/your-data-card";
import { DEMO } from "@/lib/demo";
import type { AiKey } from "@/lib/types";
import { cn } from "@/lib/utils";

// `short` is the phone tab label (equal columns, icon above the label).
const SECTIONS: { id: SettingsSection; label: string; short: string; icon: React.ElementType }[] = [
  { id: "account", label: "Account", short: "Account", icon: UserRound },
  { id: "appearance", label: "Appearance", short: "Theme", icon: Palette },
  { id: "gmail", label: "Gmail", short: "Gmail", icon: Mail },
  { id: "ai", label: "AI usage", short: "AI", icon: Sparkles },
  { id: "people", label: "People", short: "People", icon: UsersRound }, // the owner only
];

/** A member's AI is their own key: the key first, then what was called with it. */
function OwnAi() {
  const [info, setInfo] = useState<AiKey | null>(null);
  return (
    <>
      <section className="surface grid min-w-0 gap-3 p-4">
        <h3 className="section-title">Your Gemini key (optional)</h3>
        <p className="meta">
          Only a key from a Google project with billing switched on, and only if you are 18 or older. Without one the app still works: mail
          it cannot read for sure waits in Needs review.
        </p>
        <GeminiKeyCard onInfo={setInfo} />
      </section>
      {info && <AiUsageCard key={info.added_at ?? "none"} ownKey={info} />}
    </>
  );
}

function Body({ section, notice, clearNotice }: { section: SettingsSection; notice: string | null; clearNotice: () => void }) {
  const joining = useJoining();
  const member = useUser()?.role === "member";
  if (section === "account")
    return (
      <>
        <AccountSection />
        <TimeZoneSection />
        {joining && <YourDataCard />}
      </>
    );
  if (section === "appearance") return <AppearanceSection />;
  if (section === "gmail") return <GmailCard notice={notice} clearNotice={clearNotice} />;
  if (section === "people") return <PeopleSection notice={notice} clearNotice={clearNotice} />;
  if (joining && member) return <OwnAi />;
  return <AiUsageCard />;
}

/** Settings as a centred window over a dimmed page, with its own section list (like a desktop app's preferences). */
export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState<SettingsSection>("account");
  const [notice, setNotice] = useState<{ section: SettingsSection; code: string } | null>(null);
  const value = useMemo(
    () => ({
      open: (s?: SettingsSection, code?: string) => {
        if (s) setSection(s);
        setNotice(s && code ? { section: s, code } : null);
        setOpen(true);
      },
    }),
    [],
  );
  const user = useUser();
  const joining = useJoining();
  // no People in the demo, for a member, or with a backend from before separate accounts (it sends no role)
  const sections = SECTIONS.filter((s) => s.id !== "people" || (!DEMO && user?.role === "owner"));
  const current = sections.find((s) => s.id === section) ?? sections[0];

  return (
    <SettingsContext.Provider value={value}>
      {children}
      <KeyOffer wait={open} />
      <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Backdrop className="fixed inset-0 z-50 bg-black/45 transition-opacity duration-200 data-[ending-style]:opacity-0 data-[starting-style]:opacity-0 supports-backdrop-filter:backdrop-blur-[2px]" />
          <DialogPrimitive.Popup
            className={cn(
              "fixed left-1/2 top-1/2 z-50 flex max-h-[min(44rem,calc(100dvh-2rem))] min-h-[min(22rem,calc(100dvh-2rem))] w-[min(52rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-xl border bg-background text-sm shadow-2xl outline-none md:flex-row",
              "transition-[opacity,scale] duration-200 ease-out data-[ending-style]:scale-[0.97] data-[ending-style]:opacity-0 data-[starting-style]:scale-[0.97] data-[starting-style]:opacity-0",
            )}
          >
            {/* section list: a column on laptops, a scrolling row on phones */}
            <nav aria-label="Settings sections" className="shrink-0 border-b bg-sidebar p-2 md:w-52 md:border-b-0 md:border-r md:p-3">
              <DialogPrimitive.Title className="hidden px-2 pb-3 pt-1 text-base font-semibold tracking-tight md:block">Settings</DialogPrimitive.Title>
              <div className="grid auto-cols-fr grid-flow-col gap-1 md:grid-flow-row">
                {sections.map(({ id, label, short, icon: Icon }) => (
                  <button
                    key={id}
                    type="button"
                    aria-current={current.id === id ? "page" : undefined}
                    aria-label={label}
                    onClick={() => setSection(id)}
                    className={cn(
                      "flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 rounded-md px-1 text-[0.6875rem] text-sidebar-foreground/80 transition-colors hover:bg-sidebar-accent",
                      "md:min-h-9 md:flex-row md:justify-start md:gap-2.5 md:px-2.5 md:text-sm",
                      current.id === id && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
                    )}
                  >
                    <Icon className={cn("size-4 shrink-0", current.id === id ? "text-primary" : "text-muted-foreground")} />
                    <span className="max-w-full truncate md:hidden">{short}</span>
                    <span className="hidden md:inline">{label}</span>
                  </button>
                ))}
              </div>
            </nav>
            <div className="flex min-h-0 min-w-0 flex-1 flex-col">
              <div className="flex h-14 shrink-0 items-center justify-between gap-2 border-b px-5 md:h-14">
                <h2 className="text-base font-semibold tracking-tight">{current.label}</h2>
                <DialogPrimitive.Close
                  aria-label="Close settings"
                  className="inline-flex size-11 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground md:size-8"
                >
                  <X className="size-4" />
                </DialogPrimitive.Close>
              </div>
              <div className="relative grid min-h-0 flex-1 auto-rows-max grid-cols-1 gap-4 overflow-y-auto overscroll-contain p-5">
                <Body section={current.id} notice={notice?.section === current.id ? notice.code : null} clearNotice={() => setNotice(null)} />
                {current.id === "account" && !joining && (
                  <p className="meta">
                    {DEMO ? "This is the demo: invented data, no Gmail, no AI calls." : "Thresholds and CSV export arrive in later steps."}
                  </p>
                )}
              </div>
            </div>
          </DialogPrimitive.Popup>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </SettingsContext.Provider>
  );
}
