/**
 * Is the backend awake? Free-tier hosting puts it to sleep; the wake-up screen (WakeGate) polls /health and marks it up.
 * `api()` never waits for this on a warm backend: it only holds a request back (and sends it once more) when that
 * request failed before the backend was known to be up, so a cold start never surfaces as an error.
 */
let up = false;
let resolveUp: () => void = () => {};
export const backendUp = new Promise<void>((resolve) => {
  resolveUp = resolve;
});

export function markBackendUp(): void {
  if (!up) {
    up = true;
    resolveUp();
  }
}

export const isBackendUp = () => up;

/** Requests api() has started and not yet finished (so the wake-up screen knows whether data is on its way). */
let pending = 0;
export const hasPendingRequests = () => pending > 0;
export function trackRequest<T>(p: Promise<T>): Promise<T> {
  pending++;
  return p.finally(() => {
    pending--;
  });
}

/** The first API response that is not a health check (the wake-up screen's "first data" stage listens for it). */
const firstDataListeners = new Set<() => void>();
let sawData = false;

export function noteApiResponse(): void {
  if (sawData) return;
  sawData = true;
  firstDataListeners.forEach((f) => f());
  firstDataListeners.clear();
}

export function onFirstApiResponse(f: () => void): () => void {
  if (sawData) {
    f();
    return () => {};
  }
  firstDataListeners.add(f);
  return () => firstDataListeners.delete(f);
}
