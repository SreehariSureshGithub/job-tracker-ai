import { cn } from "@/lib/utils";

/** To /privacy in a new tab, so that what is half done on this page stays as it is. */
export function PrivacyLink({ className, children = "Privacy" }: { className?: string; children?: React.ReactNode }) {
  return (
    <a
      href="/privacy"
      target="_blank"
      className={cn("inline-flex min-h-11 w-fit items-center underline underline-offset-2 hover:text-foreground md:min-h-0", className)}
    >
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  );
}
