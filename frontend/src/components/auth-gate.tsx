"use client";

import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import { markAuthReady } from "@/lib/auth-ready";

export type User = { email: string; name: string | null; picture?: string | null };

const UserCtx = createContext<User | null>(null);
export const useUser = () => useContext(UserCtx);

/** Ends the session on the server, then returns to the login page. */
export function useSignOut() {
  const router = useRouter();
  return async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  };
}

/**
 * Verifies the session. It always renders `children` (so every page is part of the static shell); `api()`
 * holds back all data requests until this check passes, and an invalid session redirects to /login.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    api<User>("/auth/me")
      .then((u) => {
        setUser(u);
        markAuthReady();
      })
      .catch((e: Error) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/login");
        else setFailed(e.message);
      });
  }, [router]);

  if (failed)
    return (
      <div role="alert" className="mx-auto mt-24 max-w-md rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
        Could not reach the server: {failed}
      </div>
    );

  return <UserCtx.Provider value={user}>{children}</UserCtx.Provider>;
}
