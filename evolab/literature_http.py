"""Read size-limited public metadata through the shared egress policy."""

from time import sleep
from urllib.error import HTTPError
from urllib.request import Request

from . import egress

# Public literature services (PubMed, Europe PMC) drop occasional requests. A short
# retry keeps one dropped connection from failing a whole search step.
RETRY_DELAYS = (1.0, 3.0)
_TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def _transient(error):
    if isinstance(error, egress.EgressBlocked):
        return False
    if isinstance(error, HTTPError):
        return error.code in _TRANSIENT_STATUS
    return isinstance(error, OSError)


def read(url, timeout=30):
    for attempt in range(len(RETRY_DELAYS) + 1):
        # urllib adds a Host header to a Request when it opens it. Egress allows only the
        # public headers, so every attempt needs a fresh Request.
        request = Request(url, headers={"User-Agent": "EvoLab literature review"})
        try:
            with egress.open(request, purpose="literature", timeout=timeout) as response:
                raw = response.read(32 * 1024 * 1024 + 1)
            break
        except egress.EgressBlocked:
            raise
        except OSError as error:
            if attempt == len(RETRY_DELAYS) or not _transient(error):
                raise ValueError("Could not reach the literature service. Try the search again.") from None
            sleep(RETRY_DELAYS[attempt])
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("The literature service returned more metadata than can be read at once.")
    return raw
