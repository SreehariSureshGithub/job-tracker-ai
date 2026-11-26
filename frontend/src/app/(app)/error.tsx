"use client"; // Error boundaries must be Client Components

import { ErrorView, errorReference } from "@/components/error-view";

/** Unexpected errors inside the app: the sidebar and header stay, this replaces only the page. No error details. */
export default function Error({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <ErrorView code="Error" title="This page couldn't be shown" onRetry={retry} reference={errorReference(error)}>
      Something unexpected happened while showing it. Trying again usually works; nothing was changed.
    </ErrorView>
  );
}
