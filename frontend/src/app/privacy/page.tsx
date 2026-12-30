import type { Metadata } from "next";

// Static, and readable without signing in: nothing here asks the backend for anything.
export const metadata: Metadata = { title: "Privacy · ApplTrack" };

const CONTACT = process.env.NEXT_PUBLIC_CONTACT_EMAIL;

/** Every statement has to match the code: change the two together. */
const SECTIONS: { title: string; points: string[] }[] = [
  {
    title: "What it reads",
    points: [
      "When you sign in: your Google name, address and picture address. Your Google account number is kept to recognise you.",
      "Only if you connect Gmail: your mail, with permission to read only. The app cannot send, change or delete anything in your mailbox.",
      "It looks at received and sent mail from the day you choose for the import, and at new mail after that. If you choose no day, it starts two weeks back, or at your oldest application. Drafts, spam and trash are left out.",
      "Of every mail in that time it looks at the sender, the recipients, the subject, the date and Gmail’s short preview line. It opens the text of received mail that looks like it is about a job, and of all mail you sent, because an application can be among it.",
      "Of attachments it sees the file names, for example to recognise a CV. It never opens them.",
      "If you give it the link of a job post, it opens that page.",
    ],
  },
  {
    title: "What it stores",
    points: [
      "Your applications, their history, your notes and your settings.",
      "Of received mail that looks like it is about a job, also when it turns out not to be: sender, subject, date, Gmail’s numbers for the mail and its conversation, what kind of mail it is, and a short summary. The summary can quote a sentence or two of the mail.",
      "Of mail you sent about an application: the same. Of your other sent mail: only your own address, the date, Gmail’s numbers, and whether it was forwarded.",
      "Questions it needs you to answer, with what it read in the mail (for example company, role, place, dates, addresses you wrote to).",
      "When you were invited, joined and last signed in, and a record of each device that is signed in, which ends by itself after 30 days at the latest.",
      "When Gemini was used for you and for which mail (by Gmail’s number), without any text of the mail.",
      "Your Gmail permission and, if you gave one, your Gemini key. Both are stored encrypted.",
      "In your browser: a cookie that keeps you signed in, one that remembers that you have seen the welcome steps, and small display settings. There are no advertising or tracking cookies.",
    ],
  },
  {
    title: "What it never stores",
    points: [
      "The full text of a mail. When you open a mail in Needs review, its text is fetched from Gmail for that moment and shown to you, not saved.",
      "Attachments.",
      "Your Google password. The app never sees it.",
      "One-time codes that it recognises: they are masked before a subject or a summary is saved. This is automatic and can miss one.",
    ],
  },
  {
    title: "Who can see it",
    points: [
      "Other people who use the app cannot see your data. In the app, the person who runs it sees only your address, whether you are invited, active or blocked, and when you were invited, joined and last signed in.",
      "But be aware: the person who runs the app has access to the database, directly and with tools connected to it. They could technically see everything listed under “What it stores”, and they hold the secret that opens the encrypted parts.",
      "Backups of the database hold your data too. They can keep it after you delete your account, until the backup itself is deleted.",
      "The app runs on services that hold or pass on data for it: Supabase (database), Render (server), Vercel (website) and Google. They keep technical records of requests, which can include your network address. The app’s own error records hold no mail and no names.",
    ],
  },
  {
    title: "What goes to Gemini, and when",
    points: [
      "Gemini is Google’s AI. Without a Gemini key of your own, nothing of yours goes to it. The app works without it: mail it cannot read for sure is shown to you as a question.",
      "With your key, for received mail that the app’s own rules cannot read for sure: the subject, the part of the sender’s address after the @, and up to the first 2,000 characters of the text. Mail you have already answered yourself, and mail you sent, is not sent to Gemini.",
      "Also with your key: the text of a job post that you give the app to read, and, for the weekly sentence on your dashboard, counts from your search and the name of the job site that answers you most.",
      "Links, e-mail addresses, phone numbers, one-time codes and the names it recognises are taken out first. This is automatic and can miss something. Company names stay in.",
      "On a free Gemini key, Google may use what is sent to improve its products, and people may read it. Google’s own terms for the Gemini API say what applies to your key.",
      "You can remove your key at any time. After that nothing more is sent.",
    ],
  },
  {
    title: "What it is used for",
    points: [
      "Your Gmail data is used only to keep your job tracker up to date. It is never sold and never used for adverts.",
    ],
  },
  {
    title: "Disconnect, download, delete",
    points: [
      "Disconnect Gmail: Settings, Gmail. The app deletes the stored permission and asks Google to withdraw it. If Google does not confirm that, the app tells you, and you can withdraw it yourself. Your applications stay.",
      "Download: Settings, Account. One zip with your applications, their history, the stored facts about your mail, your questions and your settings. The Gmail permission and the Gemini key are not in it.",
      "Delete: Settings, Account. The app withdraws the Gmail permission in the same way, then deletes your key and every row about you from the database. After that you are no longer invited. The person who runs the app can also remove you; the same is deleted then.",
      "You can always remove the permission yourself at myaccount.google.com/permissions.",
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
