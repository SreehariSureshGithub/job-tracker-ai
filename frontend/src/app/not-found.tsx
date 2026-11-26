import type { Metadata } from "next";

import { ErrorView } from "@/components/error-view";

export const metadata: Metadata = { title: "Page not found · Job Tracker AI" };

export default function NotFound() {
  return (
    <ErrorView code="404" title="This page doesn't exist">
      The link may be old, or the application it pointed to has a different code now.
    </ErrorView>
  );
}
