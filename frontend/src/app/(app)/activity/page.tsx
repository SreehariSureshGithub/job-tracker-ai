import { ActivityList } from "@/components/activity-feed";

export default function ActivityPage() {
  return (
    <div className="grid grid-cols-1 gap-4">
      <div>
        <h1 className="page-title">Activity</h1>
        <p className="meta mt-0.5">Everything that happened: your changes, Claude&apos;s, the app&apos;s, and every e-mail in and out.</p>
      </div>
      <div className="surface p-2">
        <ActivityList />
      </div>
    </div>
  );
}
