"""Carry safe PDF destinations across the plain-text upload and Vault boundary."""
import re
from urllib.parse import quote, urlsplit


def valid_destination(uri):
    if not isinstance(uri, str) or len(uri) > 2048 or re.search(r'[\s\x00-\x1f\\{}|]', uri):
        return False
    if uri.startswith("mailto:"):
        return bool(re.fullmatch(r"mailto:[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", uri))
    try:
        parts = urlsplit(uri)
        return parts.scheme in ("https", "http") and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


def pdf_destinations(document):
    return list(dict.fromkeys(uri for page in document for link in page.get_links()
                              if valid_destination(uri := link.get("uri"))))


def link_row(line):
    if not line.startswith("Links: "):
        return []
    urls = line[7:].split(" | ")
    return urls if all(map(valid_destination, urls)) else []


def add_links(resume, urls):
    contact = resume["personal_info"]
    for url in urls:
        if url.startswith("mailto:"):
            if contact.setdefault("email", url[7:]) == url[7:]:
                continue
        else:
            parts = urlsplit(url)
            host = parts.hostname.removeprefix("www.")
            if host == "linkedin.com" and parts.path.startswith("/in/"):
                contact.setdefault("linkedin", url)
            elif host == "github.com" and len(parts.path.strip("/").split("/")) == 1:
                contact.setdefault("github", url)
            elif host not in {"linkedin.com", "github.com"}:
                contact.setdefault("portfolio_url", url)
            if url in contact.values():
                continue
        extra = resume.setdefault("extra_links", [])
        if url not in extra:
            extra.append(url)


def web_target(value):
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    return quote(value, safe=":/?=@+.-%&#,;!()*'~")


def destinations(resume):
    contact = resume.get("personal_info") or {}
    if contact.get("email"):
        yield "mailto:" + contact["email"]
    for field in ("linkedin", "github", "portfolio_url"):
        if contact.get(field):
            yield web_target(contact[field])
    yield from resume.get("extra_links", [])
