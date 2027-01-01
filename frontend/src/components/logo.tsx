import { cn } from "@/lib/utils";

/** The mark: an A over one point, for everything in one place. The same drawing is in app/icon.svg and the icon files. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={cn("size-6 shrink-0", className)}>
      <rect width="32" height="32" rx="8" className="fill-primary" />
      <path
        d="M7.5 24 14.6 9.6a1.6 1.6 0 0 1 2.8 0L24.5 24"
        fill="none"
        strokeWidth="3.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="stroke-primary-foreground"
      />
      <circle cx="16" cy="21.6" r="2.7" className="fill-primary-foreground" />
    </svg>
  );
}

/** The mark with the name. `large` is for pages without the app around them. */
export function Logo({ large, className }: { large?: boolean; className?: string }) {
  return (
    <span className={cn("inline-flex items-center", large ? "gap-2.5" : "gap-2", className)}>
      <LogoMark className={large ? "size-9" : undefined} />
      <span className={cn("font-semibold tracking-tight", large ? "text-xl" : "text-sm")}>ApplTrack</span>
    </span>
  );
}
