"""One role-local Wikidata request; no publication authority."""

import json
import math
import re
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from time import monotonic, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.trend_collection.rate_limit import retry_deadline
from app.trend_collection.supply_adapter import SupplyBlocked

ENDPOINT = "https://www.wikidata.org/w/api.php"
TIMEOUT = 5
MAX_BYTES = 2 * 1024 * 1024


class WikidataRateLimited(SupplyBlocked):
    """Known pre-write upstream throttling; preserve the provider reason."""

    def __init__(self, reason, headers, now):
        super().__init__(reason)
        self.retry_not_before = retry_deadline(headers, now)
        self.retry_after_seconds = _retry_after_seconds(headers, now)


def _retry_after_seconds(headers, now):
    """Diagnostic only; never change the deadline used for scheduling."""
    raw = headers.get("Retry-After")
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    try:
        if re.fullmatch(r"[0-9]{1,12}", raw):
            seconds = int(raw)
        else:
            stamp = parsedate_to_datetime(raw)
            if stamp is None or stamp.utcoffset() is None:
                return None
            seconds = max(0, math.ceil(stamp.timestamp() - now))
        return seconds if 0 <= seconds <= 253402300799 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SupplyBlocked("WIKIDATA_REDIRECT_BLOCKED")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("non-finite JSON value")


def valid_title(title):
    # Pipe is the Action API multi-value separator; never send a batch.
    return (
        type(title) is str and 1 <= len(title) <= 255
        and bool(title.strip()) and "|" not in title
        and not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)
        and not any(0xD800 <= ord(char) <= 0xDFFF for char in title)
    )


