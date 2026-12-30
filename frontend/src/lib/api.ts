export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

import { authReady } from "@/lib/auth-ready";
import { backendUp, isBackendUp, markBackendUp, noteApiResponse, trackRequest } from "@/lib/backend-status";
import { demoHeaders } from "@/lib/demo";
import { leavePage, personHeaders } from "@/lib/session";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown,
    /** seconds, from a 429's Retry-After header */
    public retryAfter?: number,
  ) {
    super(message);
  }
}

type Query = Record<string, string | number | boolean | string[] | undefined | null>;

function qs(query?: Query): string {
  if (!query) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => p.append(k, x));
    else p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** `blob`: the answer is a file, not JSON. */
type Options = { method?: string; query?: Query; body?: unknown; signal?: AbortSignal; blob?: boolean };

export function api<T>(
  path: string,
  opts: Options = {},
): Promise<T> {
  return trackRequest(request<T>(path, opts));
}

async function request<T>(
  path: string,
  opts: Options = {},
): Promise<T> {
  // Everything except the auth endpoints themselves waits for the session check (see auth-ready.ts).
  if (!path.startsWith("/auth/")) await authReady;
  // Who the page belongs to goes with every data request, and with the one change made under /auth.
  const person = !path.startsWith("/auth/") || opts.method === "PATCH" ? personHeaders() : {};
  const send = () =>
    fetch(`${API_URL}${path}${qs(opts.query)}`, {
      method: opts.method ?? "GET",
      credentials: "include",
      headers: { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...demoHeaders(), ...person },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
  // A sleeping free-tier backend: a request that fails before the backend is known to be up waits for the wake-up
  // screen to see it answer, then goes once more. A warm backend never waits here.
  let res: Response;
  try {
    res = await send();
  } catch (e) {
    if (isBackendUp() || opts.signal?.aborted) throw e;
    await backendUp;
    res = await send();
  }
  if (!isBackendUp() && [502, 503, 504].includes(res.status)) {
    await backendUp;
    res = await send();
  }
  if (res.status < 500) markBackendUp();
  noteApiResponse();
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/me") && !window.location.pathname.startsWith("/login")) {
    leavePage("/login"); // session expired
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    if (detail?.code === "other_person") leavePage("/");
    let message = `Request failed (${res.status})`;
    if (typeof detail === "string") message = detail;
    else if (detail?.message) message = detail.message;
    else if (Array.isArray(detail) && detail[0]?.msg) message = detail.map((d: { msg: string }) => d.msg).join("; ");
    const retry = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, message, detail, Number.isFinite(retry) && retry > 0 ? retry : undefined);
  }
  return (opts.blob ? res.blob() : res.json()) as Promise<T>;
}
