import Link from "next/link";

import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** The body of the 404 and error pages: a short explanation and a way back. Never shows error details. */
export function ErrorView({
  code,
  title,
  children,
  onRetry,
  reference,
}: {
  code: string;
  title: string;
  children: React.ReactNode;
  onRetry?: () => void;
  /** an opaque id that matches the server log, safe to show */
  reference?: string;
}) {
  return (
    <main className="mx-auto grid min-h-[60dvh] w-full max-w-md content-center gap-4 px-4 py-16 text-center">
      <p className="text-sm font-medium text-muted-foreground">{code}</p>
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="text-sm text-muted-foreground">{children}</p>
      <div className="flex flex-wrap justify-center gap-2 pt-2">
        {onRetry && (
          <button type="button" onClick={onRetry} className={cn(buttonVariants(), "min-h-11 md:min-h-9")}>
            Try again
          </button>
        )}
        <Link href="/" className={cn(buttonVariants({ variant: "outline" }), "min-h-11 md:min-h-9")}>
          Go to the dashboard
        </Link>
      </div>
      {reference && <p className="meta pt-2">Reference: {reference}</p>}
    </main>
  );
}

export function errorReference(error: unknown): string | undefined {
  return error instanceof Error && "digest" in error && typeof error.digest === "string" ? error.digest : undefined;
}
