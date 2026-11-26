/**
 * Demo build (NEXT_PUBLIC_DEMO=true): talks only to the demo backend, which holds invented data in memory.
 * Each browser gets a random visitor id; the backend keeps a private copy of the demo data per id.
 */
export const DEMO = process.env.NEXT_PUBLIC_DEMO === "true";

const KEY = "jt.demo.visitor";
let memoryId: string | null = null;

function newId(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Stable per browser (localStorage), or per tab when storage is unavailable. */
export function visitorId(): string {
  try {
    const existing = window.localStorage.getItem(KEY);
    if (existing && /^[a-f0-9]{32}$/.test(existing)) return existing;
    const id = newId();
    window.localStorage.setItem(KEY, id);
    return id;
  } catch {
    memoryId = memoryId ?? newId();
    return memoryId;
  }
}

export function demoHeaders(): Record<string, string> {
  return DEMO && typeof window !== "undefined" ? { "X-Demo-Session": visitorId() } : {};
}
