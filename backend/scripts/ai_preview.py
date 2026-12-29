"""Preview what WOULD be sent to Gemini, without calling it. Reads the owner's Gmail (read-only) and rows.

    cd backend && python -m scripts.ai_preview [N] [--show]

For the N oldest pending e-mails (default 20) it builds the exact prompt the sync would send and runs a LEAK CHECK on
it: e-mail addresses, phone numbers and your/the sender's known names that survived redaction (should all be 0).
Nothing is sent anywhere and no AI quota is used. Default output is counts only; --show also prints the redacted
subject and the first lines of each body so you can judge the redaction yourself.
"""
import sys

from app import emails_repo, gmail, people
from app.config import get_settings
from app.db import owner_db
from app.mail_text import clean_body
from app.prompting import build_prompt, email_part, known_names, leaks


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    n = int(args[0]) if args else 20
    show = "--show" in sys.argv
    s = get_settings()
    client = owner_db()  # only the owner's mail ever goes to Gemini, so only his is previewed
    rows = emails_repo.pending_emails(client, n)
    if not rows:
        print("No pending e-mails.")
        return 0
    service = gmail.gmail_service(gmail.get_credentials(client, s))
    full = gmail.GmailSource(service).fetch_full([r["gmail_message_id"] for r in rows])
    own = [s.own_name, people.owner().name or "", s.allowed_email.split("@")[0],
           emails_repo.own_display_name(client) or ""]
    totals = {"email_addresses": 0, "phone_numbers": 0, "known_names": 0}
    sizes = []
    for r in rows:
        if r["gmail_message_id"] not in full:
            continue
        meta, body = full[r["gmail_message_id"]]
        names = known_names(own, meta.from_header, meta.to_header)
        prompt = build_prompt(from_header=meta.from_header, subject=meta.subject, body=clean_body(body.text, body.html), names=names)
        found = leaks(prompt, names)
        for k, v in found.items():
            totals[k] += v
        sizes.append(len(prompt))
        if show:
            tail = email_part(prompt)
            head = prompt.split("Subject: ", 1)[1].split("\n", 1)[0]
            print(f"--- {r['gmail_message_id'][:8]}  subject: {head}\n{tail[:400].strip()}\n")
        if any(found.values()):
            print(f"LEAK in {r['gmail_message_id'][:8]}: {found}")
    print(f"prompts built: {len(sizes)} | avg {sum(sizes) // max(1, len(sizes))} chars (~{sum(sizes) // max(1, len(sizes)) // 4} tokens)")
    print("leak check (all should be 0):", totals)
    print("known name tokens in use:", len(known_names(own, None)), "(own name configured:", bool(s.own_name.strip()), ")")
    return 0 if not any(totals.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
