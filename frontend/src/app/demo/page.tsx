import Link from "next/link";
import { redirect } from "next/navigation";

// On the real site, /demo points visitors at the separate demo deployment (invented data, no sign-in).
// In the demo build itself, it is just the dashboard.
export default function DemoPage() {
  if (process.env.NEXT_PUBLIC_DEMO === "true") redirect("/");
  const url = process.env.NEXT_PUBLIC_DEMO_URL;
  if (url) redirect(url);
  return (
    <main className="mx-auto grid min-h-dvh max-w-md place-content-center gap-2 p-6 text-center">
      <h1 className="page-title">Demo not deployed yet</h1>
      <p className="meta">The public demo runs as its own deployment with invented data. It has not been published.</p>
      <Link href="/" className="text-sm font-medium text-primary hover:underline">
        Back to the app
      </Link>
    </main>
  );
}
