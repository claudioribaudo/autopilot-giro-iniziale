import json
import re
import math
import os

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


class SpeedModel:
    """Pure-Python replica of the original Keras pipeline:
    MinMaxScaler(quality) -> Dense16 relu -> Dense8 relu -> Dense1 linear -> inverse MinMaxScaler(speed)."""

    def __init__(self, path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "weights.json")):
        with open(path, "r", encoding="utf-8") as f:
            w = json.load(f)
        self.sx = w["scaler_x"]
        self.sy = w["scaler_y"]
        self.layers = w["layers"]
        acts = ["relu"] * (len(self.layers) - 1) + ["linear"]
        self.acts = acts

    @staticmethod
    def _dense(x, kernel, bias, act):
        # kernel shape: [n_in][n_out]
        out = []
        for j in range(len(bias)):
            v = bias[j] + sum(x[i] * kernel[i][j] for i in range(len(x)))
            out.append(max(0.0, v) if act == "relu" else v)
        return out

    def predict_speed(self, quality):
        x = [quality * self.sx["scale_"] + self.sx["min_"]]
        for layer, act in zip(self.layers, self.acts):
            x = self._dense(x, layer["kernel"], layer["bias"], act)
        y = (x[0] - self.sy["min_"]) / self.sy["scale_"]
        y = min(max(y, 1.0), 20.0)
        if math.isnan(y):
            raise ValueError("model produced NaN")
        return int(round(y))