class WikidataClient:
    """Construct once per independent role attempt; no automatic retry."""

    def __init__(self, contact: str, *, opener=None, wall_clock=None):
        self._clock = time if wall_clock is None else wall_clock
        if (
            type(contact) is not str
            or re.fullmatch(r"[^\s@();]+@[^\s@();]+\.[^\s@();]+", contact) is None
            or not contact.isascii() or not contact.isprintable()
            or len(contact) > 254
        ):
            raise SupplyBlocked("WIKIDATA_CONTACT_INVALID")
        self._user_agent = f"TrendLeader-Evidence/1.0 ({contact})"
        self._opener = opener if opener is not None else build_opener(
            ProxyHandler({}), _NoRedirect(),
        )
        self._used = False
        self.http_attempts = 0

    def get_entity(self, title: str) -> dict:
        if not valid_title(title):
            raise SupplyBlocked("WIKIDATA_TITLE_INVALID")
        if self._used:
            raise SupplyBlocked("WIKIDATA_REQUEST_BUDGET")
        # Consume before I/O, including failures.
        self._used = True
        query = urlencode({
            "action": "wbgetentities", "sites": "kowiki", "titles": title,
            "props": "labels|aliases|claims|sitelinks", "languages": "ko|en",
            "sitefilter": "kowiki", "format": "json", "maxlag": 5,
        })
        return self._request(query, require_success=True)

    def _request(self, query: str, *, require_success: bool) -> dict:
        request = Request(
            f"{ENDPOINT}?{query}",
            headers={
                "User-Agent": self._user_agent, "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            method="GET",
        )
        deadline = monotonic() + TIMEOUT
        self.http_attempts += 1
        try:
            with self._opener.open(request, timeout=TIMEOUT) as response:
                headers = response.headers
                if response.status != 200:
                    raise SupplyBlocked("WIKIDATA_UNEXPECTED_STATUS")
                if (
                    response.headers.get("Content-Encoding", "identity")
                    != "identity"
                    or response.headers.get_content_type() != "application/json"
                ):
                    raise SupplyBlocked("WIKIDATA_RESPONSE_MEDIA_INVALID")
                data = bytearray()
                while True:
                    if monotonic() >= deadline:
                        raise SupplyBlocked("WIKIDATA_TIMEOUT")
                    chunk = response.read1(min(65536, MAX_BYTES + 1 - len(data)))
                    if monotonic() >= deadline:
                        raise SupplyBlocked("WIKIDATA_TIMEOUT")
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        raise SupplyBlocked("WIKIDATA_RESPONSE_TOO_LARGE")
        except HTTPError as exc:
            try:
                if exc.code == 429 or (
                    exc.code == 503 and (exc.headers or {}).get("Retry-After")
                ):
                    raise WikidataRateLimited(
                        f"WIKIDATA_HTTP_{exc.code}", exc.headers or {}, self._clock(),
                    ) from None
                raise SupplyBlocked(f"WIKIDATA_HTTP_{exc.code}") from None
            finally:
                exc.close()
        except TimeoutError:
            raise SupplyBlocked("WIKIDATA_TIMEOUT") from None
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise SupplyBlocked("WIKIDATA_TIMEOUT") from None
            raise SupplyBlocked("WIKIDATA_NETWORK_ERROR") from None
        except (OSError, HTTPException):
            raise SupplyBlocked("WIKIDATA_NETWORK_ERROR") from None
        try:
            payload = json.loads(
                data, object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
            )
        except (ValueError, UnicodeError, RecursionError):
            raise SupplyBlocked("WIKIDATA_INVALID_JSON") from None
        if type(payload) is not dict:
            raise SupplyBlocked("WIKIDATA_RESPONSE_INVALID")
        if "error" in payload:
            error = payload["error"]
            if type(error) is dict and error.get("code") == "maxlag":
                raise WikidataRateLimited("WIKIDATA_MAXLAG", headers, self._clock())
            raise SupplyBlocked("WIKIDATA_API_ERROR")
        if "warnings" in payload or (require_success and (
            type(payload.get("success")) is not int or payload["success"] != 1
        )):
            raise SupplyBlocked("WIKIDATA_RESPONSE_INVALID")
        return payload


class ExploreWikidataClient(WikidataClient):
    """Separate, one-topic reverse-ID lookup; at most two HTTP requests."""

    def get_entity(self, title: str) -> dict:
        raise SupplyBlocked("WIKIDATA_EXPLORE_MODE_REQUIRED")

    def find_topic(
        self, topic_id: str, *, include_food_sitelinks: bool = False,
    ) -> dict | None:
        if type(include_food_sitelinks) is not bool:
            raise SupplyBlocked("WIKIDATA_EXPLORE_MODE_INVALID")
        if type(topic_id) is not str or not re.fullmatch(
            r"/[mg]/[A-Za-z0-9_]{1,96}", topic_id,
        ):
            raise SupplyBlocked("WIKIDATA_TOPIC_ID_INVALID")
        if self._used:
            raise SupplyBlocked("WIKIDATA_REQUEST_BUDGET")
        self._used = True
        prop = "P646" if topic_id.startswith("/m/") else "P2671"
        result = self._request(urlencode({
            "action": "query", "list": "search", "srnamespace": 0,
            "srsearch": f"haswbstatement:{prop}={topic_id}",
            "srlimit": 2, "srinfo": "totalhits", "srprop": "",
            "format": "json", "maxlag": 5,
        }), require_success=False)
        query = result.get("query")
        if type(query) is not dict:
            raise SupplyBlocked("WIKIDATA_SEARCH_RESPONSE_INVALID")
        info, rows = query.get("searchinfo"), query.get("search")
        if (type(info) is not dict or type(info.get("totalhits")) is not int
                or info["totalhits"] < 0 or type(rows) is not list
                or len(rows) > 2):
            raise SupplyBlocked("WIKIDATA_SEARCH_RESPONSE_INVALID")
        if "continue" in result or info["totalhits"] != 1 or len(rows) != 1:
            return None
        row = rows[0]
        if (type(row) is not dict or row.get("ns") != 0
                or type(row.get("title")) is not str
                or not re.fullmatch(r"Q[1-9][0-9]{0,19}", row["title"])):
            raise SupplyBlocked("WIKIDATA_SEARCH_RESPONSE_INVALID")
        qid = row["title"]
        detail_params = {
            "action": "wbgetentities", "ids": qid,
            "props": "labels|aliases|claims", "languages": "ko|en",
            "format": "json", "maxlag": 5,
        }
        if include_food_sitelinks:
            # R14: same detail request, only exact ko/en Wikipedia titles.
            detail_params["props"] += "|sitelinks"
            detail_params["sitefilter"] = "kowiki|enwiki"
        detail = self._request(urlencode(detail_params), require_success=True)
        entities = detail.get("entities")
        if type(entities) is not dict or set(entities) != {qid}:
            raise SupplyBlocked("WIKIDATA_RESPONSE_INVALID")
        entity = entities[qid]
        if (type(entity) is not dict or entity.get("id") != qid
                or entity.get("type") != "item" or "missing" in entity):
            raise SupplyBlocked("WIKIDATA_RESPONSE_INVALID")
        return entity
