"use client";

import { ThemeProvider } from "next-themes";
import { Toaster } from "@/components/ui/sonner";

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      {children}
      {/* On mobile, lift toasts above the bottom nav (64px) so they never cover it. */}
      <Toaster
        position="bottom-right"
        mobileOffset={{ bottom: 80, left: 16, right: 16 }}
        toastOptions={{ classNames: { actionButton: "!h-11 !px-4 md:!h-7 md:!px-2" } }}
      />
    </ThemeProvider>
  );
}
