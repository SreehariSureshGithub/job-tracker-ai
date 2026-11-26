export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

import { authReady } from "@/lib/auth-ready";
import { demoHeaders } from "@/lib/demo";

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

export async function api<T>(
  path: string,
  opts: { method?: string; query?: Query; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  // Everything except the auth endpoints themselves waits for the session check (see auth-ready.ts).
  if (!path.startsWith("/auth/")) await authReady;
  const res = await fetch(`${API_URL}${path}${qs(opts.query)}`, {
    method: opts.method ?? "GET",
    credentials: "include",
    headers: { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...demoHeaders() },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    signal: opts.signal,
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/me") && !window.location.pathname.startsWith("/login")) {
    window.location.replace("/login"); // session expired: hard redirect clears all client state
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    let message = `Request failed (${res.status})`;
    if (typeof detail === "string") message = detail;
    else if (detail?.message) message = detail.message;
    else if (Array.isArray(detail) && detail[0]?.msg) message = detail.map((d: { msg: string }) => d.msg).join("; ");
    const retry = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, message, detail, Number.isFinite(retry) && retry > 0 ? retry : undefined);
  }
  return res.json() as Promise<T>;
}
