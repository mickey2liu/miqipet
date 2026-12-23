"""Talking to the MiqiPet server: its address and small HTTP helpers. Standard library only.

urllib picks up the proxy environment variables (http_proxy / https_proxy / all_proxy, and the macOS
system proxy settings) by itself. No credentials are sent: the only request is the update check, and a
redirect from https down to http is refused.
"""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import core
from i18n import tr

DEFAULT_SERVER = "https://api.miqi.dev"


def _read_version() -> str:
    """The one place the app's version is written is the VERSION file next to app.py (bundled at
    BASE/VERSION by PyInstaller)."""
    try:
        return (core.BASE / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0-dev"
    except OSError:
        return "0.0.0-dev"


APP_VERSION = _read_version()
TIMEOUT_S = 20


def base_url() -> str:
    return (os.environ.get("MIQIPET_SERVER") or DEFAULT_SERVER).rstrip("/")


def absolute(url: str) -> str:
    """A path on the server (or a full address) as an absolute address, http(s) only."""
    full = urllib.parse.urljoin(base_url() + "/", url)
    if urllib.parse.urlsplit(full).scheme not in ("http", "https"):
        raise ValueError(tr("不是 http 地址：{0}", url))
    return full


class _NoDowngrade(urllib.request.HTTPRedirectHandler):
    """Never from https down to http: whatever the redirect says, the answer would come unencrypted."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (urllib.parse.urlsplit(req.full_url).scheme == "https"
                and urllib.parse.urlsplit(newurl).scheme != "https"):
            fp.close()
            raise urllib.error.URLError(tr("不安全的跳转（https → {0}）", urllib.parse.urlsplit(newurl).scheme or '?'))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_NoDowngrade())
urlopen = _opener.open   # for downloads made elsewhere (updater.py): the same redirect rules


class HttpError(Exception):
    """status 0: no answer at all (network, timeout, DNS). body: the parsed JSON body when there is one."""

    def __init__(self, status: int, message: str, body=None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body if isinstance(body, dict) else {}


def get(url: str, *, max_bytes: int = 1 << 20):
    """(status, headers, bytes) of a GET. Raises HttpError for a status >= 400 or no answer; the body
    is read up to max_bytes, more is an error. The app's version is all the request says about it."""
    headers = {"User-Agent": f"miqipet-desktop/{APP_VERSION}", "X-Clawd-Version": APP_VERSION,
               "Accept": "application/json, */*"}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _opener.open(req, timeout=TIMEOUT_S) as resp:
            body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise HttpError(resp.status, tr("内容比预期的大"))
            return resp.status, resp.headers, body
    except urllib.error.HTTPError as e:
        raw = e.read(64 * 1024)
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        raise HttpError(e.code, tr("服务器返回 {0}", e.code), parsed) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        raise HttpError(0, tr("连不上服务器：{0}", reason)) from None


def get_json(path_or_url: str):
    _, _, body = get(absolute(path_or_url))
    try:
        return json.loads(body)
    except ValueError:
        raise HttpError(200, tr("服务器返回的不是 JSON")) from None
