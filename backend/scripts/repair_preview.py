"""What is wrong in the tracker today, judged from the mail: proposals only, nothing is written (spec section 5).

The sync never changes the company or role of an application and never takes a link away. This compares every
application with the complete templates that are linked to it (by its threads or by a stored e-mail), and reads the
replay's own result for what should be added, attached elsewhere or marked as not delivered. No rule here knows an
application, a company or a message: a proposal comes from what the two disagree on.

The order matters. Corrections are worked out first and applied to the preview's own copy of the applications; the replay
then runs again on that copy, so that a job a correction explains is never also listed as a new application.
"""
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.classifier import STATUS_FOR_CLASS
from app.filing import another_attempt, closes_a_later_attempt, distinct_jobs, local_date
from app.followups import mail_facts
from app.gmail import MailBody, MailMeta
from app.intake import CONFIRMING_EVENTS, EVENT_CLASS, Reading, platform_of, read_mail
from app.mail_templates import JobEvent
from app.matcher import (
    DIFFERENT, SAME, Index, app_requisitions, build_index, compare_company, compare_role, confirms, match_job, other_number,
    other_posting, postings, requisitions, same_opening,
)
from app.status_rules import APPLY, REVIEW, decide_status
from app.trust import sender_verified


@dataclass
class Seen:
    meta: MailMeta
    reading: Reading

    @property
    def jobs(self) -> list[JobEvent]:
        return distinct_jobs(self.reading.jobs) if self.reading.complete else []

    def date_of(self, job: JobEvent):
        return job.applied_on or local_date(self.meta.received_at)


def read_all(fetched: dict[str, tuple[MailMeta, MailBody]]) -> dict[str, Seen]:
    """Every incoming e-mail the replay opened, read again (pure, no I/O)."""
    return {
        mid: Seen(meta, read_mail(meta.from_header, meta.subject, body.text, body.html, received_at=meta.received_at))
        for mid, (meta, body) in fetched.items()
        if not meta.is_sent
    }


def numbers(job: JobEvent) -> frozenset[str]:
    return requisitions(job.job_ref, job.role)


def about(job: JobEvent, app: dict[str, Any]) -> bool:
    """Could this be said about this application? Only a clear difference says no. A requisition number outweighs a
    short or unclear name; under another employer's name it counts only with plainly the same title."""
    if other_number(numbers(job), app):
        return False
    if numbers(job) & app_requisitions(app):
        if compare_company(job.company, app.get("company")) == DIFFERENT:
            return compare_role(job.role, app.get("role")) == SAME
        return not job.role or compare_role(job.role, app.get("role")) != DIFFERENT
    if other_posting(job.job_ref, app.get("job_ref")) and compare_company(job.company, app.get("company")) == SAME \
            and compare_role(job.role, app.get("role")) == SAME:
        return False  # LinkedIn's numbers: two openings with one name
    return compare_company(job.company, app.get("company")) != DIFFERENT and (
        not job.role or compare_role(job.role, app.get("role")) != DIFFERENT)


def named(app: dict[str, Any]) -> str:
    return f"{app['app_code']} {app.get('company')} | {app.get('role')}"


def evidence(seen: Seen) -> str:
    return f"{local_date(seen.meta.received_at)} \"{seen.meta.subject[:70]}\""


def _matched(idx: Index, seen: Seen, job: JobEvent):
    """By name and number, as the sync matches it (a day of applying only where the mail states one)."""
    return match_job(idx, job.company, job.role, platform_of(seen.meta.from_header), event=job.event,
                     applied_on=seen.date_of(job), posted=postings(job.job_ref),
                     refs=requisitions(job.job_ref, job.role, seen.meta.subject if len(seen.jobs) == 1 else None))


def _tracked(store) -> list[dict[str, Any]]:
    """The applications as they are, each with the LinkedIn number the replay found for it: without that, a second
    opening's mail stored on the first one looks like its own."""
    found = {a["app_code"]: a.get("job_ref") for a in store.apps}
    return [{**a, "job_ref": found[code]} if not a.get("job_ref") and postings(found.get(code)) else a
            for code, a in store.orig_apps.items() if not code.startswith("NEW-")]


