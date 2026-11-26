import { redirect } from "next/navigation";
import { Suspense } from "react";
import { LoginView } from "@/components/login-view";

export default function LoginPage() {
  if (process.env.NEXT_PUBLIC_DEMO === "true") redirect("/"); // the demo has no sign-in
  return (
    <Suspense fallback={null}>
      <LoginView />
    </Suspense>
  );
}
