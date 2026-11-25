import { Suspense } from "react";
import { ApplicationDetail } from "@/components/application-detail";
import { Skeleton } from "@/components/ui/skeleton";

export default function ApplicationDetailPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ApplicationDetail />
    </Suspense>
  );
}
