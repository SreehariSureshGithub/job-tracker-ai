/**
 * Gate for API calls. Pages render immediately (so they are part of the static shell), but no data request
 * leaves the browser until AuthGate has confirmed the session. If the session is invalid the promise never
 * resolves and the visitor is redirected to /login, so unauthenticated requests are never sent.
 */
let resolveReady: () => void = () => {};
export const authReady = new Promise<void>((resolve) => {
  resolveReady = resolve;
});
export const markAuthReady = () => resolveReady();
