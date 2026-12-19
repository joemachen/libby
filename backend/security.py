"""
Request trust checks for the local API.

Libby listens only on 127.0.0.1, but a browser on the same machine will happily
let *any* website send requests there. Two checks keep other sites out:

  * Host must be a loopback name — defeats DNS rebinding, where a hostile
    domain is re-pointed at 127.0.0.1 so the browser treats it as same-origin.
  * A state-changing request that carries an Origin header must come from a
    loopback origin — defeats cross-site form/fetch POSTs. (Browsers always
    send Origin on cross-origin POST/PUT/PATCH/DELETE; tools like curl don't,
    and are allowed.)
"""

from urllib.parse import urlsplit

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_trusted_request(method: str, host: str | None, origin: str | None) -> bool:
    """Return True if a request with these headers may use the API."""
    if _hostname(f"//{host}" if host else "") not in LOOPBACK_HOSTS:
        return False
    if method.upper() in SAFE_METHODS or origin is None:
        return True
    return _hostname(origin) in LOOPBACK_HOSTS


def _hostname(url: str) -> str | None:
    """Return the lower-cased hostname of a URL or //host[:port], or None."""
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None
