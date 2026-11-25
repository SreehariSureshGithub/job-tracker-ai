export const STATUSES = [
  "Waiting for Reply",
  "Under Review",
  "Moved to Next Stage",
  "Interview Scheduled",
  "Offer",
  "Rejected",
  "Withdrawn",
  "Ghosted",
] as const;

export const PLATFORMS = [
  "LinkedIn",
  "Indeed",
  "Direct Email",
  "Bayt",
  "Naukrigulf",
  "Company Website",
  "Referral",
  "Other",
] as const;

export type Status = (typeof STATUSES)[number];
export type Platform = (typeof PLATFORMS)[number];

export type Application = {
  app_code: string;
  date_applied: string;
  company: string;
  role: string;
  location: string | null;
  platform: Platform;
  job_ref: string | null;
  contact: string | null;
  status: Status;
  last_update_date: string;
  latest_reply_summary: string | null;
  notes: string | null;
  gmail_thread_ids: string[];
  follow_up_count: number;
  last_follow_up_date: string | null;
  status_locked: boolean;
  updated_by: "claude" | "app" | "user";
  created_at: string;
  updated_at: string;
  // computed by the backend
  is_ghosted: boolean;
  display_status: Status;
};

export type ListResponse = { total: number; items: Application[] };

export type TimelineEvent =
  | { kind: "created"; at: string; actor: Actor; changes: [] }
  | { kind: "updated"; at: string; actor: Actor; changes: { field: string; from: unknown; to: unknown }[] }
  | {
      kind: "email";
      at: string;
      classification: string | null;
      summary: string | null;
      summary_source: "ai" | "rules" | "pending" | null;
      subject: string | null;
      from_address: string | null;
    };

export type Actor = "claude" | "app" | "user";

export type DuplicateMatch = Pick<Application, "app_code" | "company" | "role" | "status" | "date_applied">;
