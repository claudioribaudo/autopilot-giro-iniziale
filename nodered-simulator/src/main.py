import uvicorn

from arguments import args, unknown
from utils import get_port, resolve_service_url

if __name__ == "__main__":
    url, source = resolve_service_url(args, unknown, "autopilot_url", "input-dataset")
    if not url:
        print("no autopilot address: wire the autopilot output-dataset to input-dataset in the Designer, "
              "or set --autopilot_url", flush=True)
        exit(1)
    print(f"autopilot address {url} (from {source})", flush=True)
    port = get_port(args, unknown)
    print(f"nodered-simulator listening on 0.0.0.0:{port}", flush=True)
    try:
        uvicorn.run("app:app", host="0.0.0.0", port=port)
    except Exception as e:
        print(f"fatal: {e}", flush=True)
        exit(1)
