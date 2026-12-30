import { redirect } from "next/navigation";

import { AuthGate } from "@/components/auth-gate";
import { SyncProvider } from "@/components/sync-provider";
import { WelcomeView } from "@/components/welcome-view";

// Outside the (app) layout: no app shell and no automatic sync, only the rest of an import that was started here.
export default function WelcomePage() {
  if (process.env.NEXT_PUBLIC_DEMO === "true") redirect("/"); // the demo has no accounts
  return (
    <SyncProvider auto={false}>
      <AuthGate>
        <WelcomeView />
      </AuthGate>
    </SyncProvider>
  );
}