def twice(new: list[dict[str, Any]], existing: list[dict[str, Any]]) -> list[str]:
    """Each proposed application that is another one's job, by company and title or by requisition number."""
    out = []
    for n, app in enumerate(new):
        out += [f"{app['app_code']} is {other['app_code']}" for other in [*existing, *new[:n]] if same_opening(app, other)]
    return out


class Plan:
    def __init__(self, apps: list[dict[str, Any]], stored: list[dict[str, Any]], planned: list[dict[str, Any]],
                 mail: dict[str, Seen], status_actor):
        self.apps = {a["app_code"]: a for a in apps}
        self.stored, self.planned, self.mail, self.status_actor = stored, planned, mail, status_actor
        self.threads: dict[str, set[str]] = {c: set(a.get("gmail_thread_ids") or []) for c, a in self.apps.items()}
        self.linked: dict[str, set[str]] = defaultdict(set)  # message ids a stored row links to the application
        for row in stored:
            if row.get("app_code") in self.apps:
                self.linked[row["app_code"]].add(row["gmail_message_id"])
        self.on_thread: dict[str, list[str]] = defaultdict(list)
        for mid, seen in mail.items():
            self.on_thread[seen.meta.thread_id].append(mid)

    def mails_of(self, code: str) -> list[Seen]:
        ids = {m for t in self.threads[code] for m in self.on_thread.get(t, [])} | self.linked.get(code, set())
        return sorted((self.mail[i] for i in ids if i in self.mail), key=lambda s: s.meta.received_at)

    def trusted(self, seen: Seen, code: str) -> bool:
        return seen.meta.thread_id in self.threads[code] or sender_verified(seen.meta.from_header, seen.meta.auth_results)

    # ---- wrong company or role -------------------------------------------------------------------------------------

    def _tracked_elsewhere(self, company: str | None, role: str | None, not_to: str) -> bool:
        return any(c != not_to and compare_company(company, a.get("company")) == SAME
                   and compare_role(role, a.get("role")) == SAME for c, a in self.apps.items())

    def corrections(self) -> list[tuple[str, str, str, Seen]]:
        """(code, column, stated value, evidence): the confirmation linked to it states something else, and nothing
        linked to it supports what is recorded."""
        out = []
        for code, app in self.apps.items():
            linked = [(s, j) for s in self.mails_of(code) for j in s.jobs if self.trusted(s, code)]
            confirming = [(s, j) for s, j in linked if j.event in CONFIRMING_EVENTS and j.company
                          and confirms(app, platform_of(s.meta.from_header), s.date_of(j))]
            if any(numbers(j) & app_requisitions(app) for _, j in confirming):
                continue  # the number says it is this job: another name for the employer is not a wrong one
            if not any(compare_company(j.company, app.get("company")) != DIFFERENT for _, j in linked):
                same_role = [(s, j) for s, j in confirming if j.role and compare_role(j.role, app.get("role")) == SAME]
                if same_role and len({j.company for _, j in same_role}) == 1 and \
                        not self._tracked_elsewhere(same_role[0][1].company, same_role[0][1].role, code):
                    out.append((code, "company", same_role[0][1].company, same_role[0][0]))
                continue
            ours = [(s, j) for s, j in confirming if compare_company(j.company, app.get("company")) == SAME and j.role]
            if ours and all(compare_role(j.role, app.get("role")) == DIFFERENT for _, j in ours) and \
                    len({j.role for _, j in ours}) == 1 and \
                    not self._tracked_elsewhere(ours[0][1].company, ours[0][1].role, code):
                out.append((code, "role", ours[0][1].role, ours[0][0]))
        return out

    # ---- mail and threads that belong elsewhere --------------------------------------------------------------------

    def _foreign(self, seen: Seen, app: dict[str, Any]) -> bool:
        if seen.reading.bounce or seen.reading.ignore:
            return False  # a delivery failure, a verification code: part of applying, about nobody else
        if seen.reading.complete:
            return not any(about(j, app) for j in seen.jobs)
        return seen.reading.classification.classification == "Irrelevant"

    def _again(self, seen: Seen, app: dict[str, Any]) -> bool:
        """An "applied" e-mail stored on the application that looks like another attempt or another job: too long after
        it, when its own confirmation is there too, or under a title that is not plainly the same."""
        def confirmation(s: Seen, j: JobEvent) -> bool:
            return j.event == "applied" and about(j, app) and confirms(app, platform_of(s.meta.from_header), s.date_of(j))

        applied = [j for j in seen.jobs if j.event == "applied" and about(j, app)]
        if len(applied) != 1 or len(seen.jobs) != 1 or confirmation(seen, applied[0]):
            return False
        own = any(confirmation(s, j) for s in self.mails_of(app["app_code"]) for j in s.jobs)
        return own or compare_role(applied[0].role, app.get("role")) != SAME

    def moves(self, idx: Index) -> list[tuple[str, str, str, Seen]]:
        """(code, "thread" or "e-mail", where it belongs, the mail). A thread is only removed when nothing on it is
        about the application."""
        out = []
        for code, app in self.apps.items():
            whole: set[str] = set()
            for thread in sorted(self.threads[code]):
                here = [self.mail[i] for i in self.on_thread.get(thread, [])]
                yours = any(r.get("direction") == "out" and r["gmail_thread_id"] == thread for r in self.planned)
                if here and not yours and all(self._foreign(s, app) for s in here):
                    whole.add(thread)
                    out.append((code, "thread", self._belongs(here[0], idx, code), here[0]))
            for seen in self.mails_of(code):
                if seen.meta.id not in self.linked.get(code, set()) or seen.meta.thread_id in whole:
                    continue
                if self._foreign(seen, app):
                    out.append((code, "e-mail", self._belongs(seen, idx, code), seen))
                elif self._again(seen, app):
                    job = seen.jobs[0]
                    where = f"a separate application, or a second attempt: {job.company} | {job.role} ({seen.date_of(job)})"
                    out.append((code, "e-mail", where, seen))
        return out

    def _belongs(self, seen: Seen, idx: Index, not_to: str) -> str:
        if not seen.jobs:
            return "no application (not about one)"
        said = []
        for job in seen.jobs:
            m = _matched(idx, seen, job)
            where = m.app_code if m.outcome == "attach" and m.app_code != not_to else \
                "a separate application" if m.outcome == "new" else "for you to decide"
            said.append(f"{where}: {job.company} | {job.role}")
        return "; ".join(said[:3]) + (f" and {len(said) - 3} more" if len(said) > 3 else "")

    # ---- status ----------------------------------------------------------------------------------------------------

    def statuses(self, idx: Index, questions: list[dict[str, Any]]) -> list[tuple[str, str, str, Seen]]:
        """(code, proposed status, note, evidence) from the templates that are about each application: a rejection if
        there is one, else the furthest step. `questions` are the open review items' payloads."""
        drafts = [d for q in questions if (d := q.get("draft"))]
        told: dict[str, list[tuple[Seen, JobEvent]]] = defaultdict(list)
        for seen in self.mail.values():
            for job in seen.jobs:
                if job.event in CONFIRMING_EVENTS or job.event == "viewed":
                    continue
                m = _matched(idx, seen, job)
                on = [c for c in self.apps if seen.meta.thread_id in self.threads[c] and about(job, self.apps[c])]
                code = on[0] if len(on) == 1 else m.app_code if m.outcome == "attach" else None
                held = [c for c in self.apps if numbers(job) & app_requisitions(self.apps[c])]
                if held and code not in held:
                    code = None  # the number is another application's: the replay asks, so nothing is proposed
                if code in self.apps and self.trusted(seen, code) \
                        and not another_attempt(self.apps[code], job.applied_on, questions, job.job_ref) \
                        and not closes_a_later_attempt(job, self.apps[code], [
                        d for d in drafts if compare_company(job.company, d.get("company")) == SAME
                        and compare_role(job.role, d.get("role")) == SAME
                        and not other_posting(job.job_ref, d.get("job_ref"))]) and \
                        local_date(seen.meta.received_at).isoformat() >= str(self.apps[code].get("date_applied") or "")[:10]:
                    told[code].append((seen, job))
        out = []
        for code, events in sorted(told.items()):
            app = self.apps[code]
            events.sort(key=lambda e: e[0].meta.received_at, reverse=True)
            rejected = [e for e in events if e[1].event == "rejected"]
            seen, job = (rejected or events)[0]
            proposed = STATUS_FOR_CLASS[EVENT_CLASS[job.event]]
            d = decide_status(app["status"], proposed, locked=bool(app.get("status_locked")), updated_by=self.status_actor(code))
            if d.action in (APPLY, REVIEW):
                out.append((code, proposed, "" if d.action == APPLY else f"needs your OK: {d.reason}", seen))
        return out

    def undelivered(self, apps: list[dict[str, Any]]) -> list[str]:
        facts = mail_facts(apps, self.planned)
        return sorted(code for code, f in facts.items() if f["undelivered"])


