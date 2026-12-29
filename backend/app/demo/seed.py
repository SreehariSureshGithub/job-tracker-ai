"""The demo's seed: an invented seven-week AI-engineer job search in the UAE.

Every name, company, address and number here is made up. Domains are all `.example` (reserved, RFC 2606), phone
numbers come from a `+971 50 000 0xxx` block, and nothing is copied or adapted from a real tracker. Dates are relative
to the day the seed is built, so the demo always has "this week", follow-ups due and an upcoming interview.

`build(today, now)` is deterministic for a given day: the same visitors see the same data.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .store import DemoDB

TZ = ZoneInfo("Asia/Dubai")
SEED = 20261126

DEMO_USER = {"email": "alex.morgan@mail.example", "name": "Alex Morgan"}
DEMO_TOKEN = {"demo": True}  # stands for the Gmail token, so that gmail_link works the same on a visitor's copy
GHOSTED_AFTER_DAYS = 21

# (display name, domain stem). The last three are recruitment agencies that place candidates with clients.
COMPANIES = [
    ("Sandline AI", "sandline"), ("Marina Datalabs", "marinadatalabs"), ("Qasr Robotics", "qasrrobotics"),
    ("Falaj Analytics", "falaj"), ("Dhow Systems", "dhowsystems"), ("Corniche Health AI", "cornichehealth"),
    ("Saffron Pay", "saffronpay"), ("Mirage Logistics", "miragelogistics"), ("Noor Vision Labs", "noorvision"),
    ("Wadi Energy Digital", "wadienergy"), ("Lumen Gulf Consulting", "lumengulf"), ("Atlas Retail Tech", "atlasretail"),
    ("Hessa Street Studios", "hessastudios"), ("Palmline Proptech", "palmline"), ("Gazelle Bank Digital", "gazellebank"),
    ("Tamarind Mobility", "tamarind"), ("Sabkha Semiconductors", "sabkha"), ("Bluewave Maritime AI", "bluewave"),
    ("Zafran Insurance Tech", "zafran"), ("Khor Cloud", "khorcloud"), ("Arabesque Media AI", "arabesque"),
    ("Sidra Learning", "sidralearning"), ("Majlis Commerce", "majlis"), ("Desert Rose Biotech", "desertrose"),
    ("Ghaf Climate Labs", "ghaf"), ("Souk Signals", "souksignals"), ("Kestrel Ridge Capital", "kestrelridge"),
    ("Helix Dunes Genomics", "helixdunes"), ("Meridian Ports Digital", "meridianports"), ("Al Waha Hospitals Group", "alwaha"),
    ("Tarteeb Automation", "tarteeb"), ("Qamar Fintech", "qamar"), ("Seraj Smart Cities", "seraj"),
    ("Mosaic Grid Analytics", "mosaicgrid"), ("Rimal Games", "rimalgames"), ("Lagoon Air Mobility", "lagoonair"),
    ("Cobalt Shield Security", "cobaltshield"), ("Pearl Diver Labs", "pearldiver"), ("Sahra Agritech", "sahra"),
    ("Northstar Telecom AI", "northstartel"), ("Vantage Dune Insurance", "vantagedune"), ("Kinetic Souq", "kineticsouq"),
    ("Orbitale Space Systems", "orbitale"), ("Fennec Legal AI", "fennec"), ("Cardamom Commerce", "cardamom"),
    ("Haven Health Analytics", "havenhealth"), ("Tidewater Logistics", "tidewater"), ("Mangrove Data Co", "mangrove"),
    ("Quartz Line Robotics", "quartzline"), ("Emberline Energy AI", "emberline"), ("Silverdune Ventures", "silverdune"),
    ("Sundial Govtech", "sundial"),
    ("Aurum Talent Partners", "aurumtalent"), ("Crescent Search Group", "crescentsearch"), ("Brightpath Recruitment", "brightpath"),
]
AGENCIES = {"Aurum Talent Partners", "Crescent Search Group", "Brightpath Recruitment"}
AGENCY_CLIENTS = [
    "client: fintech in DIFC", "client: logistics group, Jebel Ali", "client: hospital network, Abu Dhabi",
    "client: retail group, Dubai", "client: government AI programme", "client: energy major, Abu Dhabi",
    "client: insurance start-up", "client: real-estate platform", "client: telecom operator",
    "client: e-commerce scale-up", "client: airline group", "client: sovereign fund tech team",
]
# Invented recruiters: (first, last, company). Phones: +971 50 000 0101..0118.
RECRUITERS = [
    ("Layla", "Haddad", "Sandline AI"), ("Arjun", "Menon", "Marina Datalabs"), ("Fatima", "Al Suwaidi", "Corniche Health AI"),
    ("Karim", "Nassar", "Qasr Robotics"), ("Hana", "Yousef", "Saffron Pay"), ("Sara", "Lindqvist", "Lumen Gulf Consulting"),
    ("Yousef", "Darwish", "Gazelle Bank Digital"), ("Aisha", "Rahimi", "Al Waha Hospitals Group"),
    ("Tomas", "Ferreira", "Kestrel Ridge Capital"), ("Noura", "Al Ketbi", "Seraj Smart Cities"),
    ("Vikram", "Pillai", "Mosaic Grid Analytics"), ("Grace", "Mwangi", "Helix Dunes Genomics"),
    ("Basel", "Haddadin", "Tarteeb Automation"), ("Leena", "Joshi", "Sidra Learning"), ("Marco", "Bianchi", "Pearl Diver Labs"),
    ("Meghna", "Iyer", "Aurum Talent Partners"), ("Daniel", "Okafor", "Crescent Search Group"),
    ("Rohan", "Kapoor", "Brightpath Recruitment"),
]
ROLES = [
    "AI Engineer", "Machine Learning Engineer", "LLM Engineer", "Senior AI Engineer", "Data Scientist",
    "Computer Vision Engineer", "MLOps Engineer", "Applied Scientist, NLP", "AI Solutions Architect", "GenAI Engineer",
    "Junior ML Engineer", "AI Platform Engineer",
]
LOCATIONS = ["Dubai", "Dubai", "Dubai", "Abu Dhabi", "Abu Dhabi", "Sharjah", "Dubai (hybrid)", "Remote (UAE)"]
WEEKLY = [6, 7, 8, 9, 10, 11, 13]  # applications per week, oldest first: 64 over seven weeks

PLATFORM_SENDERS = {
    "LinkedIn": ("LinkedIn", "jobs-noreply@linkedin.example", "Your application was sent to {company}"),
    "Indeed": ("Indeed Apply", "indeedapply@indeed.example", "Indeed Application: {role}"),
    "Bayt": ("Bayt", "notify@bayt.example", "Application received: {role} at {company}"),
    "Naukrigulf": ("Naukrigulf", "alerts@naukrigulf.example", "You applied to {role} at {company}"),
}
REJECTIONS = [
    "Thanks for applying; the team has decided to move forward with candidates whose experience more closely matches the role.",
    "The position has been filled internally. They will keep the CV on file for future AI roles.",
    "After review, the hiring manager is prioritising candidates with more production MLOps experience.",
    "The role is on hold for this quarter, so they are not progressing applications right now.",
    "Not shortlisted this time; they encourage applying again for the next GenAI opening.",
]
ASKS = [
    ("Quick question about your application", "The recruiter asks for your notice period and earliest start date before sharing the CV with the hiring manager."),
    ("Salary expectations for the AI Engineer role", "The recruiter asks for your expected monthly package in AED and whether you hold a UAE driving licence."),
    ("Availability for a short call", "The recruiter would like a 20-minute call this week and asks for two time slots that suit you."),
]
SAMPLE_LINKS = {
    "https://careers.sandline.example/jobs/llm-engineer-4821": {
        "company": "Sandline AI", "role": "LLM Engineer", "location": "Dubai", "platform": "Company Website"},
    "https://www.linkedin.example/jobs/view/4100200300": {
        "company": "Noor Vision Labs", "role": "Computer Vision Engineer", "location": "Abu Dhabi", "platform": "LinkedIn"},
    "https://ae.indeed.example/viewjob?jk=7c1d2e3f4a5b": {
        "company": "Haven Health Analytics", "role": "Machine Learning Engineer", "location": "Dubai (hybrid)", "platform": "Indeed"},
    "https://www.bayt.example/en/uae/jobs/mlops-engineer-5512": {
        "company": "Khor Cloud", "role": "MLOps Engineer", "location": "Sharjah", "platform": "Bayt"},
}


def workday_after(day: date, n: int) -> date:
    """The n-th Monday-to-Friday day after `day` (the UAE weekend is Saturday and Sunday)."""
    while n > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            n -= 1
    return day


def phone(i: int) -> str:
    return f"+971 50 000 {101 + i:04d}"


def _at(day: date, hh: int, mm: int) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=TZ).astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


class _Builder:
    def __init__(self, today: date, now: datetime):
        self.today, self.now = today, now
        self.rng = random.Random(SEED)
        self.apps: list[dict[str, Any]] = []
        self.emails: list[dict[str, Any]] = []
        self.log: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.usage: list[dict[str, Any]] = []
        self.recruiter = {c: (f, l, i) for i, (f, l, c) in enumerate(RECRUITERS)}
        self.slug = dict(COMPANIES)

    # -- small helpers ---------------------------------------------------------------------------------------------
    def day(self, ago: int) -> date:
        return self.today - timedelta(days=ago)

    def when(self, ago: int, earliest: int = 8, latest: int = 19) -> datetime:
        t = _at(self.day(ago), self.rng.randint(earliest, latest), self.rng.choice([2, 9, 17, 24, 31, 38, 46, 53]))
        return min(t, self.now - timedelta(minutes=self.rng.randint(20, 90)))

    def person(self, company: str) -> tuple[str, str] | None:
        base = company.split(" (")[0]
        if base not in self.recruiter:
            return None
        f, l, _ = self.recruiter[base]
        return f"{f} {l}", f"{f.lower()}.{l.lower().replace(' ', '')}@{self.slug[base]}.example"

    def team(self, company: str) -> tuple[str, str]:
        base = company.split(" (")[0]
        return f"{base} Talent Team", f"no-reply@careers.{self.slug[base]}.example"

    def mail(self, app: dict | None, n: int, at: datetime, frm: str | None, subject: str, cls: str | None,
             summary: str | None, *, out: bool = False, source: str = "rules", thread: str | None = None,
             needs_review: bool = False, code: str | None = None) -> dict:
        mid = f"demo{(app or {}).get('app_code', code or 'x').replace('-', '').lower()}m{n}"
        row = {
            "gmail_message_id": mid, "gmail_thread_id": thread or f"demot{(app or {}).get('app_code', mid).replace('-', '').lower()}",
            "app_code": app["app_code"] if app else None, "from_address": frm, "subject": subject, "received_at": _iso(at),
            "classification": cls, "confidence": None if out else 0.9, "summary": summary,
            "summary_source": "rules" if out else source, "needs_review": needs_review,
            "processed_at": _iso(min(at + timedelta(minutes=self.rng.randint(5, 40)), self.now)),
            "direction": "out" if out else "in",
        }
        self.emails.append(row)
        if app is not None and row["gmail_thread_id"] not in app["gmail_thread_ids"]:
            app["gmail_thread_ids"].append(row["gmail_thread_id"])
        return row

    def event(self, app: dict, at: datetime, actor: str, changes: dict, action: str = "updated") -> None:
        self.log.append({"app_code": app["app_code"], "actor": actor, "action": action, "changes": changes, "at": at})

    # -- the plan --------------------------------------------------------------------------------------------------
    def slots(self) -> list[dict[str, Any]]:
        """64 slots, oldest first, each with an age in days, a status and (for some) a platform."""
        ages: list[int] = []
        for w, n in enumerate(WEEKLY):
            hi, lo = 48 - 7 * w, 42 - 7 * w
            ages += [self.rng.randint(lo, hi) for _ in range(n)]
        ages.sort(reverse=True)
        slots = [{"age": a, "status": None, "platform": None, "plan": None} for a in ages]
        older, newer = slots[:30], slots[30:]  # older: all applied at least 21 days ago

        # older 30: Ghosted 6, Rejected 10, Under Review 2, Next Stage 2, Interview 2, Offer 1, Withdrawn 2, Waiting 5
        o_status = (["Ghosted"] * 6 + ["Rejected"] * 10 + ["Under Review"] * 2 + ["Moved to Next Stage"] * 2
                    + ["Interview Scheduled"] * 2 + ["Offer"] + ["Withdrawn"] * 2 + ["Waiting"] * 5)
        self.rng.shuffle(o_status)
        for s, st in zip(older, o_status):
            s["status"] = st

        def first(pool, status, n=1):
            got = [s for s in pool if s["status"] == status and s["platform"] is None][:n]
            for s in got:
                s["platform"] = "Direct Email"
            return got

        g = first(older, "Ghosted")[0]
        g["plan"] = {"followups": [g["age"] - 2]}  # followed up right away, silent since: Ghosted counts from there
        w1, w2 = first(older, "Waiting", 2)
        w1["plan"] = {"followups": [9], "touched": 12}
        w2["plan"] = {"followups": [3], "touched": 6}
        first(older, "Rejected", 2)
        first(older, "Interview Scheduled")[0]["plan"] = {"timed": 2}
        first(older, "Offer")
        for s in older:  # the other interview has no time yet; older non-direct waiting rows were touched by a call
            if s["status"] == "Interview Scheduled" and not s["plan"]:
                s["plan"] = {"timed": None}
            if s["status"] == "Waiting" and not s["plan"]:
                s["plan"] = {"touched": self.rng.randint(8, 18)}

        # newer 34: Direct Email waiting at ~20/16/12/8/4/2 days, then Rejected 3, Under Review 4, Next Stage 1,
        # Interview 1 among the oldest of the rest; everything else is waiting.
        # The recent ones were followed up on time (actions.follow_ups_due), so only a believable few are due.
        followup_plan = {20: [10], 16: [], 12: [4], 8: [], 4: [1], 2: [1]}
        for target, fus in followup_plan.items():
            free = [s for s in newer if s["status"] is None and (s["age"] >= 7 if target == 8 else True)]
            s = min(free, key=lambda x: (abs(x["age"] - target), x["age"]))
            s.update(status="Waiting", platform="Direct Email", plan={"followups": [f for f in fus if f < s["age"]]})
            if target == 16:
                s["plan"]["bounced"] = True  # the address was wrong: shown as "Not delivered"
        rest = sorted([s for s in newer if s["status"] is None and s["age"] >= 6], key=lambda x: -x["age"])
        specials = ["Rejected"] * 3 + ["Under Review"] * 4 + ["Moved to Next Stage", "Interview Scheduled"]
        self.rng.shuffle(specials)
        for s, st in zip(rest, specials):
            s["status"] = st
        ur_direct = next(s for s in newer if s["status"] == "Under Review")
        ur_direct["platform"] = "Direct Email"
        nxt = next(s for s in newer if s["status"] == "Interview Scheduled")
        nxt["plan"] = {"timed": 5}
        for s in newer:
            s["status"] = s["status"] or "Waiting"

        others = ["LinkedIn"] * 24 + ["Indeed"] * 10 + ["Company Website"] * 8 + ["Bayt"] * 5 + ["Naukrigulf"] * 3
        self.rng.shuffle(others)
        for s in slots:
            if s["platform"] is None:
                s["platform"] = others.pop()
        return slots

    def companies(self, slots: list[dict]) -> None:
        """Give each slot a company; slots that will hear from a person get one with an invented recruiter."""
        with_person = [c for c, _ in COMPANIES if c in self.recruiter and c not in AGENCIES]
        plain = [c for c, _ in COMPANIES if c not in self.recruiter]
        agency = [a for a in AGENCIES for _ in range(4)]
        clients = list(AGENCY_CLIENTS)
        self.rng.shuffle(with_person), self.rng.shuffle(plain), self.rng.shuffle(agency), self.rng.shuffle(clients)
        personal = with_person + agency
        needs = [s for s in slots if s["platform"] == "Direct Email"
                 or s["status"] in ("Interview Scheduled", "Offer", "Moved to Next Stage", "Under Review")]
        rest_slots = [s for s in slots if s not in needs]
        pool = personal[: len(needs)]
        leftover = personal[len(needs):] + plain
        self.rng.shuffle(leftover)
        for s, c in zip(needs, pool):
            s["company"] = c
        for s, c in zip(rest_slots, leftover):
            s["company"] = c
        for s in slots:
            if s["company"] in AGENCIES:
                s["company"] = f"{s['company']} ({clients.pop()})"

    # -- rows ------------------------------------------------------------------------------------------------------
    def build_apps(self) -> None:
        slots = self.slots()
        self.companies(slots)
        import_day = 38  # the tracker sheet was imported into the app (by Claude) 38 days ago
        for i, s in enumerate(slots, start=1):
            company, base = s["company"], s["company"].split(" (")[0]
            applied_at = self.when(s["age"], 9, 21)
            plat = s["platform"]
            slug = self.slug[base]
            job_ref = {
                "LinkedIn": f"https://www.linkedin.example/jobs/view/41{self.rng.randint(10000000, 99999999)}",
                "Indeed": f"https://ae.indeed.example/viewjob?jk={self.rng.getrandbits(48):012x}",
                "Bayt": f"https://www.bayt.example/en/uae/jobs/{slug}-{self.rng.randint(1000, 9999)}",
                "Naukrigulf": f"https://www.naukrigulf.example/job-listings-{slug}-{self.rng.randint(100000, 999999)}",
                "Company Website": f"https://careers.{slug}.example/jobs/{self.rng.randint(1000, 9999)}",
            }.get(plat)
            who = self.person(company)
            contact = f"{who[0]}, {who[1]}" if who and (plat == "Direct Email" or s["status"] != "Waiting") else None
            app = {
                "app_code": f"APP-{i:03d}", "date_applied": self.day(s["age"]).isoformat(), "company": company,
                "role": self.rng.choice(ROLES), "location": self.rng.choice(LOCATIONS), "platform": plat,
                "job_ref": job_ref, "contact": contact, "status": "Waiting for Reply",
                "last_update_date": self.day(s["age"]).isoformat(), "latest_reply_summary": None, "notes": None,
                "gmail_thread_ids": [], "follow_up_count": 0, "last_follow_up_date": None, "status_locked": False,
                "updated_by": "user", "interview_at": None,
                "_slot": s, "_applied_at": applied_at,
            }
            imported = s["age"] > import_day
            created_at = _at(self.day(import_day), 10, 27) if imported else applied_at + timedelta(minutes=self.rng.randint(3, 50))
            app["created_at"] = _iso(created_at)
            app["_created_by"] = "claude" if imported else "user"
            self.apps.append(app)
            self.event(app, created_at, app["_created_by"], {}, action="created")
            self.application_story(app, s)

    def application_story(self, app: dict, s: dict) -> None:
        """Mail and history for one application, ending in its final status."""
        rng, company, role, age = self.rng, app["company"], app["role"], s["age"]
        n = 0

        def nextn() -> int:
            nonlocal n
            n += 1
            return n

        applied_at = app["_applied_at"]
        who = self.person(company)
        if app["platform"] == "Direct Email" and who:
            self.mail(app, nextn(), applied_at, f"{DEMO_USER['name']} <{DEMO_USER['email']}>",
                      f"Application: {role} - {DEMO_USER['name']}", None, None, out=True)
            if (s.get("plan") or {}).get("bounced"):
                self.mail(app, nextn(), applied_at + timedelta(minutes=1), "Mail Delivery Subsystem <mailer-daemon@mail.example>",
                          "Delivery Status Notification (Failure)", "Irrelevant",
                          f"Address not found. Your message wasn't delivered to {who[1]}.")
        elif app["platform"] in PLATFORM_SENDERS:
            name, addr, subj = PLATFORM_SENDERS[app["platform"]]
            self.mail(app, nextn(), applied_at + timedelta(minutes=2), f"{name} <{addr}>", subj.format(company=company, role=role),
                      "Application Confirmation", f"Confirms the application for {role} at {company.split(' (')[0]}.")
        else:  # company careers site
            name, addr = self.team(company)
            self.mail(app, nextn(), applied_at + timedelta(minutes=4), f"{name} <{addr}>", f"Thank you for applying to {company}",
                      "Auto-ack", "Automatic receipt: the team will be in touch if the profile matches.")

        if app["platform"] == "LinkedIn" and age >= 3 and rng.random() < 0.7:
            v_ago = max(0, age - rng.randint(1, 3))
            self.mail(app, nextn(), self.when(v_ago, 8, 20), "LinkedIn <jobs-noreply@linkedin.example>",
                      f"Your application was viewed by {company.split(' (')[0]}", "Auto-ack",
                      "The employer viewed the application on LinkedIn.")
        plan = s.get("plan") or {}
        if s["status"] in ("Waiting", "Ghosted") and not plan.get("touched") and rng.random() < 0.45:
            n_at = self.when(max(0, age - rng.randint(0, 2)), 20, 22)
            note = rng.choice(["Tailored the CV towards computer vision projects.", "Referred by a former colleague on the data team.",
                               "Role mentions Arabic NLP: highlighted the dialect classifier project.",
                               "Salary band on the posting: AED 25-32k.", "Hybrid, 3 days in the office.",
                               "Cover letter focused on RAG evaluation work."])
            self.event(app, n_at, "user", {"notes": {"from": None, "to": note}})
            app["notes"] = note
        for k, fu_ago in enumerate(plan.get("followups", []), start=1):
            fu_at = self.when(fu_ago, 9, 12)
            self.mail(app, nextn(), fu_at, f"{DEMO_USER['name']} <{DEMO_USER['email']}>", f"Re: Application: {role} - {DEMO_USER['name']}",
                      None, None, out=True)
            self.event(app, fu_at + timedelta(minutes=12), "app", {
                "follow_up_count": {"from": k - 1, "to": k},
                "last_follow_up_date": {"from": app["last_follow_up_date"], "to": fu_at.astimezone(TZ).date().isoformat()}})
            app["follow_up_count"], app["last_follow_up_date"] = k, fu_at.astimezone(TZ).date().isoformat()

        status = s["status"]
        if status == "Waiting":
            if plan.get("touched"):
                t_at = self.when(plan["touched"], 10, 17)
                note = rng.choice(["Recruiter called; CV forwarded to the hiring manager.",
                                   "Spoke to the team lead at a meetup; they will review applications next week.",
                                   "HR confirmed by phone that shortlisting is still in progress."])
                self.event(app, t_at, "user", {"notes": {"from": None, "to": note},
                                               "last_update_date": {"from": app["last_update_date"], "to": t_at.astimezone(TZ).date().isoformat()}})
                app["notes"], app["last_update_date"] = note, t_at.astimezone(TZ).date().isoformat()
            return
        if status == "Ghosted":  # stored Waiting for Reply; shown as Ghosted after 21 silent days
            return
        if status == "Withdrawn":
            w_at = self.when(max(1, age - rng.randint(6, 14)), 9, 18)
            if who:
                self.mail(app, nextn(), w_at, f"{DEMO_USER['name']} <{DEMO_USER['email']}>", f"Withdrawing my application - {role}",
                          None, None, out=True)
            note = rng.choice(["Withdrew: the role turned out to be fully on-site in another emirate.",
                               "Withdrew: accepted interviews for two closer matches."])
            self.set_status(app, w_at, "user", "Withdrawn", None, extra={"notes": note})
            return

        reply_ago = max(0, age - rng.randint(3, 12)) if age > 3 else 0
        if status == "Rejected":
            r_at = self.when(reply_ago, 8, 18)
            summary = rng.choice(REJECTIONS)
            frm = f"{who[0]} <{who[1]}>" if who and app["platform"] == "Direct Email" else "{} <{}>".format(*self.team(company))
            subject = f"Your application for {role}"
            if not getattr(self, "_padded", False):  # one stored summary carries mailer padding: shows the display cleanup
                self._padded = True
                summary = "͏ ‌ ͏ ‌ ---------------------- " + summary + " ­"
            self.mail(app, nextn(), r_at, frm, subject, "Rejection", summary, source=rng.choice(["ai", "rules"]))
            self.set_status(app, r_at + timedelta(minutes=18), "app", "Rejected", summary)
            return

        # Under Review / Next Stage / Interview / Offer: a person writes back
        r_at = self.when(reply_ago, 9, 18)
        if status == "Under Review":
            asks_left = getattr(self, "_asks", list(ASKS))
            if who and asks_left and age <= 20:
                subj, summary = asks_left.pop(0)
                self._asks = asks_left
                self.mail(app, nextn(), r_at, f"{who[0]} <{who[1]}>", subj, "Recruiter Reply", summary, source="ai")
            else:
                summary = "The application status changed to In review on the company's hiring portal."
                self.mail(app, nextn(), r_at, "{} <{}>".format(*self.team(company)), f"Update on your application: {role}",
                          "Recruiter Reply", summary, source="rules")
            self.set_status(app, r_at + timedelta(minutes=22), "app", "Under Review", summary)
            return
        if status == "Moved to Next Stage":
            # the company's hiring portal moves it on; only a recent one still has an assessment waiting
            s_at = self.when(reply_ago, 9, 18)
            if age <= 20:
                summary = "Shortlisted: a 60-minute take-home on retrieval-augmented generation is due within five days."
                self.mail(app, nextn(), s_at, "{} <{}>".format(*self.team(company)), f"Next steps for {role}", "Recruiter Reply",
                          "Shortlisted for the next round; an online assessment link follows.", source="rules")
                s_at = s_at + timedelta(hours=2)
                self.mail(app, nextn(), s_at, "CodeCheck Assessments <assessments@codecheck.example>",
                          f"{company.split(' (')[0]}: your technical assessment", "Assessment", summary, source="rules")
            else:
                summary = "Through to the panel round after the technical assessment; the portal will share interview slots."
                self.mail(app, nextn(), s_at, "{} <{}>".format(*self.team(company)), f"Your application for {role}: next stage",
                          "Recruiter Reply", summary, source="ai")
            self.set_status(app, s_at + timedelta(minutes=15), "app", "Moved to Next Stage", summary)
            return
        if status == "Interview Scheduled":
            i_at = self.when(min(reply_ago, rng.randint(3, 9)), 9, 17)
            hr = who or self.team(company)
            when_ahead = plan.get("timed")
            if when_ahead:
                slot = _at(workday_after(self.today, when_ahead), 11 if when_ahead == 2 else 14, 0 if when_ahead == 2 else 30)
                summary = (f"Interview invitation: technical interview with the AI team on "
                           f"{slot.astimezone(TZ).strftime('%A %d %B at %H:%M')} (Dubai time), video call.")
            else:
                slot = None
                summary = "Interview invitation: asks you to pick a slot next week for a first interview with the hiring manager."
            self.mail(app, nextn(), i_at, f"{hr[0]} <{hr[1]}>", f"Interview invitation - {role}", "Interview", summary, source="ai")
            self.set_status(app, i_at + timedelta(minutes=10), "app", "Interview Scheduled", summary)
            if slot:
                set_at = i_at + timedelta(hours=1, minutes=rng.randint(5, 50))
                self.event(app, set_at, "user", {"interview_at": {"from": None, "to": _iso(slot)}})
                app["interview_at"] = _iso(slot)
            return
        if status == "Offer":
            o_at = self.when(3, 10, 16)
            summary = "Offer: AED package and start date in the attached letter; asks for a reply within a week."
            hr = who or self.team(company)
            if age >= 34:  # the final interview happened over a month ago
                self.mail(app, nextn(), self.when(min(age - 2, 33), 10, 16), f"{hr[0]} <{hr[1]}>", f"Interview invitation - {role}",
                          "Interview", "Final interview with the CTO, on site in Dubai.", source="ai")
            self.mail(app, nextn(), o_at, f"{hr[0]} <{hr[1]}>", f"Offer of employment - {role}", "Recruiter Reply", summary, source="ai")
            self.set_status(app, o_at + timedelta(minutes=30), "user", "Offer", summary)

    def set_status(self, app: dict, at: datetime, actor: str, status: str, summary: str | None, extra: dict | None = None) -> None:
        d = at.astimezone(TZ).date().isoformat()
        changes = {"status": {"from": app["status"], "to": status}, "last_update_date": {"from": app["last_update_date"], "to": d}}
        if summary:
            changes["latest_reply_summary"] = {"from": app["latest_reply_summary"], "to": summary}
            app["latest_reply_summary"] = summary
        for k, v in (extra or {}).items():
            changes[k] = {"from": app.get(k), "to": v}
            app[k] = v
        self.event(app, at, actor, changes)
        app["status"], app["last_update_date"] = status, d

    # -- coexistence, review items, Claude's corrections -----------------------------------------------------------
    def extras(self) -> None:
        rng = self.rng
        by_status = lambda st: [a for a in self.apps if a["status"] == st]  # noqa: E731
        # two locked rows: the owner fixed these statuses by hand
        locked_ur = by_status("Under Review")[0]
        locked_iv = by_status("Interview Scheduled")[0]
        lock_at = {}
        for a in (locked_ur, locked_iv):
            last = max(e["at"] for e in self.log if e["app_code"] == a["app_code"])
            at = min(last + timedelta(hours=rng.randint(2, 30)), self.now - timedelta(hours=3))
            self.event(a, at, "user", {"status_locked": {"from": False, "to": True}})
            a["status_locked"] = True
            lock_at[a["app_code"]] = at

        # Claude tidied the sheet a few days after the import: contacts and two follow-up counts
        fix_day = 36
        direct = [a for a in self.apps if a["platform"] == "Direct Email" and a["_slot"]["age"] > fix_day]
        for k, a in enumerate(direct[:3]):
            at = _at(self.day(fix_day), 11, 5 + k)
            if a["contact"]:
                self.event(a, at, "claude", {"contact": {"from": a["contact"].split(", ")[1], "to": a["contact"]}})
        for k, a in enumerate([a for a in self.apps if a["_slot"]["age"] > fix_day and a["platform"] != "Direct Email"][:4]):
            self.event(a, _at(self.day(fix_day), 11, 20 + k), "claude", {"follow_up_count": {"from": 1, "to": 0}})

        # open review items
        blocked_at = lock_at[locked_ur["app_code"]] + (self.now - lock_at[locked_ur["app_code"]]) / 2
        locked_mail = self.mail(locked_ur, 9, blocked_at, "{} <{}>".format(*self.team(locked_ur["company"])),
                                f"Your application for {locked_ur['role']}", "Rejection",
                                "Automated notice that the position was closed on the hiring portal.", source="rules", needs_review=True)
        self.reviews.append(self.review("blocked_status_change", locked_ur["app_code"], locked_mail, 0, {
            "current_status": locked_ur["status"], "suggested_status": "Rejected"},
            "The status is locked, so the sync did not change it."))
        new_conf = self.mail(None, 1, self.when(0, 9, 11), "Indeed Apply <indeedapply@indeed.example>",
                             "Indeed Application: Generative AI Engineer", "Application Confirmation",
                             "Confirms an application for Generative AI Engineer at Juniper Arc Analytics.", code="NEW-1",
                             needs_review=True, thread="demotnew1")
        self.reviews.append(self.review("new_application", None, new_conf, 0, {
            "draft": {"company": "Juniper Arc Analytics", "role": "Generative AI Engineer", "platform": "Indeed",
                      "date_applied": self.today.isoformat(), "contact": None, "job_ref": None}},
            "Application confirmation with no matching application."))
        agency = [a for a in self.apps if a["company"].startswith("Crescent Search Group")
                  and a["status"] not in ("Rejected", "Withdrawn")]
        who = self.person("Crescent Search Group")
        amb = self.mail(None, 1, self.when(1, 15, 18), f"{who[0]} <{who[1]}>", "Your profile for the AI roles",
                        "Recruiter Reply", "The agency recruiter asks which of the two client roles you would prefer to be put forward for.",
                        source="ai", code="AMB-1", needs_review=True, thread="demotamb1")
        self.reviews.append(self.review("unmatched_email", None, amb, 1, {
            "candidates": [a["app_code"] for a in agency[:2]]}, "Matches more than one application at the same agency."))

        # resolved review history
        for k, (typ, status, subject) in enumerate([
            ("unmatched_email", "dismissed", "Top AI jobs in Dubai this week"),
            ("unmatched_email", "dismissed", "New jobs similar to Machine Learning Engineer"),
            ("new_application", "approved", "Your application was sent to Rimal Games"),
            ("unmatched_email", "reassigned", "Re: Your profile"),
            ("new_application", "dismissed", "Thank you for registering on our careers portal"),
            ("new_application", "approved", "Indeed Application: Data Scientist"),
        ]):
            ago = [33, 29, 22, 15, 9, 5][k]
            created = self.when(ago, 8, 10)
            self.reviews.append({"type": typ, "app_code": None, "gmail_message_id": None, "payload": {"subject": subject},
                                 "reason": "Resolved", "status": status, "created_at": _iso(created),
                                 "resolved_at": _iso(created + timedelta(hours=rng.randint(1, 20)))})

        # job alerts the sync stored but ignored
        for k in range(6):
            self.mail(None, k, self.when(rng.randint(0, 40), 6, 8), "LinkedIn Job Alerts <jobalerts-noreply@linkedin.example>",
                      rng.choice(["New jobs similar to AI Engineer", "15 new LLM Engineer jobs in Dubai", "Companies are hiring for MLOps"]),
                      "Irrelevant", None, code=f"ALERT-{k}", thread=f"demotalert{k}")
        self.waiting_in_review()

    def waiting_in_review(self) -> None:
        """One item for each group the page shows that the three above leave empty."""
        open_apps = [a for a in self.apps if not a["status_locked"]]

        # an answer is wanted, by a day: a person asks on an application that is under review
        under = [a for a in open_apps if a["status"] == "Under Review"]
        app = max([a for a in under if self.person(a["company"])] or under, key=lambda a: a["date_applied"])
        who = self.person(app["company"]) or self.team(app["company"])
        due = self.today + timedelta(days=2)
        ask = f"Asks for two time slots for a short call and an up-to-date CV by {due.strftime('%A %d %B')}."
        at = self.when(0, 9, 11)
        mail = self.mail(app, 8, at, f"{who[0]} <{who[1]}>", f"Re: {app['role']} - a few details needed", "Recruiter Reply",
                         ask, source="ai", needs_review=True)
        changes = {"latest_reply_summary": {"from": app["latest_reply_summary"], "to": ask},
                   "last_update_date": {"from": app["last_update_date"], "to": self.today.isoformat()}}
        self.event(app, at + timedelta(minutes=8), "app", changes)
        app["latest_reply_summary"], app["last_update_date"] = ask, self.today.isoformat()
        self.reviews.append(self.review("unmatched_email", app["app_code"], mail, 0, {
            "group": "answer", "event": "message", "deadline": due.isoformat(),
            "action_needed": "Send two time slots and your CV."}, "Waits for your answer."))

        # perhaps a second application for a job already on the list
        first = next(a for a in open_apps if a["platform"] == "Indeed" and a["status"] == "Waiting for Reply"
                     and a["_slot"]["age"] > 10)
        company = first["company"].split(" (")[0]
        again = self.mail(None, 1, self.when(1, 10, 13), "Indeed Apply <indeedapply@indeed.example>",
                          f"Indeed Application: {first['role']}", "Application Confirmation",
                          f"Confirms an application for {first['role']} at {company}.", code="DUP-1", needs_review=True,
                          thread="demotdup1")
        self.reviews.append(self.review("new_application", None, again, 1, {
            "group": "duplicate", "event": "applied", "similar_app_code": first["app_code"],
            "draft": {"company": first["company"], "role": first["role"], "location": first["location"], "platform": "Indeed",
                      "date_applied": self.day(1).isoformat(), "contact": None, "job_ref": None}},
            f"You may have applied to this again: it looks like {first['app_code']}."))

        # a receipt whose sender could not be verified, and which names no role
        unsure = self.mail(None, 1, self.when(2, 11, 16), "Barjeel Quant Labs <careers@barjeelquant.example>",
                           "Thank you for applying to Barjeel Quant Labs", "Auto-ack",
                           "Automatic receipt from Barjeel Quant Labs. It does not name the role.", code="UNC-1",
                           needs_review=True, thread="demotunc1")
        self.reviews.append(self.review("new_application", None, unsure, 2, {
            "group": "unconfirmed", "event": "acknowledged",
            "draft": {"company": "Barjeel Quant Labs", "role": None, "platform": "Company Website",
                      "date_applied": self.day(2).isoformat(), "contact": None, "job_ref": None}},
            "The sender could not be verified, so nothing was added. The e-mail names no role."))

        # the question above was not the first mail about it: the earlier ones share its item (payload.related)
        earlier = [self.mail(app, n, at - timedelta(days=ago), f"{who[0]} <{who[1]}>", subject, "Recruiter Reply", summary,
                             source="ai", needs_review=True)
                   for n, ago, subject, summary in [
                       (83, 1, "Reminder: a few details needed", "A reminder to send time slots and a CV."),
                       (82, 2, "Time slots for a short call", "Asks when a short call would suit."),
                       (81, 3, f"Your profile for the {app['role']} role", "Says the profile is being looked at.")]]
        next(r for r in self.reviews if r["gmail_message_id"] == mail["gmail_message_id"])["payload"]["related"] = [
            {"id": m["gmail_message_id"], "date": m["received_at"], "subject": m["subject"],
             "thread_id": m["gmail_thread_id"]} for m in earlier]

    def review(self, typ: str, app_code: str | None, email: dict, ago: int, extra: dict, reason: str) -> dict:
        return {"type": typ, "app_code": app_code, "gmail_message_id": email["gmail_message_id"],
                "payload": {"subject": email["subject"], "from": email["from_address"], "classification": email["classification"],
                            "summary": email["summary"], "received_at": email["received_at"], **extra},
                "reason": reason, "status": "open", "created_at": _iso(_key_dt(email["received_at"]) + timedelta(minutes=9)),
                "resolved_at": None}

    def ai_usage(self) -> None:
        for ago, calls, failed in [(6, 14, 0), (5, 22, 1), (4, 9, 0), (3, 31, 2), (2, 18, 0), (1, 26, 1), (0, 7, 0)]:
            for k in range(calls):
                at = min(self.when(ago, 7, 22), self.now - timedelta(minutes=5))
                ok = k >= failed
                self.usage.append({"called_at": _iso(at), "model": "gemini-3.5-flash-lite", "purpose": "classify:v2",
                                   "gmail_message_id": None, "tokens_in": self.rng.randint(420, 900),
                                   "tokens_out": self.rng.randint(60, 140), "latency_ms": self.rng.randint(600, 1900),
                                   "success": ok, "error": None})  # failures counted, no error text: nothing to act on in a demo

    def sync_script(self) -> dict:
        """What the demo's "Sync now" finds: two new e-mails, written once per visitor."""
        waiting = [a for a in self.apps if a["status"] == "Waiting for Reply" and a["_slot"]["age"] <= 12
                   and not a["status_locked"] and a["platform"] != "Direct Email"]
        reply_to = next((a for a in waiting if self.person(a["company"])), waiting[0])
        reject = next(a for a in waiting if a is not reply_to)
        who = self.person(reply_to["company"]) or self.team(reply_to["company"])
        return {
            "done": False,
            "items": [
                {"app_code": reply_to["app_code"], "status": "Under Review", "classification": "Recruiter Reply",
                 "from": f"{who[0]} <{who[1]}>", "subject": f"Re: {reply_to['role']} application",
                 "summary": "The recruiter liked the profile and asks for a 15-minute call tomorrow or Thursday."},
                {"app_code": reject["app_code"], "status": "Rejected", "classification": "Rejection",
                 "from": "{} <{}>".format(*self.team(reject["company"])), "subject": f"Your application for {reject['role']}",
                 "summary": "Thanks for applying; the role has been filled."},
            ],
        }

    # -- assemble --------------------------------------------------------------------------------------------------
    def db(self) -> DemoDB:
        self.build_apps()
        self.extras()
        self.ai_usage()
        script = self.sync_script()
        # Imported rows: what happened before the import is already part of the imported row, not separate history.
        created = {e["app_code"]: e for e in self.log if e["action"] == "created"}
        snapshot = {a["app_code"]: a for a in self.apps}
        initial = {"status": "Waiting for Reply", "latest_reply_summary": None, "notes": None, "follow_up_count": 0,
                   "last_follow_up_date": None, "status_locked": False, "interview_at": None, "gmail_thread_ids": []}
        kept = []
        pre: dict[str, dict] = {}
        for e in sorted(self.log, key=lambda e: e["at"]):
            c = created[e["app_code"]]
            if e["action"] == "updated" and c["actor"] == "claude" and e["at"] < c["at"]:
                state = pre.setdefault(e["app_code"], {})
                state.update({k: v["to"] for k, v in e["changes"].items()})
                continue
            kept.append(e)
        self.log = kept
        # activity_log in time order, and each application's version = its latest change
        self.log.sort(key=lambda e: e["at"])
        logs = []
        last: dict[str, tuple[datetime, str]] = {}
        for i, e in enumerate(self.log, start=1):
            at = min(e["at"], self.now - timedelta(minutes=2))
            changes = e["changes"]
            if e["action"] == "created":
                a = snapshot[e["app_code"]]
                changes = ({k: v for k, v in a.items() if not k.startswith("_")} | initial
                           | {"updated_by": e["actor"], "last_update_date": a["date_applied"]} | pre.get(e["app_code"], {}))
            logs.append({"id": i, "app_code": e["app_code"], "actor": e["actor"], "action": e["action"],
                         "changes": changes, "created_at": _iso(at)})
            last[e["app_code"]] = (at, e["actor"])
        apps = []
        for a in self.apps:
            at, actor = last[a["app_code"]]
            row = {k: v for k, v in a.items() if not k.startswith("_")}
            row["updated_at"], row["updated_by"] = _iso(at), actor
            apps.append(row)
        emails = sorted(self.emails, key=lambda e: e["received_at"])
        reviews = [{"id": i, **r} for i, r in enumerate(sorted(self.reviews, key=lambda r: r["created_at"]), start=1)]
        usage = [{"id": i, **u} for i, u in enumerate(sorted(self.usage, key=lambda u: u["called_at"]), start=1)]
        last_sync = _iso(self.now - timedelta(minutes=3))
        state = [
            {"key": "last_sync_at", "value": {"at": last_sync, "summary": {
                "partial": False, "in_mailbox": 2481, "new_messages": 4, "relevant": 2, "ignored": 2, "matched": 2,
                "unmatched": 0, "applications_updated": 1, "status_changes": 1, "review_items": 0, "conflicts": 0,
                "by_rules": 2, "by_ai": 0, "pending": 0, "errors": 0, "ai": {"configured": False}}}, "updated_at": last_sync},
            {"key": "demo_sync_script", "value": script, "updated_at": last_sync},
            {"key": "gmail_refresh_token", "value": dict(DEMO_TOKEN), "updated_at": last_sync},
        ]
        return DemoDB(
            {"applications": apps, "emails": emails, "review_items": reviews, "activity_log": logs, "ai_usage": usage,
             "sync_state": state},
            app_seq=len(apps), ids={"review_items": len(reviews), "activity_log": len(logs), "ai_usage": len(usage)},
        )


def _key_dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def build(today: date, now: datetime | None = None) -> DemoDB:
    """A fresh demo database for `today` (Dubai date)."""
    now = now or datetime.now(timezone.utc)
    return _Builder(today, now).db()
