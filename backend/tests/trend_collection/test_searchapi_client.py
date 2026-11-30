"""HTTP transport contract checks using fake responses, no live API calls."""

import json
from unittest.mock import Mock
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from app.trend_collection.searchapi_client import (
    MAX_CALLS,
    SearchApiClient,
    SearchApiClientError,
)


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, limit):
        return self.payload[:limit]


def _client(*, trending_only=False):
    opener = Mock()
    opener.open.return_value = FakeResponse({"search_metadata": {"status": "Success"},
                                             "trends": []})
    return SearchApiClient(
        "not-a-real-key", opener=opener, trending_only=trending_only,
    ), opener


def test_fixed_host_and_bearer_header_only():
    client, opener = _client()
    client.trending_now()
    request = opener.open.call_args.args[0]
    assert request.full_url == (
        "https://www.searchapi.io/api/v1/search?"
        "engine=google_trends_trending_now&geo=KR&time=past_24_hours")
    assert "not-a-real-key" not in request.full_url
    assert request.get_header("Authorization") == "Bearer not-a-real-key"
    assert opener.open.call_args.kwargs["timeout"] == 10


def test_related_news_is_fixed_endpoint():
    client, opener = _client()
    client.related_news("Abc+/=")
    url = opener.open.call_args.args[0].full_url
    assert "engine=google_trends_trending_now_news" in url
    assert "news_token=Abc%2B%2F%3D" in url


def test_request_budget():
    client, opener = _client()
    for _ in range(MAX_CALLS):
        client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_BUDGET"):
        client.trending_now()
    assert opener.open.call_count == MAX_CALLS


@pytest.mark.parametrize(
    "token", ["", "bad token", "x\n", "https://evil.org", "*" * 100],
)
def test_bad_news_tokens_do_not_trigger_io(token):
    client, opener = _client()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_NEWS_TOKEN_INVALID"):
        client.related_news(token)
    opener.open.assert_not_called()


def test_empty_error_response_never_accepted():
    client, opener = _client()
    opener.open.return_value = FakeResponse({"error": "unknown"})
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_UNCONFIRMED_RESPONSE"):
        client.trending_now()


def test_official_search_uses_existing_third_call_budget():
    client, opener = _client()
    client.trending_now()
    client.related_news("abc")
    client.official_search("시그널2")
    request = opener.open.call_args.args[0]
    assert parse_qs(urlsplit(request.full_url).query) == {
        "engine": ["google"], "q": ['"시그널2" 공식 발표'],
        "gl": ["kr"], "hl": ["ko"],
    }
    assert request.get_header("Authorization") == "Bearer not-a-real-key"
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_BUDGET"):
        client.official_search("시그널2")
    assert opener.open.call_count == 3


def test_content_search_uses_broader_literal_and_one_request():
    client, opener = _client()
    client.official_search("작품2", content_page=True)
    request = opener.open.call_args.args[0]
    assert parse_qs(urlsplit(request.full_url).query) == {
        "engine": ["google"], "q": ['"작품2" 공식'],
        "gl": ["kr"], "hl": ["ko"],
    }
    assert opener.open.call_count == 1


def test_trending_only_rejects_other_engines_before_io():
    client, opener = _client(trending_only=True)
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.related_news("abc")
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.official_search("작품")
    opener.open.assert_not_called()
    client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_BUDGET"):
        client.trending_now()
    opener.open.assert_called_once()


def test_trending_only_failed_request_consumes_budget():
    client, opener = _client(trending_only=True)
    opener.open.side_effect = URLError("offline")
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_NETWORK_ERROR"):
        client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_BUDGET"):
        client.trending_now()
    opener.open.assert_called_once()


@pytest.mark.parametrize("value", [None, 0, 1, "true"])
def test_trending_only_requires_boolean_policy(value):
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_POLICY_INVALID"):
        SearchApiClient("not-a-real-key", trending_only=value)


def test_combined_writer_only_allows_successful_trending_then_one_news():
    opener = Mock(return_value=None)
    opener.open.return_value = FakeResponse({"search_metadata": {"status": "Success"}})
    client = SearchApiClient("fixture-key", opener=opener, trending_then_news=True)
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.related_news("abc")
    client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.official_search("작품2")
    client.related_news("abc")
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_BUDGET"):
        client.related_news("abc")
    assert opener.open.call_count == 2


def test_combined_writer_failed_trending_does_not_authorize_news():
    opener = Mock()
    opener.open.side_effect = URLError("fixture")
    client = SearchApiClient("fixture-key", opener=opener, trending_then_news=True)
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_NETWORK_ERROR"):
        client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.related_news("abc")
    assert opener.open.call_count == 1


@pytest.mark.parametrize("value", [None, 1, "true"])
def test_combined_client_requires_boolean_policy(value):
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_REQUEST_POLICY_INVALID"):
        SearchApiClient("fixture-key", trending_then_news=value)
