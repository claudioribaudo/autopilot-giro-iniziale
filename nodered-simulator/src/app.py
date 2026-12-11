import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from arguments import args, unknown
from line import Line
from utils import Notifier, StripAlidaPrefix, num, parse_float, resolve_service_url

AUTOPILOT_URL, AUTOPILOT_URL_SOURCE = resolve_service_url(args, unknown, "autopilot_url", "input-dataset")
notifier = Notifier(AUTOPILOT_URL, "autopilot")
line = Line(
    initial_config={
        "load_speed": num(args.load_speed),
        "pallet_speed": num(args.pallet_speed),
        "robot_speed": num(args.robot_speed),
        "max_queue_size": num(args.max_queue_size),
        "ready_packages": num(args.ready_packages),
    },
    initial_ready_pallets=num(args.ready_pallets),
    notifier=notifier,
)


# ───────────────────────── timers (Node-RED inject / self-timer nodes) ─────────────────────────
def _safe(fn, name):
    try:
        return fn()
    except Exception as e:  # a failing cycle must never stop the line
        print(f"{name} cycle error: {e}", flush=True)


async def self_timer(name, speed_fn, logic_fn):
    """Load / Robot / Pallet self-timers: wait 60/speed seconds, run the machine logic, repeat."""
    await asyncio.sleep(1)  # 'Start ... Timer (once)' inject, onceDelay 1s
    while True:
        await asyncio.sleep(round(60000 / speed_fn()) / 1000)
        _safe(logic_fn, name)


async def ticker(name, seconds, logic_fn):
    """Fixed-rate inject nodes (camera/smartwatch/labeler 5s, watchdog 3s, summary 10s)."""
    while True:
        await asyncio.sleep(seconds)
        _safe(logic_fn, name)


def watchdog():
    events = line.watchdog()
    if events:
        print(f"auto-unlock: {events}", flush=True)


def summary():
    s = line.status()
    print(f"summary good={s['summary']['n_good']} scrap={s['summary']['n_scrap']} yield={s['summary']['yield_pct']}% "
          f"robot={s['rates']['robot_speed']} load={s['rates']['load_speed']} pallet={line.cfg.get('pallet_speed')} "
          f"queues={s['queues']} robot_status={s['machines']['Robot']['status']}", flush=True)


def cycle_pallet_speed():
    print(f"pallet speed disturbance -> {line.random_pallet_speed()}", flush=True)


@asynccontextmanager
async def lifespan(_app):
    tasks = [
        asyncio.create_task(self_timer("load", line.load_speed, line.load_package)),
        asyncio.create_task(self_timer("robot", line.robot_speed, line.robot)),
        asyncio.create_task(self_timer("pallet", line.pallet_speed, line.load_pallets)),
        asyncio.create_task(ticker("watchdog", 3, watchdog)),
        asyncio.create_task(ticker("camera", 5, line.camera)),
        asyncio.create_task(ticker("smartwatch", 5, line.smartwatch)),
        asyncio.create_task(ticker("labeler", 5, line.labeler)),
        asyncio.create_task(ticker("summary", 10, summary)),
    ]
    if args.pallet_speed_cycle_seconds and args.pallet_speed_cycle_seconds > 0:
        tasks.append(asyncio.create_task(ticker("pallet-cycle", args.pallet_speed_cycle_seconds, cycle_pallet_speed)))
    print(f"line started, config={line.cfg}, autopilot={AUTOPILOT_URL} (from {AUTOPILOT_URL_SOURCE})", flush=True)
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="nodered-simulator", description="Packaging line simulator (port of the Node-RED demo)",
              lifespan=lifespan)
app.add_middleware(StripAlidaPrefix)  # accept https://<alida-host>/<uuid>/... paths


async def body(request: Request):
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def speed_or_400(data):
    speed = parse_float(data.get("speed"))
    if speed is None or speed < 1 or speed > 20:
        return None, JSONResponse({"success": False, "error": "speed must be 1-20"}, status_code=400)
    return speed, None


# ───────────────────────── REST API (Interaction Section + Status tab) ─────────────────────────
@app.get("/status")
async def get_status():
    return line.status()


@app.get("/line")
async def get_line():
    return line.line()


@app.post("/config")
async def post_config(request: Request):
    return line.update_config(await body(request))


@app.post("/robot/speed")
async def post_robot_speed(request: Request):
    speed, err = speed_or_400(await body(request))
    return err or line.set_robot_speed(speed)


@app.post("/robot/speed/low")
async def post_robot_speed_low():
    return line.set_robot_speed(2, preset="LOW (high quality)")


@app.post("/robot/speed/high")
async def post_robot_speed_high():
    return line.set_robot_speed(18, preset="HIGH (low quality)")


@app.post("/load/speed")
async def post_load_speed(request: Request):
    speed, err = speed_or_400(await body(request))
    return err or line.set_load_speed(speed)


@app.post("/pallet/speed")
async def post_pallet_speed(request: Request):
    speed, err = speed_or_400(await body(request))
    return err or line.set_pallet_speed(speed)


@app.post("/unlock/{machine}")
async def post_unlock(machine: str):
    unlocked, payload = line.unlock(machine)
    return payload if unlocked is not None else JSONResponse(payload, status_code=400)


def amount(data, default):
    try:
        return int(float(data.get("amount"))) or default
    except (TypeError, ValueError):
        return default


@app.post("/pallets/refill")
async def post_pallets_refill(request: Request):
    return line.refill_pallets(amount(await body(request), 5))


@app.post("/packages/refill")
async def post_packages_refill(request: Request):
    return line.refill_packages(amount(await body(request), 200))


@app.post("/reset")
async def post_reset():
    return line.reset()
