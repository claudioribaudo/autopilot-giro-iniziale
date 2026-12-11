import uvicorn

from arguments import args, unknown
from utils import get_port

if __name__ == "__main__":
    for name in ("simulator_url", "ml_url"):
        if not getattr(args, name):
            print(f"missing --{name}", flush=True)
            exit(1)
    port = get_port(args, unknown)
    print(f"autopilot listening on 0.0.0.0:{port}", flush=True)
    try:
        uvicorn.run("app:app", host="0.0.0.0", port=port)
    except Exception as e:
        print(f"fatal: {e}", flush=True)
        exit(1)
