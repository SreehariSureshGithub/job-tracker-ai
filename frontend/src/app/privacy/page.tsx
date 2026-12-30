import type { Metadata } from "next";

// Static, and readable without signing in: nothing here asks the backend for anything.
export const metadata: Metadata = { title: "Privacy · ApplTrack" };

const CONTACT = process.env.NEXT_PUBLIC_CONTACT_EMAIL;

/** Every statement has to match the code: change the two together. */
const SECTIONS: { title: string; points: string[] }[] = [
  {
    title: "What it reads",
    points: [
      "Your Google name, address and picture address, when you sign in. (Your Google account number is kept to recognise you.)",
      "Only if you connect Gmail: your mail, with permission to read only. It cannot send, change or delete anything in your mailbox.",
      "It looks at received and sent mail from the day you choose for the first import. Drafts, spam, trash, promotions and social mail are left out.",
      "For mail that looks like it is about a job it opens the text. From attachments it sees only the file names, never the content.",
    ],
  },
  {
    title: "What it stores",
    points: [
      "Your applications, their history, your notes and settings.",
      "Of each mail about a job: sender, subject, date, Gmail’s numbers for the mail and its conversation, a short summary of at most 280 characters, and what kind of mail it is.",
      "Questions it needs you to answer, with the facts it read from the mail (for example company, role, place, dates, link).",
      "When you signed in, and a mark that ends your sign-in later.",
      "How often Gemini was used for you, without any mail text.",
      "Your Gmail permission and, if you gave one, your Gemini key. Both are stored encrypted.",
    ],
  },
  {
    title: "What it never stores",
    points: [
      "The full text of a mail. When you open a mail in Needs review, its text is fetched from Gmail for that moment and shown to you, not saved.",
      "Attachments.",
      "Your Google password. The app never sees it.",
      "One-time codes: they are masked before a summary is saved.",
    ],
  },
  {
    title: "Who can see it",
    points: [
      "Other people who use the app cannot see your data, and the person who runs the app sees only your address, whether you are active, and when you joined and last signed in.",
      "But be aware: the person who runs the app has access to the database. They could technically see everything listed under “What it stores”.",
      "Backups of the database hold it too. They can keep your data for some time after you delete your account, until the backup itself is deleted.",
      "The app runs on services that hold data for it: Supabase (database), Render (server), Vercel (website) and Google.",
    ],
  },
  {
    title: "What goes to Gemini, and when",
    points: [
      "Without a Gemini key of your own, nothing of yours goes to Gemini. The app works without it: mail it cannot read for sure is shown to you as a question.",
      "With your key: the subject, sender, date and the first part of the text of mails that the app’s own rules could not read, together with the company and role of applications it might belong to; the text of a job post that you paste to be read; and counts for the weekly insight, without names.",
      "One-time codes are masked first. The masking is automatic and can miss something.",
      "On a free Gemini key, Google may use what is sent to improve its products, and people at Google may read it. With a paid key other rules apply. Google’s own terms decide this.",
      "You can remove your key at any time; nothing is sent after that.",
    ],
  },
  {
    title: "What it is used for",
    points: ["Gmail data is used only to keep your job tracker up to date. It is never sold and never used for adverts."],
  },
  {
    title: "Disconnect, download, delete",
    points: [
      "Disconnect Gmail: Settings, Gmail. The app withdraws its permission at Google and deletes the stored permission. Your applications stay.",
      "Download: Settings, Account. One zip with everything you see in the app.",
      "Delete: Settings, Account. Your Gmail permission is withdrawn, and your key and every row about you are deleted. After that you are no longer invited.",
      "You can also remove the permission yourself at myaccount.google.com/permissions.",
    ],
  },
];

export default function PrivacyPage() {
  return (
    <main className="mx-auto grid w-full max-w-2xl gap-6 px-4 py-8 text-sm leading-relaxed [overflow-wrap:anywhere] md:py-12">
      {/* plain links with a full page load: the wake-up screen did not run here */}
      {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
      <a href="/" className="inline-flex min-h-11 w-fit items-center underline underline-offset-2">
        Back to ApplTrack
      </a>
      <div className="grid gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Privacy</h1>
        <p>
          ApplTrack is a private job-application tracker. You can use it only if the person who runs it has invited you. This page says
          what it does with your data.
        </p>
      </div>
      {SECTIONS.map((s) => (
        <section key={s.title} className="grid gap-2">
          <h2 className="text-base font-semibold">{s.title}</h2>
          <ul className="grid list-disc gap-1.5 pl-5">
            {s.points.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </section>
      ))}
      <section className="grid gap-2">
        <h2 className="text-base font-semibold">Contact</h2>
        <p>
          Questions:{" "}
          {CONTACT ? (
            <a href={`mailto:${CONTACT}`} className="inline-flex min-h-11 items-center underline underline-offset-2 md:min-h-0">
              {CONTACT}
            </a>
          ) : (
            "ask the person who invited you."
          )}
        </p>
      </section>
    </main>
  );
}
