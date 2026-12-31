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
  /** the application e-mail bounced and nothing has got through since */
  undelivered?: boolean;
};

export type ListResponse = { total: number; items: Application[] };

export type TimelineEvent =
  | { kind: "created"; at: string; actor: Actor; changes: []; source?: "import" | "app" }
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
    resets_at?: string;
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
    resets_at: string;
  };
  days: { date: string; calls: number; failed: number }[];
  last_error: { at: string; message: string } | null;
  day_boundary: string;
  /** false: there is no AI for this person; `waiting` e-mails stay unread by it */
  available?: boolean;
  waiting?: number;
  /** demo build: invented sample history, no AI calls */
  demo?: boolean;
};

/** A sync running (or just finished) on the server; the page polls /sync/status for it. */
export type SyncJob = {
  id: string;
  running: boolean;
  /** waiting for its turn: the server runs only a few syncs at once */
  queued?: boolean;
  started_at: string;
  finished_at: string | null;
  first_run: boolean;
  progress: { done: number; total: number } | null;
  /** the AI limiter is pausing the sync for this many more seconds */
  ai_wait: { seconds: number; reason: "minute" | "retry" } | null;
  warning: string | null;
  error: { message: string; reconnect_required: boolean } | null;
  summary: SyncSummary | null;
  away: AwayItem[];
};

export type SyncStatus = {
  syncing: boolean;
  last_sync_at: string | null;
  last_summary: SyncSummary | null;
  /** the last sync failed (and none has succeeded since) */
  last_error?: { at: string; message: string; error_id: string | null } | null;
  away: AwayItem[];
  job?: SyncJob | null;
  /** absent on a backend from before separate accounts */
  ai?: { available: boolean; waiting: number };
  /** absent on a backend that cannot disconnect Gmail yet */
  gmail?: SyncGmail;
  /** members only: the latest import of older mail */
  import?: ImportRun | null;
};

/** An import stays open (`finished_at` null) until a sync has gone through to its end. */
export type ImportRun = { since: string; chosen_at: string; finished_at: string | null };

export type WelcomeStep = "about" | "gmail" | "import" | "done";

/** GET and POST /welcome. */
export type Welcome = {
  show: boolean;
  step: WelcomeStep;
  gmail: { state: "connected" | "disconnected" | "not_connected"; expected_email: string };
  import: ImportRun | null;
  import_limits: { earliest: string; today: string; default_days: number };
  found: { applications: number; mails: number; questions: number };
};

/** GET /ai/key: what may be known about a person's own Gemini key. The key itself never comes back. */
export type AiKey = {
  allowed: boolean;
  saved: boolean;
  last4: string | null;
  added_at: string | null;
  state: "ok" | "used_up" | "refused" | null;
  message: string | null;
  key_page: string;
  consent: { version: string; points: string[]; billing: string };
  /** the pop-up that offers to add a key is still to be shown; absent on an older backend */
  offer?: boolean;
};

export type SyncGmail = {
  state: "connected" | "disconnected" | "not_connected";
  since: string | null;
  /** connected again, and the sync that catches up has not finished yet */
  first_sync_pending: boolean;
};

export type ReviewType = "unmatched_email" | "blocked_status_change" | "conflict" | "new_application" | "unsure_email";

export type ReviewEmail = {
  gmail_message_id: string;
  gmail_thread_id: string;
  app_code: string | null;
  from_address: string | null;
  subject: string | null;
  received_at: string | null;
  classification: string | null;
  confidence: number | string | null;
  summary: string | null;
  summary_source: "ai" | "rules" | "pending" | null;
  direction: "in" | "out" | null;
};

/** How the review page sorts open items; chosen by the backend, never derived from the type. */
export type ReviewGroup = "answer" | "duplicate" | "unconfirmed" | "other" | "unsure";

export type ReviewApp = Pick<Application, "app_code" | "company" | "role" | "status" | "status_locked" | "platform" | "updated_at" | "last_update_date">;

export type ReviewItem = {
  id: number;
  type: ReviewType;
  app_code: string | null;
  gmail_message_id: string | null;
  reason: string | null;
  status: "open";
  created_at: string;
  group: ReviewGroup;
  /** "YYYY-MM-DD": answer by then */
  deadline: string | null;
  /** bulk "create" can take it */
  can_create: boolean;
  payload: {
    suggested_app_code?: string;
    similar_app_code?: string;
    /** the other e-mails about the same job, newest first; absent on an item about one e-mail */
    related?: { id: string; date: string; subject: string | null; thread_id?: string }[];
    candidates?: string[];
    suggested_status?: Status;
    current_status?: Status;
    proposed_changes?: Record<string, unknown>;
    draft?: { company?: string | null; role?: string | null; location?: string | null; status?: Status | null; platform?: string | null; date_applied?: string | null; contact?: string | null; job_ref?: string | null };
    to?: string[];
    action_needed?: string | null;
    direction?: "in" | "out";
    subject?: string;
    summary?: string;
  };
  email: ReviewEmail | null;
  applications: ReviewApp[];
};

export type ReviewList = {
  total: number;
  counts: Partial<Record<ReviewType, number>>;
  groups: Record<ReviewGroup, number>;
  items: ReviewItem[];
};

/** GET /review/{id}/email. `text` is plain text and may be empty. */
export type ReviewEmailText = {
  subject: string;
  from: string | null;
  received_at: string | null;
  text: string;
  source: "gmail" | "summary";
  /** false: disconnected, so only the summary is there */
  gmail_connected?: boolean;
};

/** The six answers to mail that could not be read. */
export type UnsureKind = "received" | "rejection" | "interview" | "test" | "reply" | "not_job";

export type AnswerResult = { item_id: number; status: string; item: ReviewItem | null; application: Application | null; app_code: string | null };

export type BulkResult = {
  results: { id: number; ok: boolean; status: string | null; app_code: string | null; error: string | null }[];
  done: number;
  failed: number;
};

export type FollowUpDue = {
  app_code: string;
  company: string;
  role: string;
  contact: string | null;
  last_contact: string;
  days_since: number;
  follow_up_count: number;
  updated_at: string;
  is_ghosted: boolean;
  due_on?: string;
  undelivered?: boolean;
};

export type ActionPanel = {
  follow_ups_due: FollowUpDue[];
  follow_up_after_days: number;
  interviews: {
    timed: { app_code: string; company: string; role: string; interview_at: string }[];
    untimed: { app_code: string; company: string; role: string }[];
  };
  needs_review: number;
};

export type Insight = { week: string; text: string; source: "ai" | "template"; generated_on: string };

export type Extracted = {
  fields: { company: string | null; role: string | null; location: string | null; platform: string | null };
  source: "page" | "ai" | "page+ai" | "none";
  note: string | null;
};

export type NotificationItem = {
  id: string;
  kind: "interview" | "assessment" | "reply" | "review" | "followup";
  title: string;
  detail: string | null;
  at: string | null;
  href: string;
  app_code: string | null;
  status: Status | null;
  read: boolean;
  /** the follow-up group: the per-application ids it stands for (marking it read marks these) */
  member_ids?: string[];
  count?: number;
};

export type ActivityItem = {
  id: string;
  at: string;
  actor: "user" | "claude" | "app" | "email";
  kind: "created" | "status" | "followup" | "edit" | "email_in" | "email_out" | "review";
  app_code: string | null;
  company: string | null;
  role: string | null;
  title: string;
  detail: string | null;
  status?: Status;
  /** consecutive events with the same actor and group collapse into one row */
  group?: string;
  /** that row's sentence, with {n} for the count */
  group_title?: string;
};
