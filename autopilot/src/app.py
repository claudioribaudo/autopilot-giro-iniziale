import asyncio
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from arguments import args, unknown
from mapek import Autopilot
from utils import Notifier, StripAlidaPrefix, http_call, ml_infer, parse_float, resolve_service_url

SIMULATOR_URL, SIMULATOR_URL_SOURCE = resolve_service_url(args, unknown, "simulator_url", "input-dataset-1")
ML_URL, ML_URL_SOURCE = resolve_service_url(args, unknown, "ml_url", "input-dataset-2")
UI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "ui.html")

ap = Autopilot(threshold=args.quality_threshold, batch_size=args.batch_size, automate=args.automate,
               simulator=Notifier(SIMULATOR_URL, "simulator"))


# ───────────────────────── ML: format_ml_request -> /infer -> update_ml_speed ─────────────────────────
class MlRequester:
    """Asks the ML service for the speed matching the current threshold. A newer request supersedes an older one;
    each request retries every 5 s until the ML service answers (services may start in any order on ALIDA)."""

    def __init__(self):
        self.generation = 0
        self.lock = threading.Lock()

    def request(self, quality):
        with self.lock:
            self.generation += 1
            gen = self.generation
        threading.Thread(target=self._run, args=(gen, quality), daemon=True).start()

    def _run(self, gen, quality):
        attempt = 0
        while gen == self.generation:
            attempt += 1
            try:
                speed = ml_infer(ML_URL, quality)
                if gen == self.generation:
                    ap.ml_suggested_speed = speed
                    print(f"ML suggested speed for quality {quality}: {speed}", flush=True)
                return
            except Exception as e:
                if attempt == 1 or attempt % 12 == 0:
                    print(f"ML request to {ML_URL}/infer failed (attempt {attempt}): {e}; retrying every 5s", flush=True)
            threading.Event().wait(5)


ml = MlRequester()


@asynccontextmanager
async def lifespan(_app):
    print(f"autopilot started: simulator={SIMULATOR_URL} (from {SIMULATOR_URL_SOURCE}) "
          f"ml={ML_URL} (from {ML_URL_SOURCE}) threshold={ap.threshold} "
          f"batch_size={ap.n_package_to_evaluate} automate={ap.automate}", flush=True)
    ml.request(ap.threshold or 0.75)
    yield


app = FastAPI(title="autopilot", description="MAPE-K autopilot (port of the Node-RED demo)", lifespan=lifespan)
app.add_middleware(StripAlidaPrefix)  # accept https://<alida-host>/<uuid>/... paths


async def body(request: Request):
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ───────────────────────── Analysis Flow: events from the simulator ─────────────────────────
@app.post("/good_area")
async def good_area(request: Request):
    pkg = await body(request)
    ap.on_area_event(pkg, ap.count_full, ap.count_batch)
    return pkg


@app.post("/scrap_area")
async def scrap_area(request: Request):
    pkg = await body(request)
    ap.on_area_event(pkg, ap.count_batch, ap.count_full)
    return pkg


@app.post("/robot")
@app.post("/package")
@app.post("/pallet")
async def machine_status(request: Request):
    payload = await body(request)
    ap.block_analysis(payload)
    return payload


@app.post("/threshold")
async def set_threshold(request: Request):
    threshold = parse_float((await body(request)).get("threshold"))
    if threshold is None or threshold < 0.0 or threshold > 1.0:
        return JSONResponse({"success": False, "error": "quality threshold must be in range [0-1]"}, status_code=400)
    ap.threshold = threshold
    print(f"Set quality threshold: {threshold * 100}%", flush=True)
    ml.request(threshold)
    return {"success": True, "threshold": threshold}


@app.get("/threshold")
async def get_threshold():
    return {"threshold": ap.threshold or 0.5}


@app.post("/analysis/package/reset")
async def reset_analysis():
    ap.reset_package_analysis()
    ml.request(ap.threshold or 0.75)
    print("Package Analysis reset", flush=True)
    return {"success": True, "result": "Package Analysis Reset"}


# ───────────────────────── Planning / Execute ─────────────────────────
@app.post("/planner")
async def planner(request: Request):
    ap.planner(await body(request))
    return {"success": True}


@app.post("/execute")
async def execute(request: Request):
    payload = await body(request)
    ap.execute(payload)
    return payload


@app.post("/automate")
async def toggle_automate():
    return {"success": True, "automate": ap.toggle_automate()}


@app.get("/automate")
async def get_automate():
    return {"automate": ap.automate}


@app.get("/suggestions")
async def suggestions():
    s = ap.suggestions()
    return Response(status_code=204) if s is None else s


# ───────────────────────── Status tab: UI + proxies to the simulator ─────────────────────────
@app.get("/autopilot/ui", response_class=HTMLResponse)
async def ui():
    with open(UI_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


async def proxy(method, path, payload=None):
    try:
        status, text, ctype = await asyncio.to_thread(http_call, method, SIMULATOR_URL + path, payload)
        return Response(content=text, status_code=status, media_type=ctype.split(";")[0])
    except Exception as e:
        return JSONResponse({"success": False, "error": f"simulator unreachable: {e}"}, status_code=502)


@app.get("/line")
async def line():
    return await proxy("GET", "/line")


@app.post("/robot/speed")
async def robot_speed(request: Request):
    return await proxy("POST", "/robot/speed", await body(request))


@app.post("/load/speed")
async def load_speed(request: Request):
    return await proxy("POST", "/load/speed", await body(request))


@app.post("/reset")
async def reset_line():
    return await proxy("POST", "/reset")
