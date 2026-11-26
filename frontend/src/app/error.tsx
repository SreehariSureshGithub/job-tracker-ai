"use client"; // Error boundaries must be Client Components

import { ErrorView, errorReference } from "@/components/error-view";

/** Unexpected errors on pages outside the app shell (sign-in, demo). Shows no error details. */
export default function Error({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <ErrorView code="Error" title="Something went wrong" onRetry={retry} reference={errorReference(error)}>
      This page hit an unexpected problem. Trying again usually works; your data is not affected.
    </ErrorView>
  );
}
