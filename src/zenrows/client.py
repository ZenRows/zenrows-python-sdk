"""Synchronous Zenrows scraper client (the original SDK surface).

Backward-compatible with the pre-1.4 API: the constructor still takes
`(apikey, retries, concurrency)` positionally, and `get`/`post`/`put`
return a `requests.Response`. What's new in this freshen-up:

  - Modern type hints (3.10+ unions, no Optional/Dict noise)
  - Context-manager support that closes the underlying requests
    session + the thread-pool executor

For the async (job-based) Batch API, see `zenrows.ZenRowsBatchClient`.
"""

import asyncio
import base64
import math
import numbers
import os
import random
import sys
import time
import warnings
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any
from urllib.parse import quote

import requests
import urllib3
from urllib3.exceptions import ConnectTimeoutError

from zenrows.__version__ import __version__

DEFAULT_SCRAPER_URL = "https://api.zenrows.com/v1/"
DEFAULT_USER_AGENT = f"zenrows/{__version__} python"

# Statuses worth another try. A 422 is retried too, unless its body is
# Extract's `no_data_extracted` (see `is_no_data_extracted`).
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_RETRY_MIN_WAIT = 0.25
_RETRY_AFTER_CAP = 30.0
DEFAULT_RETRY_MAX_WAIT = 30.0
DEFAULT_RETRY_BUDGET = 90.0

# Clock for the retry budget; tests replace it.
_monotonic = time.monotonic

# Extract's answer when it knows the kind of page but none of the fields came
# back filled. Retrying returns the same answer, so it is never retried.
_NO_DATA_EXTRACTED = "no_data_extracted"


def _error_code(response: requests.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    code = body.get("code") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


def is_no_data_extracted(response: requests.Response) -> bool:
    """True when the response is Extract's 422 `no_data_extracted`: Extract
    knows this kind of page but found no data on it. The request is not
    charged, and the client does not retry it."""
    code = _error_code(response)
    return response.status_code == 422 and code is not None and code.lower() == _NO_DATA_EXTRACTED


class NotCreditsResponseError(ValueError):
    """The response is not the body `include=credits` returns: the request
    did not send `include=credits`, or the response is an error."""


@dataclass(frozen=True)
class CreditsResponse:
    """The body Fetch returns for a successful request sent with
    `params={"include": "credits"}`.

    `content` is the body the same request returns without `include`, as a
    string. It stays a string when that body is JSON (`extract`,
    `css_extractor`, `outputs`, `json_response`): parse it yourself. When
    `encoding` is `"base64"`, it holds a binary body (a screenshot, a PDF)
    base64-encoded: use `body()`. `credits` is the number of credits billed
    for the call, the same value as the `X-Request-Credits` header.
    """

    content: str
    encoding: str
    credits: int

    def body(self) -> bytes:
        """The page's bytes, decoding `content` when `encoding` is `"base64"`."""
        if self.encoding == "base64":
            return base64.b64decode(self.content)
        if self.encoding == "utf8":
            return self.content.encode("utf-8")
        raise ValueError(f"unknown content encoding {self.encoding!r}")


def parse_credits_response(response: requests.Response) -> CreditsResponse:
    """Decode the body of a successful request sent with `include=credits`.

    Raises `NotCreditsResponseError` for an error response or any other body.
    """
    if not 200 <= response.status_code < 300:
        raise NotCreditsResponseError(f"status {response.status_code} is not a success")
    try:
        payload = response.json()
    except ValueError as exc:
        raise NotCreditsResponseError("body is not JSON") from exc
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("content"), str)
        or not isinstance(payload.get("encoding"), str)
        or not isinstance(payload.get("credits"), int)
        or isinstance(payload.get("credits"), bool)
    ):
        raise NotCreditsResponseError("body is not an include=credits response")
    return CreditsResponse(
        content=payload["content"], encoding=payload["encoding"], credits=payload["credits"]
    )


