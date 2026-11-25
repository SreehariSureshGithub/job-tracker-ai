import Link from "next/link";

export function ComingSoon({ title, step, children }: { title: string; step: number; children?: React.ReactNode }) {
  return (
    <div className="grid gap-3">
      <h1 className="text-2xl font-semibold">{title}</h1>
      <div className="rounded-lg border border-dashed p-10 text-center">
        <p className="font-medium">Coming in build step {step}</p>
        <p className="mt-1 text-sm text-muted-foreground">{children}</p>
        <Link href="/applications" className="mt-4 inline-flex min-h-11 items-center text-sm underline">
          Go to Applications
        </Link>
      </div>
    </div>
  );
}
