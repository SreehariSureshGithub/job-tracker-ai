"""Naukrigulf's "application summary": every job applied to that day, one (role, company, location, status) block each."""
import re

from .base import Extraction, JobEvent, Mail, body_lines, ignored, is_badge, place, stated_date, unknown

SENDERS = ("updates@naukrigulf.com",)

_COUNT = re.compile(r"^check the status of (?:all the (\d+) jobs|the job) you[’']ve applied to", re.I)
_DAY = re.compile(r"^On \d{1,2} [A-Z][a-z]{2} \d{4}$")
_INTRO = re.compile(r"^view apply history$|chances of hearing back", re.I)
# the role is the bold link and the company the span after it: two rows, even where the markup has no break between
_ROLE_END = re.compile(r"(</strong>)(\s*<span\b)", re.I)
_END = re.compile(r"^(view all \d+ jobs|checkout how you rank|view apply status|you have \d+ external|get instant updates)", re.I)


def parse(mail: Mail) -> Extraction:
    if re.search(r"you appeared in \d+ search", mail.subject, re.I):
        return ignored("naukrigulf_searches")
    if "application summary" not in mail.subject.lower():
        return unknown("naukrigulf")
    lines = body_lines("", _ROLE_END.sub(r"\1<br>\2", mail.html))[0] if mail.html.strip() else mail.lines
    head = next(((i, m) for i, x in enumerate(lines) if (m := _COUNT.match(x))), None)
    if head is None:
        return unknown("naukrigulf_summary")
    start, count = head[0] + 1, int(head[1].group(1) or 1)
    applied_on = None
    while start < len(lines) and (_DAY.match(lines[start]) or _INTRO.search(lines[start])):
        if _DAY.match(lines[start]):
            applied_on = stated_date(lines[start], mail.received_on)
        start += 1

    jobs, block, broken = [], [], False
    for line in lines[start:]:
        if _END.match(line):
            break
        if line.lower() == "view job":
            continue
        if line.lower() != "application submitted":  # any other status is one we do not know
            block.append(line)
            continue
        if len(block) == 3 and not is_badge(block[0]):
            location, mode = place(block[2])
            jobs.append(JobEvent("applied", company=block[1], role=block[0], location=location, work_mode=mode,
                                 applied_on=applied_on))
        else:
            broken = True  # a row is missing or new: the fields of this job cannot be told apart
        block = []
    return Extraction("naukrigulf_summary", complete=not broken and not block and len(jobs) == count, jobs=jobs)
