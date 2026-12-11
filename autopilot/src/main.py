import uvicorn

from arguments import args, unknown
from utils import get_port, resolve_service_url

if __name__ == "__main__":
    missing = False
    for param, port, what in (("simulator_url", "input-dataset-1", "nodered-simulator"),
                              ("ml_url", "input-dataset-2", "speed-prediction")):
        url, source = resolve_service_url(args, unknown, param, port)
        if url:
            print(f"{what} address {url} (from {source})", flush=True)
        else:
            print(f"no {what} address: wire the {what} output-dataset to {port} in the Designer, "
                  f"or set --{param}", flush=True)
            missing = True
    if missing:
        exit(1)
    port = get_port(args, unknown)
    print(f"autopilot listening on 0.0.0.0:{port}", flush=True)
    try:
        uvicorn.run("app:app", host="0.0.0.0", port=port)
    except Exception as e:
        print(f"fatal: {e}", flush=True)
        exit(1)
