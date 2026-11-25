import { Suspense } from "react";
import { LoginView } from "@/components/login-view";

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginView />
    </Suspense>
  );
}