def report(store, stored: list[dict[str, Any]], fetched: dict[str, tuple[MailMeta, MailBody]], out=print) -> None:
    """Print the repair preview for a finished replay. `store` is the dry-run store that holds what would be written; when
    there is something to correct it is filled again, by a second pass over the corrected applications."""
    mail = read_all(fetched)
    plan = Plan(_tracked(store), stored, store.would_email, mail, store.status_actor)
    corrections = plan.corrections()
    before = plan.apps
    if corrections:
        fixes: dict[str, dict] = defaultdict(dict)
        for code, column, value, _ in corrections:
            fixes[code][column] = value
        for warning in store.replay_corrected(fetched, dict(fixes)):
            out(f"WARNING in the second pass: {warning.get('message')}")
        plan = Plan(_tracked(store), stored, store.would_email, mail, store.status_actor)
    final = {a["app_code"]: a for a in store.apps}
    everything = build_index([*plan.apps.values(), *store.would_insert])
    existing = build_index(list(plan.apps.values()))

    out("\n=== REPAIR PREVIEW (nothing is written) ===")
    out(f"\nCOMPANY / ROLE TO CORRECT: {len(corrections)}")
    for code, column, value, seen in corrections:
        out(f"  {named(before[code])}\n      {column} -> {value}   [{evidence(seen)}]")

    closed = {i for i, _ in store.would_close}
    open_items = [i for i in store.planned_items if i["id"] not in closed]
    statuses = plan.statuses(existing, [i["payload"] for i in open_items])
    changes = {code: (new, note, evidence(seen)) for code, new, note, seen in statuses}
    for code, ch, _, _ in store.would_update:  # what the replay would do from mail no template covers
        if "status" in ch and code in plan.apps and code not in changes:
            changes[code] = (ch["status"], "from the replay", "")
    out(f"\nSTATUS CHANGES: {len(changes)}")
    for code, (new, note, seen) in sorted(changes.items()):
        out(f"  {named(plan.apps[code])}\n      {plan.apps[code]['status']} -> {new}  {note}  [{seen}]")

    out(f"\nAPPLICATIONS TO CREATE: {len(store.would_insert)}")
    for a in store.would_insert:
        a = final.get(a["app_code"], a)
        out(f"  {a['app_code']}  {a['company']} | {a['role']}  {a.get('platform')}  applied {a['date_applied']}  {a['status']}")
    listed_twice = twice([final.get(a["app_code"], a) for a in store.would_insert], list(plan.apps.values()))
    out("\nCHECK, nothing to create matches an existing or another new application by company + role or requisition number: "
        + (f"FAILED ({'; '.join(listed_twice)})" if listed_twice else "OK"))

    moves = plan.moves(everything)
    out(f"\nLINKS TO MOVE OR REMOVE: {len(moves)}")
    for code, what, where, seen in moves:
        out(f"  {named(plan.apps[code])}\n      {what} [{evidence(seen)}] -> {where}")

    lost = plan.undelivered(store.apps)
    out(f"\nNOT DELIVERED: {len(lost)}")
    for code in lost:
        out(f"  {named(final[code])}")

    out(f"\nFOR YOU TO DECIDE: {len(open_items)} (of {len(store.would_review)} asked)")
    for i in open_items:
        p = i["payload"]
        draft = p.get("draft") or p
        app = final.get(i["app_code"] or p.get("suggested_app_code") or p.get("similar_app_code") or "")
        more = f"  (+{len(p['related'])} more e-mails)" if p.get("related") else ""
        out(f"  [{p.get('group')}] {i['type']}  {draft.get('company')} | {draft.get('role')}"
            f"{'  (' + named(app) + ')' if app else ''}\n      {str(p.get('received_at'))[:10]} \"{str(p.get('subject'))[:70]}\""
            f"{more}")
