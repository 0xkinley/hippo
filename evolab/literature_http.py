"""Read size-limited public metadata through the shared egress policy."""

from urllib.request import Request

from . import egress


def read(url, timeout=30):
    request = Request(url, headers={"User-Agent": "EvoLab literature review"})
    try:
        with egress.open(request, purpose="literature", timeout=timeout) as response:
            raw = response.read(32 * 1024 * 1024 + 1)
    except OSError:
        raise ValueError("Could not reach the literature service. Try the search again.") from None
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("The literature service returned more metadata than can be read at once.")
    return raw
