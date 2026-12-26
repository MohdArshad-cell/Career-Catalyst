"""Advisory preflight only. The rendered PDF remains authoritative."""
from math import ceil

PAGE_LIMIT = {"one_page": 1, "two_page": 2}
# Conservative estimates in printable characters, including heading allowances.
CAPACITY = {"classic": 3100, "modern_line": 3300, "one_column": 3600, "base_template": 3200,
            "elegant": 2850, "professional": 3200}


def text_size(value):
    if isinstance(value, dict):
        return sum(map(text_size, value.values()))
    if isinstance(value, list):
        return sum(map(text_size, value))
    return len(value) if isinstance(value, str) else 0


def budget(resume, template, mode, original_pages=None):
    counts = [sum(len(entry.get("descriptionPoints") or []) for entry in resume.get(key) or [])
              for key in ("experience", "projects")]
    capacity = CAPACITY[template]
    sizes = {key: text_size(value) for key, value in resume.items() if value}
    length = sum(sizes.values()) + 55 * len(sizes) + 32 * sum(counts)
    pages = PAGE_LIMIT.get(mode) or original_pages or max(1, ceil(length / capacity))
    space = pages * capacity - length + sizes.get("summary", 0)
    summary = 75 if mode == "extended_cv" else min(75, max(40, space // 7))
    return {"mode": mode, "pages": PAGE_LIMIT.get(mode), "original_pages": original_pages,
            "work_bullets": counts[0], "project_bullets": counts[1], "summary_words_max": summary,
            "bullet_chars_target": 145 if space < 280 and mode != "extended_cv" else 185}
