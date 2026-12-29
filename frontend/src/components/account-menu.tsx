"use client";

import { useEffect, useState } from "react";
import { useTheme } from "next-themes";
import { ChevronsUpDown, LogOut, Mail, Monitor, Moon, RotateCcw, Settings, Sun } from "lucide-react";

import { useSignOut, useUser } from "@/components/auth-gate";
import { useDemoReset } from "@/components/demo-banner";
import { useSettings } from "@/components/settings-context";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { DEMO } from "@/lib/demo";
import { connectUrl, loadGmail, notConnected, useGmail } from "@/lib/gmail-status";
import { cn } from "@/lib/utils";

/** Gmail health for the chip's subtitle, from the status shared with the Settings card and the sync bar. */
function useGmailStatus() {
  const { status, error, link } = useGmail();
  useEffect(() => void loadGmail(), []);
  return {
    known: !!status || !!error || notConnected(link),
    connected: !notConnected(link) && !!status?.connected,
    // disconnected on purpose, or never connected: calm, no amber
    off: notConnected(link),
    reconnect: !!status?.reconnect_required,
    link,
  };
}

type Gmail = ReturnType<typeof useGmailStatus>;

export function Avatar({ size = 32, className }: { size?: number; className?: string }) {
  const user = useUser();
  const [broken, setBroken] = useState(false);
  const initial = (user?.name || user?.email || "?").trim().charAt(0).toUpperCase();
  const style = { width: `${size / 16}rem`, height: `${size / 16}rem` }; // rem: scales with the base size
  if (user?.picture && !broken)
    return (
      // eslint-disable-next-line @next/next/no-img-element -- Google profile photo, external and tiny
      <img
        src={user.picture}
        alt=""
        referrerPolicy="no-referrer"
        onError={() => setBroken(true)}
        style={style}
        className={cn("shrink-0 rounded-full object-cover", className)}
      />
    );
  return (
    <span
      aria-hidden
      style={style}
      className={cn("inline-flex shrink-0 items-center justify-center rounded-full bg-primary text-[0.8125rem] font-semibold text-primary-foreground", className)}
    >
      {initial}
    </span>
  );
}

function GmailLine({ gmail }: { gmail: Gmail }) {
  if (!gmail.known) return <span className="text-xs text-muted-foreground">Checking Gmail…</span>;
  if (gmail.connected)
    return (
      <span className="flex items-center gap-1 text-xs text-muted-foreground">
        <span className="size-1.5 rounded-full bg-emerald-500" /> Gmail connected
      </span>
    );
  if (gmail.off)
    return (
      <span className="flex items-center gap-1 text-xs text-muted-foreground">
        <span className="size-1.5 rounded-full bg-muted-foreground/50" /> Gmail not connected
      </span>
    );
  return (
    <span className="flex items-center gap-1 text-xs font-medium text-amber-600 dark:text-amber-400">
      <span className="size-1.5 rounded-full bg-amber-500" /> {gmail.reconnect ? "Reconnect Gmail" : "Gmail unavailable"}
    </span>
  );
}

const THEMES = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const;

