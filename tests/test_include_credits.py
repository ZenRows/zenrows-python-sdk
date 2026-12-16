"""`include=credits`: the params pass through, and parse_credits_response()
reads the wrapped body."""

import base64
import json
from unittest import TestCase, mock

import pytest
from requests import Response, Session

from zenrows import (
    CreditsResponse,
    NotCreditsResponseError,
    ZenRowsClient,
    parse_credits_response,
)


def _response(status_code: int, body: bytes) -> Response:
    response = Response()
    response.status_code = status_code
    response._content = body
    return response


class TestIncludeCreditsParam(TestCase):
    @mock.patch.object(Session, "request")
    def test_include_is_sent_as_a_query_parameter(self, request):
        request.return_value = _response(200, b"{}")
        ZenRowsClient("APIKEY").get("http://example.com", params={"include": "credits"})
        assert request.call_args.kwargs["params"]["include"] == "credits"

    @mock.patch.object(Session, "request")
    def test_no_include_by_default(self, request):
        request.return_value = _response(200, b"<html></html>")
        ZenRowsClient("APIKEY").get("http://example.com")
        assert "include" not in request.call_args.kwargs["params"]


def test_parse_text_body():
    body = {"content": '<html>{"a":1}</html>', "encoding": "utf8", "credits": 5}
    parsed = parse_credits_response(_response(200, json.dumps(body).encode()))
    assert parsed == CreditsResponse(content='<html>{"a":1}</html>', encoding="utf8", credits=5)
    assert parsed.body() == b'<html>{"a":1}</html>'


def test_parse_base64_body():
    png = b"\x89PNG\r\n\x1a\n\xff"
    body = {"content": base64.b64encode(png).decode(), "encoding": "base64", "credits": 0}
    assert parse_credits_response(_response(200, json.dumps(body).encode())).body() == png


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, b"<html></html>"),
        (200, b'{"title": "x"}'),
        (200, b'{"content": "x", "encoding": "utf8"}'),
        (200, b'{"content": "x", "encoding": "utf8", "credits": true}'),
        (200, b'["content"]'),
        (404, b'{"code": "RESP002", "status": 404}'),
    ],
)
def test_parse_rejects_other_bodies(status, body):
    with pytest.raises(NotCreditsResponseError):
        parse_credits_response(_response(status, body))
