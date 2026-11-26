/**
 * Every word on the wake-up screen (shown while a sleeping free-tier backend starts). Edit freely: nothing else in the
 * code holds these texts. `demo` is the public demo; `real` is the signed-in app.
 */
export const GITHUB_README_URL = "https://github.com/SreehariSureshGithub/job-tracker-ai#readme";

export type WakeCopy = {
  title: string;
  /** stays up for the whole wake-up */
  message: string;
  /** ticked off as each one really happens: backend answers, database answers, first data arrives, ready */
  stages: [string, string, string, string];
  /** small rotating line about how the app is built */
  tipLabel: string;
  tips: string[];
  slowTitle: string;
  slowMessage: string;
  retry: string;
  readme: string;
};

const SHARED_TIPS = [
  "The backend is a FastAPI (Python) service on Render; this page is Next.js on Vercel.",
  "Most recruiter e-mails are classified by plain rules. Gemini only sees the ones the rules are unsure about.",
  "Every change records who made it: you, the app, or Claude, which edits the same database.",
  "Gemini calls are rate limited per minute and per day, and a sync never fails because of the AI.",
  "A status only changes from mail on the application's own thread, or from a sender Gmail verified.",
];

export const WAKE_COPY: { demo: WakeCopy; real: WakeCopy } = {
  demo: {
    title: "Waking up the demo",
    message:
      "This demo's backend runs on Render's free tier, which puts the server to sleep when no one is using it. " +
      "You're waking up a real server, so this takes up to a minute. Thanks for waiting!",
    stages: ["Waking the backend server", "Connecting to the database", "Loading demo data", "Ready"],
    tipLabel: "Under the hood",
    tips: [
      "Everything here is invented data. Your changes stay in a private in-memory copy for this browser.",
      ...SHARED_TIPS,
    ],
    slowTitle: "Taking longer than usual",
    slowMessage: "The server is still starting. You can keep waiting, try again, or read about the project on GitHub.",
    retry: "Retry",
    readme: "Read the README on GitHub",
  },
  real: {
    title: "Waking up the server",
    message: "The backend sleeps on Render's free tier when it isn't in use. Waking it takes up to a minute.",
    stages: ["Waking the backend server", "Connecting to the database", "Checking your sign-in", "Ready"],
    tipLabel: "Under the hood",
    tips: [
      "Your data lives in Supabase Postgres, with row-level security so the public API keys can read nothing.",
      ...SHARED_TIPS,
    ],
    slowTitle: "Taking longer than usual",
    slowMessage: "The server or the database is still starting. Keep waiting, or try again.",
    retry: "Retry",
    readme: "Read the README on GitHub",
  },
};
