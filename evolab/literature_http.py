"""Read metadata from the literature services, keeping redirects on the original host."""

from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOSTS = {"eutils.ncbi.nlm.nih.gov", "clinicaltrials.gov", "www.informatics.jax.org"}


def allowed_host(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in HOSTS:
        raise ValueError("This literature source is outside the permitted HTTPS hosts.")
    return parts.netloc


class _SourceRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if allowed_host(newurl) != allowed_host(req.full_url):
            raise ValueError("The literature service redirected to a different host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read(url, timeout=30):
    allowed_host(url)
    request = Request(url, headers={"User-Agent": "EvoLab literature review"})
    with build_opener(_SourceRedirect()).open(request, timeout=timeout) as response:
        raw = response.read(32 * 1024 * 1024 + 1)
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("The literature service returned more metadata than can be read at once.")
    return raw
