import { AppShell } from "@/components/app-shell";
import { AuthGate } from "@/components/auth-gate";
import { SyncBar } from "@/components/sync-bar";
import { SyncProvider } from "@/components/sync-provider";

// The shell (sidebar / bottom nav) renders outside the gate so it is part of the static shell. The gate wraps
// only the page content: it always renders its children, and data requests wait for the session check.
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <AppShell>
      <AuthGate>
        <SyncProvider>
          <SyncBar />
          {children}
        </SyncProvider>
      </AuthGate>
    </AppShell>
  );
}
