"""Shared HTTP helper with retries. Certificate checks always stay on."""
import os
import ssl
import time
import urllib.error
import urllib.request


def _context():
    ctx = ssl.create_default_context()
    # python.org builds on macOS ship without a CA bundle, so use the system one.
    if not ctx.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


_CTX = _context()


def request(url, method="GET", data=None, headers=None, tries=3):
    """Returns response text. Only GETs are retried, so a write can never be sent twice."""
    tries = tries if method == "GET" else 1
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
            with urllib.request.urlopen(req, timeout=20, context=_CTX) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(1 + attempt)
