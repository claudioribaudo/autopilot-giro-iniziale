import json
import re
import math
from concurrent.futures import ThreadPoolExecutor

import requests

DEFAULT_PORT = 8000


def get_port(args, unknown, name="default", default=DEFAULT_PORT):
    """Listening port. ALIDA injects it as `--ports.<name>.number=8000` (name = the port "name" in portsToExpose);
    fallback: the --portsToExpose JSON, then 8000."""
    flag = f"--ports.{name}.number"
    for i, tok in enumerate(unknown):
        value = None
        if tok.startswith(flag + "="):
            value = tok.split("=", 1)[1]
        elif tok == flag and i + 1 < len(unknown):
            value = unknown[i + 1]
        if value not in (None, "", "null"):
            try:
                return int(float(value))
            except ValueError:
                print(f"invalid {flag}={value}, ignoring", flush=True)
    if args.ports_to_expose not in (None, "", "null"):
        try:
            for p in json.loads(args.ports_to_expose)["ports"]:
                if p.get("name", name) == name:
                    return int(p["port"])
        except Exception as e:
            print(f"cannot parse portsToExpose ({e})", flush=True)
    return default


# ALIDA publishes an exposed port as https://<alida-host>/<uuid>/... (see the `expose` block of the workflow).
# Requests may reach the container with that /<uuid> prefix still in the path: strip it so the routes match.
_ALIDA_PREFIX = re.compile(r"^/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)")


class StripAlidaPrefix:
    """Pure ASGI middleware: /<uuid>/infer -> /infer. Requests without the prefix are untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            m = _ALIDA_PREFIX.match(scope.get("path", ""))
            if m:
                n = len(m.group(0))
                scope = dict(scope)
                scope["path"] = scope["path"][n:] or "/"
                if scope.get("raw_path"):
                    scope["raw_path"] = scope["raw_path"][n:] or b"/"
        await self.app(scope, receive, send)


def dest(flag):
    return re.sub(r"[^0-9a-z]+", "_", flag.lower())


def _url_from_value(value):
    """URL from an endpoint-port value. ALIDA passes the asset of the wired output port:
    {"dataset": {"type": "endpoint", "details": {"url": "http://bda-BDA-SERVICE:80", "format": "endpoint"}}, ...}.
    A plain http(s) URL is accepted too."""
    if value in (None, "", "null"):
        return None
    value = str(value).strip()
    if value.startswith("{"):
        try:
            data = json.loads(value)
        except ValueError:
            return None
        for path in (("dataset", "details", "url"), ("details", "url"), ("url",)):
            cur = data
            for key in path:
                cur = cur.get(key) if isinstance(cur, dict) else None
            if isinstance(cur, str) and cur.startswith(("http://", "https://")):
                return cur.rstrip("/")
        return None
    if value.startswith(("http://", "https://")):
        return value.rstrip("/")
    return None


def resolve_service_url(args, unknown, param, port):
    """Base URL of another service. Order: the explicit STRING param (manual override), then the endpoint
    input `port` wired in the Designer (its own value, or any `--PORT.*=` sub-argument holding a URL).
    Returns (url, source) or (None, None)."""
    manual = _url_from_value(getattr(args, param, None))
    if manual:
        return manual, f"--{param}"
    url = _url_from_value(getattr(args, dest(port), None))
    if url:
        return url, f"--{port}"
    prefix = f"--{port}."
    for tok in unknown:
        if tok.startswith(prefix) and "=" in tok:
            url = _url_from_value(tok.split("=", 1)[1])
            if url:
                return url, tok.split("=", 1)[0]
    return None, None


def parse_float(v):
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


class Notifier:
    """Fire-and-forget JSON POSTs to another service, like Node-RED 'http request' nodes."""

    def __init__(self, base_url, name, workers=8, timeout=5):
        self.base_url = (base_url or "").rstrip("/")
        self.name = name
        self.timeout = timeout
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.failures = 0

    def post(self, path, payload):
        if not self.base_url:
            return
        # snapshot now: the caller may keep mutating the object (Node-RED serialises at send time)
        self.pool.submit(self._post, path, json.loads(json.dumps(payload)))

    def _post(self, path, payload):
        url = self.base_url + path
        try:
            r = requests.post(url, json=payload, timeout=self.timeout)
            if r.status_code >= 400:
                print(f"{self.name} POST {path} -> HTTP {r.status_code}: {r.text[:200]}", flush=True)
            if self.failures:
                print(f"{self.name} reachable again after {self.failures} failed calls", flush=True)
                self.failures = 0
        except Exception as e:
            self.failures += 1
            if self.failures == 1 or self.failures % 50 == 0:
                print(f"{self.name} POST {url} failed ({self.failures}x): {e}", flush=True)


def http_call(method, url, payload=None, timeout=5):
    """Blocking call used by the proxy endpoints: returns (status_code, body_text, content_type)."""
    r = requests.request(method, url, json=payload, timeout=timeout)
    return r.status_code, r.text, r.headers.get("content-type", "application/json")


def ml_infer(ml_url, quality, timeout=5):
    """POST {ml_url}/infer {"quality": q} -> speed (int)."""
    r = requests.post(ml_url.rstrip("/") + "/infer", json={"quality": quality}, timeout=timeout)
    r.raise_for_status()
    return r.json()["speed"]