/** Light / Dark / System, as a three-way segmented control. */
export function ThemeSwitch({ className }: { className?: string }) {
  const { theme, setTheme } = useTheme();
  return (
    <div role="radiogroup" aria-label="Theme" className={cn("grid grid-cols-3 gap-1 rounded-lg bg-muted p-1", className)}>
      {THEMES.map(({ value, label, icon: Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={theme === value}
          onClick={() => setTheme(value)}
          className={cn(
            "flex min-h-11 items-center justify-center gap-1.5 rounded-md text-xs transition-colors md:min-h-7",
            theme === value ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
        >
          <Icon className="size-3.5" /> {label}
        </button>
      ))}
    </div>
  );
}

/** The menu body, shared by the desktop popover and the mobile bottom sheet. */
function MenuBody({ gmail, onNavigate }: { gmail: Gmail; onNavigate: () => void }) {
  const user = useUser();
  const { signOut, busy: signingOut } = useSignOut();
  const demo = useDemoReset();
  const settings = useSettings();
  const itemCls = "flex min-h-11 w-full items-center gap-2.5 rounded-md px-2.5 text-sm hover:bg-accent focus-visible:bg-accent focus-visible:outline-none md:min-h-8";
  return (
    <div className="grid gap-1">
      <div className="flex items-center gap-2.5 px-2.5 py-2">
        <Avatar size={36} />
        <div className="min-w-0">
          <div className="truncate text-sm font-medium">{user?.name || "Signed in"}</div>
          <div className="truncate text-xs text-muted-foreground">{user?.email}</div>
        </div>
      </div>
      {gmail.off && (
        <button
          type="button"
          className={itemCls}
          onClick={() => {
            onNavigate();
            settings.open("gmail");
          }}
        >
          <Mail className="size-4 text-muted-foreground" /> Connect Gmail
        </button>
      )}
      {gmail.known && !gmail.off && !gmail.connected && (
        <a href={connectUrl(gmail.link)} className={cn(itemCls, "text-amber-700 dark:text-amber-400")}>
          <span className="size-1.5 rounded-full bg-amber-500" /> Reconnect Gmail
        </a>
      )}
      <div className="my-1 h-px bg-border" />
      <button
        type="button"
        className={itemCls}
        onClick={() => {
          onNavigate();
          settings.open("account");
        }}
      >
        <Settings className="size-4 text-muted-foreground" /> Settings
        <kbd className="ml-auto hidden text-[0.625rem] text-muted-foreground md:inline">G S</kbd>
      </button>
      <div className="px-2.5 pb-1 pt-2 text-xs font-medium text-muted-foreground">Theme</div>
      <ThemeSwitch className="mx-2.5" />
      <div className="my-1 h-px bg-border" />
      {DEMO ? (
        <button type="button" className={itemCls} disabled={demo.busy} onClick={() => void demo.reset()}>
          <RotateCcw className="size-4 text-muted-foreground" /> Reset demo data
        </button>
      ) : (
        <button type="button" className={cn(itemCls, "disabled:opacity-60")} disabled={signingOut} onClick={() => void signOut()}>
          <LogOut className="size-4 text-muted-foreground" /> {signingOut ? "Signing out…" : "Sign out"}
        </button>
      )}
      <p className="hidden px-2.5 pt-1 text-[0.6875rem] leading-relaxed text-muted-foreground md:block">
        Shortcuts: <kbd>/</kbd> search · <kbd>N</kbd> add · <kbd>G</kbd> then <kbd>D</kbd> <kbd>A</kbd> <kbd>R</kbd> <kbd>V</kbd> <kbd>S</kbd>
      </p>
    </div>
  );
}

/** Sidebar footer: profile chip that opens the menu ABOVE it (desktop). In the collapsed rail only the avatar shows. */
export function AccountChip({ collapsed = false }: { collapsed?: boolean }) {
  const user = useUser();
  const gmail = useGmailStatus();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        className={cn(
          "flex w-full items-center gap-2.5 rounded-lg py-1.5 text-left transition-[padding,background-color] duration-200 hover:bg-sidebar-accent focus-visible:bg-sidebar-accent focus-visible:outline-none data-[popup-open]:bg-sidebar-accent",
          collapsed ? "pl-[0.5625rem]" : "pl-2",
        )}
        aria-label="Account menu"
      >
        <Avatar size={30} />
        <span className={cn("grid min-w-0 flex-1 leading-tight transition-[opacity,transform] duration-200", collapsed && "pointer-events-none -translate-x-1 opacity-0")}>
          <span className="truncate text-sm font-medium">{user?.name || user?.email || "Account"}</span>
          <GmailLine gmail={gmail} />
        </span>
        <ChevronsUpDown className={cn("mr-1 size-4 shrink-0 text-muted-foreground transition-opacity duration-200", collapsed && "opacity-0")} />
      </PopoverTrigger>
      <PopoverContent side="top" align="start" sideOffset={6} className="w-64 p-1.5">
        <MenuBody gmail={gmail} onNavigate={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

/** Mobile header: avatar that opens the same menu as a bottom sheet. */
export function MobileAccountButton() {
  const gmail = useGmailStatus();
  const [open, setOpen] = useState(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger aria-label="Account menu" className="relative inline-flex size-11 items-center justify-center rounded-full">
        <Avatar size={30} />
        {gmail.known && !gmail.off && !gmail.connected && <span className="absolute right-1.5 top-1.5 size-2.5 rounded-full border-2 border-background bg-amber-500" />}
      </SheetTrigger>
      <SheetContent side="bottom" showCloseButton={false} className="rounded-t-2xl px-3 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
        <SheetTitle className="sr-only">Account</SheetTitle>
        <div className="mx-auto mb-1 h-1 w-10 rounded-full bg-muted" />
        <MenuBody gmail={gmail} onNavigate={() => setOpen(false)} />
      </SheetContent>
    </Sheet>
  );
}
