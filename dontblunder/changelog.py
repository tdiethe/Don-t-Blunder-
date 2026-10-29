"""The changelog (CHANGELOG.md next to this file): parsed for the /changelog
page, and the source of the app's version number (its newest entry)."""

from __future__ import annotations

import functools
import html
import re
from pathlib import Path

PATH = Path(__file__).with_name("CHANGELOG.md")
HEADING = re.compile(r"^## (\d+\.\d+\.\d+) · (\d{4}-\d{2}-\d{2})(?: · (.+))?$")


def inline(text: str) -> str:
    """The little Markdown the changelog uses (**bold**, *italic*, `code`, [links](/path)),
    as safe HTML: everything is escaped first; only same-site or https links."""
    out = html.escape(text, quote=True)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<i>\1</i>", out)
    out = re.sub(r"`(.+?)`", r"<code>\1</code>", out)

    def link(m: re.Match) -> str:
        label, url = m.group(1), html.unescape(m.group(2))
        if not (url.startswith("/") and not url.startswith("//") or url.startswith("https://")):
            return label
        attrs = "" if url.startswith("/") else ' target="_blank" rel="noopener"'
        return f'<a href="{html.escape(url, quote=True)}"{attrs}>{label}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)


def parse(text: str) -> list[dict]:
    releases: list[dict] = []
    section = item = None
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            releases.append({"version": m.group(1), "date": m.group(2), "title": m.group(3) or "",
                             "sections": []})
            section = item = None
        elif not releases:
            continue  # the preamble
        elif line.startswith("### "):
            section = {"name": line[4:].strip(), "items": []}
            releases[-1]["sections"].append(section)
            item = None
        elif line.startswith("- ") and section is not None:
            item = [line[2:].strip()]
            section["items"].append(item)
        elif line.startswith("  ") and item is not None and line.strip():
            item.append(line.strip())  # a wrapped list item
        elif not line.strip():
            item = None
    for r in releases:
        for s in r["sections"]:
            s["items"] = [inline(" ".join(parts)) for parts in s["items"]]
    return releases


@functools.lru_cache(maxsize=1)
def releases() -> list[dict]:
    return parse(PATH.read_text(encoding="utf-8"))


def version() -> str:
    return releases()[0]["version"]
