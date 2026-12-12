from __future__ import annotations

import json
import urllib.request
import urllib.error
from typing import Any
from urllib.parse import urljoin


from cazzo.storage.repository import CazzoError

class RemoteHTTPError(CazzoError):
    def __init__(self, status: int, message: str, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


def _headers(token: str | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Accept": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    if extra:
        h.update(extra)
    return h


def request_json(method: str, url: str, *, token: str | None = None, body: dict | None = None, timeout: int = 30) -> dict[str, Any]:
    data = None
    headers = _headers(token)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return {"ok": True, "status": resp.status}
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        msg = payload.get("message") or payload.get("error") or f"HTTP {e.code}"
        raise RemoteHTTPError(e.code, msg, payload)
    except urllib.error.URLError as e:
        raise RemoteHTTPError(0, f"Falha de conexão: {e.reason}")


def request_bytes(method: str, url: str, *, token: str | None = None, timeout: int = 60) -> tuple[bytes, dict[str, str]]:
    headers = _headers(token)
    req = urllib.request.Request(url, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return body, {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        msg = payload.get("message") or payload.get("error") or f"HTTP {e.code}"
        raise RemoteHTTPError(e.code, msg, payload)
    except urllib.error.URLError as e:
        raise RemoteHTTPError(0, f"Falha de conexão: {e.reason}")
