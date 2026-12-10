"""Bounded fixed-endpoint SearchApi client; no credentials persistence."""

import json
from http.client import HTTPException
from string import ascii_letters, digits
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.trend_collection.godot_release_collector import RateLimited
from app.trend_collection.rate_limit import retry_deadline
from app.trend_collection.searchapi_discovery import official_search_query
from app.trend_collection.searchapi_explore import parameters

ENDPOINT = "https://www.searchapi.io/api/v1/search"
TIMEOUT = 10
MAX_BYTES = 512_000
MAX_CALLS = 3  # Trending + up to two News, or Trending + News + Google.
_TOKEN_ALPHABET = frozenset(ascii_letters + digits + "-_+/=")


class SearchApiClientError(RuntimeError):
    """Stable, credential-free diagnostic codes."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SearchApiClientError("SEARCHAPI_REDIRECT_BLOCKED")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("non-finite JSON value")


class SearchApiClient:
    """Caller injects a role-scoped key; this client cannot authorize publication."""

    def __init__(
        self, api_key: str, *, opener=None, wall_clock=None,
        trending_only: bool = False, trending_then_news: bool = False,
        explore_root: str | None = None,
    ):
        if (type(trending_only) is not bool or type(trending_then_news) is not bool
                or trending_only and trending_then_news
                or explore_root is not None and (trending_only or trending_then_news)):
            raise SearchApiClientError("SEARCHAPI_REQUEST_POLICY_INVALID")
        self._explore = None if explore_root is None else parameters(explore_root)
        self._trending_only = trending_only
        self._trending_then_news = trending_then_news
        self._trending_succeeded = False
        if (not isinstance(api_key, str) or not 1 <= len(api_key) <= 512
                or any(not 33 <= ord(char) <= 126 for char in api_key)):
            raise SearchApiClientError("SEARCHAPI_KEY_INVALID")
        self._key = api_key
        self._opener = opener if opener is not None else build_opener(
            ProxyHandler({}), _NoRedirect(),
        )
        if wall_clock is None:
            from time import time
            wall_clock = time
        self._clock = wall_clock
        self._calls = 0

    def _get(self, *, engine: str, **params) -> dict:
        if self._explore is not None:
            if {"engine": engine, **params} != self._explore:
                raise SearchApiClientError("SEARCHAPI_ENGINE_NOT_ALLOWED")
            if self._calls:
                raise SearchApiClientError("SEARCHAPI_REQUEST_BUDGET")
        elif engine == "google_trends":
            raise SearchApiClientError("SEARCHAPI_ENGINE_NOT_ALLOWED")
        if self._trending_only and engine != "google_trends_trending_now":
            raise SearchApiClientError("SEARCHAPI_ENGINE_NOT_ALLOWED")
        if self._trending_then_news:
            if self._calls >= 2:
                raise SearchApiClientError("SEARCHAPI_REQUEST_BUDGET")
            expected = (
                "google_trends_trending_now" if self._calls == 0
                else "google_trends_trending_now_news"
            )
            if engine != expected or (
                self._calls == 1 and not self._trending_succeeded
            ):
                raise SearchApiClientError("SEARCHAPI_ENGINE_NOT_ALLOWED")
        elif self._calls >= (1 if self._trending_only else MAX_CALLS):
            raise SearchApiClientError("SEARCHAPI_REQUEST_BUDGET")
        self._calls += 1
        query = urlencode({"engine": engine, **params})
        request = Request(
            f"{ENDPOINT}?{query}",
            headers={"Authorization": f"Bearer {self._key}",
                     "Accept": "application/json"},
            method="GET",
        )
        try:
            timeout = 60 if self._explore is not None else TIMEOUT
            with self._opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise SearchApiClientError("SEARCHAPI_UNEXPECTED_STATUS")
                raw = response.read(MAX_BYTES + 1)
        except HTTPError as exc:
            try:
                if exc.code == 429:
                    raise RateLimited(retry_deadline(
                        exc.headers or {}, self._clock(),
                    )) from None
                raise SearchApiClientError(f"SEARCHAPI_HTTP_{exc.code}") from None
            finally:
                exc.close()
        except (URLError, OSError, HTTPException):
            raise SearchApiClientError("SEARCHAPI_NETWORK_ERROR") from None
        if len(raw) > MAX_BYTES:
            raise SearchApiClientError("SEARCHAPI_RESPONSE_TOO_LARGE")
        try:
            payload = json.loads(
                raw, object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
            )
        except (UnicodeError, ValueError, RecursionError):
            raise SearchApiClientError("SEARCHAPI_INVALID_JSON") from None
        if not isinstance(payload, dict):
            raise SearchApiClientError("SEARCHAPI_INVALID_JSON")
        metadata = payload.get("search_metadata")
        if not isinstance(metadata, dict) or metadata.get("status") != "Success":
            raise SearchApiClientError("SEARCHAPI_UNCONFIRMED_RESPONSE")
        if self._trending_then_news and engine == "google_trends_trending_now":
            self._trending_succeeded = True
        return payload

    def explore_topics(self) -> dict:
        """One fixed category, one request; never use legacy transport modes."""
        if self._explore is None:
            raise SearchApiClientError("SEARCHAPI_ENGINE_NOT_ALLOWED")
        return self._get(**self._explore)

    def trending_now(self) -> dict:
        return self._get(engine="google_trends_trending_now",
                         geo="KR", time="past_24_hours")

    def related_news(self, news_token: str) -> dict:
        if (not isinstance(news_token, str)
                or not 1 <= len(news_token) <= 2048
                or any(char not in _TOKEN_ALPHABET for char in news_token)):
            raise SearchApiClientError("SEARCHAPI_NEWS_TOKEN_INVALID")
        return self._get(engine="google_trends_trending_now_news",
                         news_token=news_token)


    def official_search(self, topic: str, *, content_page: bool = False) -> dict:
        """Find possible official links; results are not verified sources."""
        return self._get(
            engine="google",
            q=official_search_query(topic, content_page=content_page),
            gl="kr", hl="ko",
        )
