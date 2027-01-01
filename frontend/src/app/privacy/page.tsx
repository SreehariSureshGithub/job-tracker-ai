import type { Metadata } from "next";

import { Logo } from "@/components/logo";

// Static, and readable without signing in: nothing here asks the backend for anything.
export const metadata: Metadata = { title: "Privacy · ApplTrack" };

const CONTACT = process.env.NEXT_PUBLIC_CONTACT_EMAIL;

/** Every statement has to match the code: change the two together. */
const SECTIONS: { title: string; points: string[] }[] = [
  {
    title: "The invitation",
    points: [
      "The person who runs the app enters your address. It is used to let you sign in and to send you the invitation e-mail. That e-mail is sent again only if they press the button for it.",
      "It is sent through Gmail from a Google account that they connected to the app for this. A copy with your address stays in the Sent folder of that account, also after you are deleted here. If no such account is connected, the app sends nothing and they write to you themselves.",
      "Only that account gave the app permission to send e-mail. The app does not ask you for it, and with that permission it cannot read any mail.",
      "The e-mail has no tracking: the app does not learn whether you opened it.",
    ],
  },
  {
    title: "What it reads",
    points: [
      "When you sign in: your Google name, address and picture address, and at the first time the time zone of your browser. Your Google account number is kept to recognise you.",
      "Only if you connect Gmail: your mail, with permission to read only. The app cannot send, change or delete anything in your mailbox.",
      "It looks at received and sent mail from the day you choose for the import, and at new mail after that. If you choose no day, it starts two weeks back, or at your oldest application. Drafts, spam and trash are left out.",
      "Of every mail in that time it looks at the sender, the recipients, the subject, the date, Gmail’s labels, its check of the sender and its short preview line.",
      "It opens the text of received mail that may be about a job: it reads like it, or it comes from a job site, from a contact or a company in your list, or in a conversation that is linked to an application. Private mail from such a person or company is opened too. It also opens all mail you sent, because an application can be among it, and all notices that a mail could not be delivered.",
      "Of attachments it sees the file names, for example to recognise a CV. It does not open them and does not store the names.",
      "If you give it the link of a job post, it opens that page.",
    ],
  },
  {
    title: "What it stores",
    points: [
      "Your applications, their history, your notes and your settings.",
      "Of received mail whose text it opened, or whose subject shows that it is only a job alert or an advert, also when it turns out not to be about a job: sender, subject, date, Gmail’s numbers for the mail and its conversation, what kind of mail it is, and a short summary. The summary can quote a sentence or two, so a very short mail can be in it whole.",
      "Of mail you sent that belongs to an application, or looks like one (for example because a CV is attached): the same. Of a notice that a mail could not be delivered, also a private one: the same as of received mail, which can name the address it was for. Of your other sent mail: only your own name and address, the date, Gmail’s numbers, and whether it was forwarded.",
      "Questions it needs you to answer, with what it read in the mail (for example company, role, place, dates, addresses you wrote to).",
      "Whether and when the invitation e-mail was sent to you.",
      "When you were invited, joined and last signed in, and a record of each sign-in without the name of the device. It stops working after 30 days at the latest and is deleted at a later sign-in, or with your account.",
      "When Gemini was used for you and for which mail (by Gmail’s number), without any text of the mail.",
      "Your Gmail permission and, if you gave one, your Gemini key. Both are stored encrypted. The last four characters of the key are readable, to show you which one it is.",
      "All of this is kept until you delete your account or the person who runs the app removes you. Being blocked deletes nothing.",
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
      "Other people who use the app cannot see your data. In the app, the person who runs it sees only your address, whether you are invited, active or blocked, when you were invited, joined and last signed in, and whether and when the invitation e-mail was sent.",
      "But be aware: the person who runs the app has access to the database. They could technically see everything listed under “What it stores”. They also connect other tools to it, which can include AI assistants of other companies.",
      "They also hold the secret that opens the encrypted parts. With it they could technically use your Gmail permission to read your whole mailbox, and use your Gemini key. The app has no function for that, but you have to trust them. Disconnecting Gmail takes the permission away once Google confirms it. A key that you remove here still exists at Google, and a backup can still hold it: to be sure, delete it on Google’s page too.",
      "Backups of the database hold your data too. They are on the computer of the person who runs the app and at Supabase, and can keep your data after you delete your account, until the backup itself is deleted.",
      "The app runs on services that hold or pass on data for it: Supabase (database), Render (server), Vercel (website) and Google. They keep technical records of requests, which can include your network address and your e-mail address. Your browser loads your picture from Google. The app’s own error records hold no mail and no names.",
    ],
  },
  {
    title: "What goes to Gemini, and when",
    points: [
      "Gemini is Google’s AI. Without a Gemini key of your own, nothing of yours goes to it. The app works without it: mail it cannot read for sure is shown to you as a question.",
      "With your key, for received mail that the app opened and its own rules cannot read for sure (this can be private mail, see “What it reads”): the subject, the part of the sender’s address after the @, and up to the first 2,000 characters of the text. Mail about which you have already answered the question yourself, and mail you sent, is not sent to Gemini.",
      "Also with your key: the text of a job post that you give the app to read, with the name of its site but not the full link, and, for the weekly sentence on your dashboard, counts from your search and the name of the job site that answers you most.",
      "Links, e-mail addresses, phone numbers, one-time codes and the names it recognises are taken out first. This is automatic and can miss something. Company names stay in.",
      "The app takes only a key from a Google project with billing switched on, because Google’s terms do not allow personal information on the free service. You must be 18 or older. Without such a key, do not add one: the app works without it. The app cannot check your project: you confirm it when you add the key, and that you did is stored with it. Google’s own terms for the Gemini API say what applies to your key.",
      "You can remove your key at any time. After that nothing more is sent.",
    ],
  },
  {
    title: "What it is used for",
    points: [
      "The app uses your Gmail data only to keep your list of applications up to date. It does not sell it and does not use it for adverts. What is sent to Gemini, and with which key, is said above.",
    ],
  },
  {
    title: "Disconnect, download, delete",
    points: [
      "Disconnect Gmail: Settings, Gmail. The app deletes the stored permission and asks Google to withdraw it. If Google does not confirm that, the app tells you, and you can withdraw it yourself. Your applications, questions and what is stored of your mail stay.",
      "Download: Settings, Account. One zip with your applications, their history, the stored facts about your mail, your questions and your settings. The Gmail permission, the Gemini key and the note about the invitation e-mail are not in it.",
      "Delete: Settings, Account. The app withdraws the Gmail permission in the same way, then deletes your key and every row about you from the database. After that you are no longer invited. The copy of the invitation e-mail in the Sent folder of the account that sent it is not deleted.",
      "The person who runs the app can also remove you; the same is deleted then. If Google does not confirm the withdrawal, the app tells them, not you. They can also block you: your data stays, and you cannot download or delete it yourself until they let you back in. Ask them.",
      "You can always remove the permission yourself at myaccount.google.com/permissions.",
    ],
  },
];

export default function PrivacyPage() {
  return (
    <main className="mx-auto grid w-full max-w-2xl gap-6 px-4 py-8 text-sm leading-relaxed [overflow-wrap:anywhere] md:py-12">
      <Logo large />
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
