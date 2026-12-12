from __future__ import annotations

import json
import http.client
import urllib.error
from typing import Any
from urllib.parse import urlsplit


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


class _Client:
    def __init__(self, base_url: str, timeout: int = 30):
        u = urlsplit(base_url)
        if u.scheme not in ('http', 'https') or not u.netloc:
            raise RemoteHTTPError(0, f'URL inválida: {base_url}')
        self.scheme = u.scheme
        self.netloc = u.netloc
        self.base_path = u.path.rstrip('/')
        self.timeout = timeout
        self._conn: http.client.HTTPConnection | None = None

    def _connect(self):
        if self._conn is not None:
            return self._conn
        host = self.netloc
        if self.scheme == 'https':
            self._conn = http.client.HTTPSConnection(host, timeout=self.timeout)
        else:
            self._conn = http.client.HTTPConnection(host, timeout=self.timeout)
        return self._conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def request(self, method: str, path: str, *, token: str | None = None, body: bytes | None = None, headers: dict[str,str] | None = None, timeout: int | None = None) -> tuple[int, dict[str,str], bytes]:
        if not path.startswith('http'):
            # absolute path on same host
            if not path.startswith('/'):
                path = '/' + path
            full_path = self.base_path + path if (self.base_path and not path.startswith(self.base_path + '/')) else path
            # avoid double-prefix when path already includes base_path
            if self.base_path and path.startswith(self.base_path):
                full_path = path
            target = full_path
        else:
            # should not happen for our use
            u = urlsplit(path)
            target = (u.path or '/') + (('?' + u.query) if u.query else '')
        hdrs = _headers(token, headers)
        if body is not None and 'Content-Type' not in hdrs:
            hdrs['Content-Type'] = 'application/json'
        hdrs['Connection'] = 'keep-alive'
        hdrs['Content-Length'] = str(len(body) if body is not None else 0)
        if timeout is not None:
            self.timeout = timeout
            if self._conn is not None:
                self._conn.timeout = timeout
        conn = self._connect()
        try:
            conn.request(method.upper(), target, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
        except (http.client.RemoteDisconnected, ConnectionError, BrokenPipeError, TimeoutError, OSError):
            # retry once with fresh connection
            self.close()
            conn = self._connect()
            conn.request(method.upper(), target, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
        return status, resp_headers, raw


# simple per-process cache (keyed by base_url)
_clients: dict[str, _Client] = {}

def _get_client(url: str, timeout: int) -> tuple[_Client, str]:
    u = urlsplit(url)
    base = f"{u.scheme}://{u.netloc}"
    key = base
    c = _clients.get(key)
    if c is None:
        c = _Client(base, timeout=timeout)
        _clients[key] = c
    else:
        c.timeout = timeout
    path = (u.path or '/') + (('?' + u.query) if u.query else '')
    return c, path


def request_json(method: str, url: str, *, token: str | None = None, body: dict | None = None, timeout: int = 30) -> dict[str, Any]:
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
    try:
        client, path = _get_client(url, timeout)
        status, _hdrs, raw = client.request(method, path, token=token, body=data, timeout=timeout)
    except RemoteHTTPError:
        raise
    except Exception as e:
        raise RemoteHTTPError(0, f"Falha de conexão: {e}")
    if status >= 400:
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            payload = {"raw": raw.decode('utf-8', errors='replace')}
        msg = payload.get('message') or payload.get('error') or f'HTTP {status}'
        raise RemoteHTTPError(status, msg, payload)
    if not raw:
        return {"ok": True, "status": status}
    try:
        return json.loads(raw.decode('utf-8'))
    except Exception:
        return {"ok": True, "status": status, "raw": raw.decode('utf-8', errors='replace')}


def request_bytes(method: str, url: str, *, token: str | None = None, timeout: int = 60) -> tuple[bytes, dict[str, str]]:
    try:
        client, path = _get_client(url, timeout)
        status, hdrs, raw = client.request(method, path, token=token, body=None, timeout=timeout)
    except RemoteHTTPError:
        raise
    except Exception as e:
        raise RemoteHTTPError(0, f"Falha de conexão: {e}")
    if status >= 400:
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            payload = {"raw": raw.decode('utf-8', errors='replace')}
        msg = payload.get('message') or payload.get('error') or f'HTTP {status}'
        raise RemoteHTTPError(status, msg, payload)
    return raw, hdrs
