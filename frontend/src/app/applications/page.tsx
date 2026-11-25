import { Suspense } from "react";
import { ApplicationsView } from "@/components/applications-view";
import { Skeleton } from "@/components/ui/skeleton";

export default function ApplicationsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <ApplicationsView />
    </Suspense>
  );
}
