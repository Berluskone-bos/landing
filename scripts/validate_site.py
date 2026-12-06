#!/usr/bin/env python3
"""Dependency-free checks for the Autopromoil static website."""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
HTML_FILE = ROOT / "index.html"
CSS_FILE = ROOT / "styles.css"


class SiteParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.duplicates: set[str] = set()
        self.references: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        element_id = values.get("id")
        if element_id:
            if element_id in self.ids:
                self.duplicates.add(element_id)
            self.ids.add(element_id)

        for attribute in ("href", "src"):
            value = values.get(attribute)
            if value:
                self.references.append((attribute, value))


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)


def local_target(raw_url: str, source_file: Path) -> tuple[Path | None, str | None]:
    parsed = urlsplit(raw_url.strip())
    if parsed.scheme or parsed.netloc or raw_url.startswith(("data:", "mailto:", "tel:", "javascript:")):
        return None, None

    fragment = unquote(parsed.fragment) if parsed.fragment else None
    if not parsed.path:
        return source_file, fragment

    relative = Path(unquote(parsed.path).lstrip("/"))
    target = (ROOT / relative).resolve()
    if not target.is_relative_to(ROOT):
        return target, fragment
    if target.is_dir():
        target = target / "index.html"
    return target, fragment


def main() -> int:
    errors = 0
    if not HTML_FILE.is_file():
        fail("index.html not found")
        return 1
    if not CSS_FILE.is_file():
        fail("styles.css not found")
        return 1

    parser = SiteParser()
    try:
        parser.feed(HTML_FILE.read_text(encoding="utf-8"))
        parser.close()
    except Exception as exc:  # HTMLParser raises on malformed character references
        fail(f"could not parse index.html: {exc}")
        errors += 1

    for duplicate in sorted(parser.duplicates):
        fail(f"duplicate HTML id: #{duplicate}")
        errors += 1

    for attribute, raw_url in parser.references:
        target, fragment = local_target(raw_url, HTML_FILE)
        if target is None:
            continue
        if not target.is_relative_to(ROOT):
            fail(f"{attribute} escapes repository root: {raw_url}")
            errors += 1
            continue
        if not target.is_file():
            fail(f"missing local {attribute} target: {raw_url}")
            errors += 1
            continue
        if fragment and target == HTML_FILE and fragment not in parser.ids:
            fail(f"broken in-page link: #{fragment}")
            errors += 1

    css = CSS_FILE.read_text(encoding="utf-8")
    if css.count("{") != css.count("}"):
        fail("styles.css has unbalanced curly braces")
        errors += 1

    for match in re.finditer(r"url\((?:['\"])?(.*?)(?:['\"])?\)", css, flags=re.IGNORECASE):
        raw_url = match.group(1).strip()
        target, _ = local_target(raw_url, CSS_FILE)
        if target is None:
            continue
        if not target.is_relative_to(ROOT) or not target.is_file():
            fail(f"missing or unsafe CSS url() target: {raw_url}")
            errors += 1

    if errors:
        print(f"Site validation failed: {errors} error(s).")
        return 1

    print(f"Site validation passed: {len(parser.ids)} unique IDs and {len(parser.references)} local HTML references checked.")
    print("CSS braces and local url() references checked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
