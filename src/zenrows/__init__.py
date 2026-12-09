"""Zenrows Python SDK.

Three clients live here:

  - `ZenRowsClient` — the original synchronous scraping API client.
    Backward-compatible with pre-1.4 usage; freshened-up internals.

  - `ZenRowsBatchClient` — the new async-job / batch API client.
    Built on a generated OpenAPI core with a hand-written ergonomic
    facade on top.

  - `ZenRowsCrawlClient` — the Crawl API client: start a crawl from
    one URL and read back the URLs (and pages) it finds.
"""

from zenrows.__version__ import __version__
from zenrows.batch import ZenRowsBatchClient
from zenrows.client import (
    CreditsResponse,
    NotCreditsResponseError,
    PreparedDomainError,
    ZenRowsClient,
    is_no_data_extracted,
    parse_credits_response,
)
from zenrows.crawl import CrawlAPIError, ZenRowsCrawlClient

__all__ = [
    "CrawlAPIError",
    "CreditsResponse",
    "NotCreditsResponseError",
    "PreparedDomainError",
    "ZenRowsBatchClient",
    "ZenRowsClient",
    "ZenRowsCrawlClient",
    "__version__",
    "is_no_data_extracted",
    "parse_credits_response",
]
