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
        self.images_without_alt: list[str] = []
        self.images_without_dimensions: list[str] = []
        self.blank_targets_without_rel: list[str] = []
        self.aria_controls: list[str] = []
        self.main_count = 0
        self.h1_count = 0
        self.nav_without_name = 0
        self.document_has_lang = False
        self.has_viewport = False
        self.has_skip_link = False
        self.invalid_menu_buttons: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        element_id = values.get("id")
        if element_id:
            if element_id in self.ids:
                self.duplicates.add(element_id)
            self.ids.add(element_id)

        if tag == "html":
            self.document_has_lang = bool(values.get("lang"))
        elif tag == "meta" and values.get("name", "").lower() == "viewport":
            self.has_viewport = bool(values.get("content"))
        elif tag == "main":
            self.main_count += 1
        elif tag == "h1":
            self.h1_count += 1
        elif tag == "nav":
            if not (values.get("aria-label") or values.get("aria-labelledby")):
                self.nav_without_name += 1
        elif tag == "img":
            image_src = values.get("src") or "(src отсутствует)"
            if "alt" not in values:
                self.images_without_alt.append(image_src)
            width = values.get("width", "")
            height = values.get("height", "")
            if not (width.isdigit() and int(width) > 0 and height.isdigit() and int(height) > 0):
                self.images_without_dimensions.append(image_src)
        elif tag == "a":
            classes = (values.get("class") or "").split()
            if "skip-link" in classes and values.get("href") == "#main":
                self.has_skip_link = True
            if (values.get("target") or "").lower() == "_blank":
                rel = set((values.get("rel") or "").lower().split())
                if not {"noopener", "noreferrer"}.issubset(rel):
                    self.blank_targets_without_rel.append(values.get("href") or "(href отсутствует)")
        elif tag == "button" and "menu-toggle" in (values.get("class") or "").split():
            if not values.get("aria-label") or "aria-expanded" not in values or not values.get("aria-controls"):
                self.invalid_menu_buttons.append("кнопка .menu-toggle должна иметь aria-label, aria-expanded и aria-controls")
            elif values.get("aria-controls"):
                self.aria_controls.append(values["aria-controls"])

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

    structural_checks = [
        (parser.document_has_lang, "html element must declare a non-empty lang attribute"),
        (parser.has_viewport, "missing viewport meta tag"),
        (parser.main_count == 1, f"expected exactly one main landmark, found {parser.main_count}"),
        (parser.h1_count == 1, f"expected exactly one h1, found {parser.h1_count}"),
        (parser.has_skip_link, "missing skip link to #main"),
        (parser.nav_without_name == 0, f"{parser.nav_without_name} nav landmark(s) missing an accessible name"),
    ]
    for passed, message in structural_checks:
        if not passed:
            fail(message)
            errors += 1

    for image_src in parser.images_without_alt:
        fail(f"img is missing alt attribute: {image_src}")
        errors += 1

    for image_src in parser.images_without_dimensions:
        fail(f"img must declare positive width and height attributes: {image_src}")
        errors += 1

    for href in parser.blank_targets_without_rel:
        fail(f"target=_blank link must include rel=noopener noreferrer: {href}")
        errors += 1

    for control_id in parser.aria_controls:
        if control_id not in parser.ids:
            fail(f"aria-controls references missing id: #{control_id}")
            errors += 1

    for message in parser.invalid_menu_buttons:
        fail(message)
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
    print("Image alt text and intrinsic dimensions, CSS braces, and local url() references checked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
