import { AppShell } from "@/components/app-shell";
import { AuthGate } from "@/components/auth-gate";
import { SyncProvider } from "@/components/sync-provider";

// AuthGate always renders its children (so the whole shell is part of the static shell) and provides the user to the
// account menu; data requests wait for the session check. SyncProvider sits outside so the header can show sync state.
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <SyncProvider>
      <AuthGate>
        <AppShell>{children}</AppShell>
      </AuthGate>
    </SyncProvider>
  );
}
