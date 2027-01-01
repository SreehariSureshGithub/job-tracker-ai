"use client";

import { PermissionsLink } from "@/components/settings-view";
import { buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { APP_HOST } from "@/lib/site";
import { cn } from "@/lib/utils";

/** The Google account that invitation e-mails go out from. */
export type Sending = { state: "off" | "on" | "stopped" };

/** What came of the last try to send somebody the invitation. */
export type Invitation = { state: "sent" | "not_sent" | "unclear"; at: string; reason: string | null };

const REASONS: Record<string, string> = {
  stopped: "Invitation e-mails had stopped.",
  unreachable: "Google could not be reached. Try again later.",
  refused: "Google did not accept the e-mail.",
  limit: "The limit of 50 e-mails in 24 hours is reached. Try again later.",
  too_soon: "An e-mail went to this address less than 10 minutes ago. Wait a little, then send it again.",
  address: "ApplTrack cannot write an e-mail to this address. Copy the invitation text and send it yourself.",
};

const UNCLEAR = "Not sure if the e-mail was sent. Look in the Sent folder of the sending address before you send it again.";

/** What went wrong with an e-mail; null: nothing did. */
export function trouble(i: Invitation | null | undefined): string | null {
  if (!i || i.state === "sent") return null;
  return i.state === "unclear" ? UNCLEAR : ["E-mail not sent.", REASONS[i.reason ?? ""]].filter(Boolean).join(" ");
}

/** Why `/settings?sending=<code>` came back from Google without a connection. */
function noticeText(code: string): React.ReactNode {
  switch (code) {
    case "cancelled":
      return "Not connected, because the request was cancelled.";
    case "not_granted":
      return "Not connected, because the permission to send was not given. Try again and allow sending e-mail on Google’s screen.";
    case "expired":
      return "The request expired. Please try again.";
    case "no_refresh_token":
      return (
        <>
          Google did not return a lasting permission. Remove ApplTrack in that Google account, then connect it again. If the
          account also reads Gmail for ApplTrack, that ends too.
          <PermissionsLink />
        </>
      );
    default:
      return "The account could not be connected. Please try again.";
  }
}

/** Settings, People: only while no invitation e-mail can go out. While they can, there is nothing to say. */
export function SendingLine({ state, notice }: { state: Sending["state"]; notice: string | null }) {
  if (state === "on") return null;
  const stopped = state === "stopped";
  return (
    <div className="grid min-w-0 gap-2 rounded-md bg-muted p-3 text-[0.8125rem] [overflow-wrap:anywhere]">
      {notice && notice !== "connected" && <div role="status">{noticeText(notice)}</div>}
      <p className="font-medium">{stopped ? "Invitation e-mails have stopped." : "Invitation e-mails are off."}</p>
      <p className="meta">
        Google shows its warning here too: press &ldquo;Advanced&rdquo;, then &ldquo;Go to {APP_HOST} (unsafe)&rdquo;.
      </p>
      <a
        href={`${API_URL}/auth/connect-sending`}
        aria-label={`${stopped ? "Connect again" : "Connect"}: the Google account that sends the invitations`}
        className={cn(buttonVariants({ variant: "outline" }), "w-fit")}
      >
        {stopped ? "Connect again" : "Connect"}
      </a>
    </div>
  );
}
