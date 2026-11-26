"use client";

import { useCallback, useSyncExternalStore } from "react";

const listeners = new Map<string, Set<() => void>>();
const memory = new Map<string, boolean>(); // when storage is blocked: remembered for this page view only

function read(key: string, fallback: boolean): boolean {
  try {
    const v = window.localStorage.getItem(key);
    return v === null ? (memory.get(key) ?? fallback) : v === "1";
  } catch {
    return memory.get(key) ?? fallback;
  }
}

/** A boolean preference kept in this browser (e.g. sidebar collapsed). Works, unremembered, when storage is blocked. */
export function useStoredFlag(key: string, fallback: boolean): [boolean, (v: boolean) => void] {
  const value = useSyncExternalStore(
    (cb) => {
      const set = listeners.get(key) ?? new Set();
      set.add(cb);
      listeners.set(key, set);
      return () => set.delete(cb);
    },
    () => read(key, fallback),
    () => fallback,
  );
  const set = useCallback(
    (v: boolean) => {
      memory.set(key, v);
      try {
        window.localStorage.setItem(key, v ? "1" : "0");
      } catch {
        /* private mode: still works for this page view */
      }
      listeners.get(key)?.forEach((l) => l());
    },
    [key],
  );
  return [value, set];
}
