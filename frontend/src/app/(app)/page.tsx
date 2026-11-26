import { DashboardView } from "@/components/dashboard/dashboard-view";

export default function DashboardPage() {
  return (
    <div className="@container grid grid-cols-1 gap-4">
      <h1 className="page-title">Dashboard</h1>
      <DashboardView />
    </div>
  );
}
