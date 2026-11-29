"""Pure first-party content evidence screening; no network or publish authority.

Only caller-supplied HTML is inspected. The future role-bound reader must
establish its provenance and permitted use; a URL string is not that proof.
"""

from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from unicodedata import category, normalize
from urllib.parse import unquote, urlsplit

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_classifier import classify

MAX_HTML_BYTES = 512_000
_HOSTS = frozenset({"cjenm.com", "www.cjenm.com"})
_PREFIX = "/ko/featured-contents/"
_TYPES = frozenset({"드라마", "예능", "영화"})
EVIDENCE_VERSION = "cjenm-content-title-1"


@dataclass(frozen=True, slots=True)
class OfficialContentEvidence:
    source_url: str
    parent_code: str
    child_name: str
    evidence_ref: str


def _text(value: str) -> str:
    return normalize("NFC", " ".join(value.split()))


def _detail_url(url: str) -> bool:
    if not isinstance(url, str) or not 1 <= len(url) <= 2048:
        return False
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https" or parts.netloc not in _HOSTS
            or parts.query or parts.fragment or "?" in url or "#" in url
            or not parts.path.startswith(_PREFIX)
            or not parts.path.endswith("/")
            or any(category(ch).startswith("C") for ch in url)
        ):
            return False
        slug = unquote(parts.path[len(_PREFIX):-1], errors="strict")
        return bool(slug) and not (
            "/" in slug or "\\" in slug or "%" in slug
            or slug in {".", ".."}
            or any(category(ch).startswith("C") for ch in slug)
        )
    except (ValueError, UnicodeError):
        return False


class _ContentPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_head = False
        self.in_body = False
        self.capture = None
        self.parts: list[str] = []
        self.titles: list[str] = []
        self.headings: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "head":
            self.in_head = True
        elif tag == "body":
            self.in_body = True
        if self.capture is None and (
            (tag == "title" and self.in_head)
            or (tag == "h1" and self.in_body)
        ):
            self.capture = tag
            self.parts = []

    def handle_data(self, data):
        if self.capture is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.capture:
            value = _text("".join(self.parts))
            target = self.titles if tag == "title" else self.headings
            target.append(value)
            self.capture = None
        if tag == "head":
            self.in_head = False
        elif tag == "body":
            self.in_body = False


def classify_official_content(
    lead: TrendingLead, topics: dict[str, tuple[str, str]], *,
    source_url: str, html: bytes,
) -> OfficialContentEvidence | None:
    """Screen an exact CJ ENM work page, not search snippets or arbitrary text.

    A result is a proposed category only. Existing adapters intentionally
    cannot use it as publication authority until independent fetch is bound.
    """
    if (
        not lead.is_active or "ENTERTAINMENT" not in lead.possible_root_codes
        or not classify(lead, topics).needs_evidence
        or not _detail_url(source_url)
        or type(html) is not bytes or not 1 <= len(html) <= MAX_HTML_BYTES
    ):
        return None
    parser = _ContentPage()
    try:
        parser.feed(html.decode("utf-8", errors="strict"))
        parser.close()
    except (ValueError, UnicodeError, RecursionError):
        return None
    if (
        parser.capture is not None
        or len(parser.titles) != 1 or len(parser.headings) != 1
    ):
        return None
    name = _text(lead.query)
    if not name or parser.headings[0] != name:
        return None
    title = parser.titles[0].split(" | ")
    if (
        len(title) != 3 or title[0] != name
        or title[1] not in _TYPES or title[2] != "CJ ENM"
    ):
        return None
    child = title[1]
    # Bind only stable classification facts; never retain article text/images.
    evidence_ref = sha256(
        "\n".join((EVIDENCE_VERSION, source_url, name, child)).encode("utf-8")
    ).hexdigest()
    return OfficialContentEvidence(
        source_url, "ENTERTAINMENT", child, evidence_ref,
    )