def _retry_count(retries: Any) -> int:
    """`retries` as a count of retries; 0 or less means off. A bool or a
    non-int number still works as in 1.12.0 (True is 1, 2.5 is 2), with a
    DeprecationWarning."""
    if isinstance(retries, int) and not isinstance(retries, bool):
        return max(retries, 0)
    if not isinstance(retries, numbers.Real):
        raise TypeError(f"ZenRowsClient: retries must be an int, got {retries!r}.")
    count = int(min(retries, sys.maxsize)) if retries > 0 else 0
    warnings.warn(
        f"ZenRowsClient: pass retries as an int; {retries!r} is read as {count}.",
        DeprecationWarning,
        stacklevel=3,
    )
    return count


def _seconds(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < math.inf:
        raise ValueError(
            f"ZenRowsClient: {name} must be a number of seconds above 0, got {value!r}."
        )
    return float(value)


def _retry_after_seconds(value: str | None) -> float | None:
    """The wait a `Retry-After` header asks for, clamped to [0.25, 30] s, or
    None when it is not whole seconds (an HTTP date, a fraction, a sign)."""
    value = (value or "").strip()
    if not (value.isascii() and value.isdigit()):
        return None
    # float(), not int(): int() refuses a string of thousands of digits.
    return min(max(float(value), _RETRY_MIN_WAIT), _RETRY_AFTER_CAP)


def _jitter(attempt: int, retry_max_wait: float) -> float:
    """Full jitter: a random wait between 0.25 s and
    `min(retry_max_wait, 2 ** attempt)` s, `attempt` counting retries from 0."""
    ceiling = max(_RETRY_MIN_WAIT, min(retry_max_wait, 2**attempt))
    return _RETRY_MIN_WAIT + (ceiling - _RETRY_MIN_WAIT) * random.random()


def _can_send_again(method: str, data: Any, kwargs: dict) -> bool:
    """True for a GET whose body `requests` builds the same way on every try.
    A POST or PUT could run twice (the API does not deduplicate requests),
    and a file or stream body is used up by the first try."""
    replayable = data is None or isinstance(data, (str, bytes, Mapping, list, tuple))
    return method == "GET" and replayable and not kwargs.get("files")


def _failed_to_connect(error: requests.ConnectionError) -> bool:
    """True when the request never reached the server: connection refused,
    a name that does not resolve, or a connect timeout."""
    reason = getattr(error.args[0] if error.args else None, "reason", None)
    reason = getattr(reason, "original_error", reason)  # behind a proxy
    return isinstance(reason, ConnectTimeoutError)  # NewConnectionError is one too


def _from_target(status: int, params: dict) -> bool:
    """True when `status` may be the target site's own answer, which another
    try cannot change: any status with `original_status`, or one listed in
    `allowed_status_codes`."""
    if str(params.get("original_status", "")).strip().lower() in ("true", "1"):
        return True
    allowed = params.get("allowed_status_codes", "")
    if isinstance(allowed, (list, tuple)):
        allowed = ",".join(map(str, allowed))
    return str(status) in (code.strip() for code in str(allowed).split(","))


def _is_retryable(response: requests.Response, params: dict) -> bool:
    status = response.status_code
    if status not in _RETRY_STATUSES and (status != 422 or is_no_data_extracted(response)):
        return False
    return not _from_target(status, params)


_FALLBACK_DEPRECATED = (
    "fallback_to_autoparse is deprecated and has no effect: extract() no longer "
    "retries with autoparse. On a 403 REQS007, check `reason` in the problem "
    "body; for domain_not_prepared, prepare the domain with prepare_domain()."
)


def _check_domain(domain: str) -> None:
    # An empty domain would request the list endpoint and read its answer as
    # a status, so it never leaves the client.
    if not isinstance(domain, str) or not domain.strip():
        raise ValueError("domain must be a non-empty string")


def _prepared_domains_request(method: str, url: str, **kwargs: Any) -> requests.Response:
    # Not through `requests_session`: its retry adapter would retry a 429 or
    # 503, which these endpoints use for answers to read (out_of_allowance,
    # domain_rejection_limit, overloaded). The Go and Node SDKs skip client retries here too.
    with requests.Session() as session:
        return session.request(method, url, **kwargs)


def _prepared_domain_body(response: requests.Response) -> dict:
    if not response.ok:
        raise PreparedDomainError.from_response(response)
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise PreparedDomainError(response.status_code, None)
    return body


class PreparedDomainError(Exception):
    """A non-2xx answer from the prepared-domains endpoints
    (`prepare_domain()` / `prepared_domain_status()`).

    Branch on `status_code` + `code`; display `detail`, don't parse it.
    `code` is the problem's `code` member, for example `invalid_argument`
    (400), `not_found` (404), `in_progress` (409: a preparation is already
    running, read its status instead of resubmitting), `out_of_allowance`
    (429: no preparations left this month), `domain_rejection_limit` (429:
    this domain's preparations were rejected as many times as this month
    allows; don't retry it this month, other domains still work), or
    `overloaded` / `disabled` (503); None when the body has no code.
    `problem` holds the whole body, or None when it was not JSON; a
    `domain_rejection_limit` body also carries `domain`, `rejected`,
    `limit` and `month`.
    """

    def __init__(
        self,
        status_code: int,
        problem: dict | None,
        *,
        retry_after: float | None = None,
    ):
        self.status_code = status_code
        self.problem = problem
        # Seconds the server asked to wait (`Retry-After`), when it sent one.
        self.retry_after = retry_after

        def member(name: str) -> str | None:
            value = problem.get(name) if problem else None
            return value if isinstance(value, str) else None

        self.code = member("code")
        self.detail = member("detail")
        self.reason = member("reason")
        title = member("title") or "Prepared-domains request failed"
        explanation = self.detail or self.code
        super().__init__(f"{status_code} {title}" + (f": {explanation}" if explanation else ""))

    @classmethod
    def from_response(cls, response: requests.Response) -> "PreparedDomainError":
        try:
            body = response.json()
        except ValueError:
            body = None
        try:
            retry_after: float | None = float(response.headers.get("Retry-After", ""))
        except ValueError:
            retry_after = None
        if retry_after is not None and (not math.isfinite(retry_after) or retry_after < 0):
            retry_after = None
        return cls(
            response.status_code,
            body if isinstance(body, dict) else None,
            retry_after=retry_after,
        )


# Adaptive Stealth Mode (wire `mode=auto`) picks js_render / premium_proxy
# itself, so the API rejects it combined with either one set by hand.
_ADAPTIVE_STEALTH_CONFLICTS = ("js_render", "premium_proxy")


def _is_set(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


def _with_adaptive_stealth(params: dict, enabled: bool) -> dict:
    """Add wire `mode=auto` to `params` unless the caller already chose a
    `mode`, or forces js_render / premium_proxy, which the API won't combine
    with Adaptive Stealth Mode."""
    if not enabled or "mode" in params:
        return params
    if any(_is_set(params.get(key)) for key in _ADAPTIVE_STEALTH_CONFLICTS):
        return params
    params["mode"] = "auto"
    return params


class ZenRowsClient:
    """Synchronous client for the Zenrows scraping API.

    Example:

        client = ZenRowsClient("zr_...")
        resp = client.get("https://example.com", params={"js_render": "true"})
        print(resp.text)

    `base_url` defaults to the public production endpoint; override via
    constructor arg or `ZENROWS_SCRAPER_BASE_URL` env var.

    Retries are off by default (`retries=0`): each request is sent once.
    With `retries` above 0, a GET is retried on a 429, 500, 502, 503 or 504,
    a 422 other than `no_data_extracted`, or a failure to connect. Waits
    honour `Retry-After` in whole seconds (0.25 to 30 s), or else are
    jittered up to `retry_max_wait`, and no retry starts after
    `retry_budget` seconds from the first try. See the README for the full
    rules.
    """

    # Kept as a class attribute for compatibility — pre-1.4 callers
    # could read `ZenRowsClient.api_url` directly.
    api_url = DEFAULT_SCRAPER_URL

    def __init__(
        self,
        apikey: str,
        retries: int = 0,
        concurrency: int = 5,
        *,
        base_url: str | None = None,
        retry_max_wait: float = DEFAULT_RETRY_MAX_WAIT,
        retry_budget: float = DEFAULT_RETRY_BUDGET,
    ):
        if not apikey:
            raise ValueError("ZenRowsClient: apikey is required.")
        self.apikey = apikey
        self.api_url = base_url or os.environ.get("ZENROWS_SCRAPER_BASE_URL") or DEFAULT_SCRAPER_URL

        self._retries = _retry_count(retries)
        self.retry_max_wait = _seconds("retry_max_wait", retry_max_wait)
        self.retry_budget = _seconds("retry_budget", retry_budget)
        self.executor = ThreadPoolExecutor(max_workers=concurrency)
        self.requests_session = requests.Session()

    @property
    def retries(self) -> int:
        """How many times a call may be retried; 0 (the default) is off. Read
        on every call, so setting it after construction takes effect."""
        return self._retries

    @retries.setter
    def retries(self, value: int) -> None:
        self._retries = _retry_count(value)

    # ---- sync HTTP verbs ----

    def fetch(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Fetch a URL through Zenrows — the main page-scraping product. This is
        the primary entry point; `get()` remains as a deprecated alias.
        """
        return self._worker("GET", url, params, headers, **kwargs)

    def get(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Deprecated: use `fetch()` instead. Kept for backward compatibility."""
        return self.fetch(url, params, headers, **kwargs)

    def extract(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        mode: str = "auto",
        fallback_to_autoparse: bool = False,
        adaptive_stealth: bool = True,
        **kwargs: Any,
    ) -> requests.Response:
        """Fetch a URL and run it through Extract, Zenrows' AI-powered structured
        extraction. `mode` is one of "auto" (default), "native",
        or "standard". Thin wrapper over `fetch()` with the `extract` param set:
        no separate endpoint or auth.

        Extract works on any prepared domain (you can prepare one yourself
        with `POST /v1/extract/prepared-domains`), with any active API key.
        A 403 with `code: "REQS007"` means Extract can't extract this page.
        Check `reason` in the problem body (`response.json().get("reason")`)
        when present; older responses may not carry it:

          - `domain_not_prepared`: prepare the domain with `prepare_domain()`,
            poll `prepared_domain_status()` until `status` is `"ready"`, then
            retry.
          - `page_not_recognised`: the domain is served, but this page isn't
            one Extract extracts (a home, search, login or category page).
            Try a product, article or listing page, or retry once in a few
            minutes. Preparing the domain again changes nothing.
          - `domain_not_enabled`: preparing doesn't help. Use
            `css_extractor`, or contact support.

        The legacy domain-not-enabled code is a 402 with `code: "AUTH010"`.
        Both error responses are returned to you as is, in one request.

        `fallback_to_autoparse` is deprecated and has no effect: extract()
        never retries with autoparse. Passing True emits a
        `DeprecationWarning`.

        A 422 with `code: "no_data_extracted"` means Extract knows this kind
        of page but found no data on it. It is not charged and is never
        retried; check it with `is_no_data_extracted(response)`.

        `adaptive_stealth=True` (default) also sends Adaptive Stealth Mode
        (`mode: "auto"` at the wire-param level - unrelated to this method's own
        `mode` argument), so a target needing `js_render`/`premium_proxy` gets escalated
        automatically instead of failing with REQS002. It is skipped when
        `params` sets `js_render` or `premium_proxy` (the API rejects either
        combined with Adaptive Stealth Mode) or its own wire `mode`. Pass
        `adaptive_stealth=False` to turn it off entirely.
        """
        if fallback_to_autoparse:
            warnings.warn(_FALLBACK_DEPRECATED, DeprecationWarning, stacklevel=2)
        final_params = dict(params) if params else {}
        final_params["extract"] = mode
        _with_adaptive_stealth(final_params, adaptive_stealth)
        return self.fetch(url, final_params, headers, **kwargs)

    def post(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        data: Any = None,
        **kwargs: Any,
    ) -> requests.Response:
        return self._worker("POST", url, params, headers, data=data, **kwargs)

    def put(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        data: Any = None,
        **kwargs: Any,
    ) -> requests.Response:
        return self._worker("PUT", url, params, headers, data=data, **kwargs)

    # ---- Extract prepared domains ----

    def prepare_domain(self, domain: str, example_urls: list[str]) -> dict:
        """Submit `domain` for Extract preparation
        (`POST /v1/extract/prepared-domains`) and return the parsed status
        object the API answers with `202`: `domain`, `status` (`preparing`,
        `ready` or `failed`), `state`, `submitted_at`, `updated_at`.

        `domain` is the domain without a scheme. `example_urls` are 1 to 5
        URLs on that domain. One works; we recommend 3 or more of the same
        page type (e.g. 3 product pages), because Extract compares pages of
        one type to check the fields it found and fill in fields one page is
        missing. Several page types can share the 5 (e.g. 3 product pages +
        2 search-result pages).
        Submitting a domain that is already prepared returns its current
        status instead of starting a new run.

        Preparation takes minutes. This method does not wait for it: call
        `prepared_domain_status(domain)` until `status` is no longer
        `"preparing"`. These endpoints don't fetch pages and cost no
        credits.

        The client's `retries` setting doesn't apply to these endpoints.
        Raises `ValueError` for an empty `domain`, before any request, and
        `PreparedDomainError` on a non-2xx answer, for example 400
        `invalid_argument`, 409 `in_progress`, 429 `out_of_allowance` or
        `domain_rejection_limit`, or 503 `overloaded` / `disabled`.
        """
        _check_domain(domain)
        response = _prepared_domains_request(
            "POST",
            self._prepared_domains_url(),
            json={"domain": domain, "example_urls": list(example_urls)},
            headers=self._prepared_domains_headers(),
        )
        return _prepared_domain_body(response)

    def prepared_domain_status(self, domain: str) -> dict:
        """Read the preparation status of `domain`
        (`GET /v1/extract/prepared-domains/{domain}`) and return the parsed
        status object. `status` is `preparing`, `ready` or `failed`; a
        failed preparation carries a `failure` object with `code`, `detail`
        and `slot_consumed`. `state` and `roles` report progress.

        Raises `ValueError` for an empty `domain`, before any request, and
        `PreparedDomainError` on a non-2xx answer, for example 404
        `not_found` when your account never submitted `domain`.
        """
        _check_domain(domain)
        response = _prepared_domains_request(
            "GET",
            f"{self._prepared_domains_url()}/{quote(domain, safe='')}",
            headers=self._prepared_domains_headers(),
        )
        return _prepared_domain_body(response)

    def _prepared_domains_url(self) -> str:
        return self.api_url.rstrip("/") + "/extract/prepared-domains"

    def _prepared_domains_headers(self) -> dict:
        return {"X-API-Key": self.apikey, "User-Agent": DEFAULT_USER_AGENT}

    # ---- async-flavoured wrappers (thread-pool offload) ----

    async def fetch_async(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        return await self._offload("GET", url, params, headers, **kwargs)

    async def get_async(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Deprecated: use `fetch_async()` instead. Kept for backward compatibility."""
        return await self.fetch_async(url, params, headers, **kwargs)

    async def extract_async(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        mode: str = "auto",
        fallback_to_autoparse: bool = False,
        adaptive_stealth: bool = True,
        **kwargs: Any,
    ) -> requests.Response:
        """Async counterpart of `extract()` - see its docstring for the
        REQS007 `reason` cases, the deprecated `fallback_to_autoparse`, and
        `adaptive_stealth`."""
        if fallback_to_autoparse:
            warnings.warn(_FALLBACK_DEPRECATED, DeprecationWarning, stacklevel=2)
        final_params = dict(params) if params else {}
        final_params["extract"] = mode
        _with_adaptive_stealth(final_params, adaptive_stealth)
        return await self.fetch_async(url, final_params, headers, **kwargs)

    async def prepare_domain_async(self, domain: str, example_urls: list[str]) -> dict:
        """Async counterpart of `prepare_domain()`, run on the client's thread pool."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            self.executor, partial(self.prepare_domain, domain, example_urls)
        )

    async def prepared_domain_status_async(self, domain: str) -> dict:
        """Async counterpart of `prepared_domain_status()`, run on the client's
        thread pool."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            self.executor, partial(self.prepared_domain_status, domain)
        )

    async def post_async(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        data: Any = None,
        **kwargs: Any,
    ) -> requests.Response:
        return await self._offload("POST", url, params, headers, data=data, **kwargs)

    async def put_async(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        data: Any = None,
        **kwargs: Any,
    ) -> requests.Response:
        return await self._offload("PUT", url, params, headers, data=data, **kwargs)

    # ---- lifecycle ----

    def close(self) -> None:
        """Release the requests session + drain the thread-pool."""
        self.requests_session.close()
        self.executor.shutdown(wait=True)

    def __enter__(self) -> "ZenRowsClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- internal ----

    async def _offload(
        self,
        method: str,
        url: str,
        params: dict | None,
        headers: dict | None,
        **kwargs: Any,
    ) -> requests.Response:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            self.executor,
            partial(self._worker, method, url, params, headers, **kwargs),
        )

    def _worker(
        self,
        method: str,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        data: Any = None,
        **kwargs: Any,
    ) -> requests.Response:
        final_params: dict = {}
        if params:
            final_params.update(params)
        final_params["url"] = url
        final_params["apikey"] = self.apikey

        final_headers: dict = {"User-Agent": DEFAULT_USER_AGENT}

        if headers:
            # Caller wants their own headers forwarded to the target —
            # opt into the gateway's `custom_headers` mode and clear
            # the requests defaults that would otherwise stomp them.
            final_params["custom_headers"] = True
            final_headers["Accept"] = None
            final_headers["Accept-Encoding"] = urllib3.util.SKIP_HEADER
            final_headers["Connection"] = None
            final_headers.update(headers)

        send = partial(
            self.requests_session.request,
            method,
            self.api_url,
            params=final_params,
            headers=final_headers,
            data=data,
            **kwargs,
        )
        if not self.retries or not _can_send_again(method, data, kwargs):
            return send()
        started = _monotonic()
        for attempt in range(self.retries):
            try:
                response = send()
            except requests.ConnectionError as error:
                if not (_failed_to_connect(error) and self._wait_to_retry(attempt, started, None)):
                    raise
            else:
                retry_after = response.headers.get("Retry-After")
                if not (
                    _is_retryable(response, final_params)
                    and self._wait_to_retry(attempt, started, retry_after)
                ):
                    return response
        return send()

    def _wait_to_retry(self, attempt: int, started: float, retry_after: str | None) -> bool:
        """Sleep before retry number `attempt` (from 0) and return True, or
        return False when the wait would end past the retry budget."""
        delay = _retry_after_seconds(retry_after)
        if delay is None:
            delay = _jitter(attempt, self.retry_max_wait)
        if _monotonic() - started + delay > self.retry_budget:
            return False
        time.sleep(delay)
        return True
