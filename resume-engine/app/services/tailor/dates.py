"""Merge known employment intervals without assigning tenure to skills."""
from datetime import date, datetime
import re


def month_index(text):
    if not text or not re.search(r"\d", text):
        return None
    for pattern in ("%Y-%m", "%b %Y", "%B %Y", "%m/%Y", "%m-%Y"):
        try:
            parsed = datetime.strptime(text.strip(), pattern)
            return parsed.year * 12 + parsed.month - 1
        except ValueError:
            continue
    # Year-only dates remain approximate and are preserved in the profile.
    return None


def known_employment_months(experience, today=None):
    today = today or date.today()
    current = today.year * 12 + today.month - 1
    ranges = []
    for job in experience:
        start = month_index(job.get("startDate"))
        end_date = (job.get("endDate") or "").strip()
        end = current if end_date.casefold() in {"present", "current"} else month_index(end_date)
        if start is None or end is None or end < start or end > current:
            continue
        ranges.append((start, end + 1))
    months, latest_end = 0, 0
    for start, end in sorted(ranges):
        months += max(0, end - max(start, latest_end))
        latest_end = max(latest_end, end)
    return months
