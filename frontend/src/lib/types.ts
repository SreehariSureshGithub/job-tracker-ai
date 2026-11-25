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
  interview_at: string | null;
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
      direction: "in" | "out";
    };

export type Actor = "claude" | "app" | "user";

export type DuplicateMatch = Pick<Application, "app_code" | "company" | "role" | "status" | "date_applied">;

export type AwayItem = {
  gmail_message_id: string;
  app_code: string | null;
  company: string | null;
  role: string | null;
  subject: string;
  classification: "Rejection" | "Interview" | "Assessment" | "Recruiter Reply" | string;
  summary: string;
  action_needed?: string | null;
  status_from: Status | null;
  status_to: Status | null;
  received_at: string;
  needs_review: boolean;
};

export type SyncSummary = {
  partial: boolean;
  in_mailbox: number;
  new_messages: number;
  relevant: number;
  ignored: number;
  matched: number;
  unmatched: number;
  applications_updated: number;
  status_changes: number;
  review_items: number;
  conflicts: number;
  by_rules: number;
  by_ai?: number;
  pending: number;
  pending_left?: number;
  backlog_resolved?: number;
  errors: number;
  ai?: {
    configured: boolean;
    calls?: number;
    resolved?: number;
    daily_limit_hit?: boolean;
    stopped_reason?: string | null;
    resets_at_dubai?: string;
  };
};

export type AiUsage = {
  configured: boolean;
  model: string;
  rpm_limit: number;
  today: {
    used: number;
    failed: number;
    limit: number;
    remaining: number;
    tokens_in: number;
    tokens_out: number;
    resets_in_seconds: number;
    resets_at_dubai: string;
  };
  days: { date: string; calls: number; failed: number }[];
  last_error: { at: string; message: string } | null;
  day_boundary: string;
};

export type SyncStatus = {
  syncing: boolean;
  last_sync_at: string | null;
  last_summary: SyncSummary | null;
  away: AwayItem[];
};
