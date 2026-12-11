import uvicorn

from arguments import args, unknown
from utils import get_port

if __name__ == "__main__":
    port = get_port(args, unknown)
    print(f"speed-prediction listening on 0.0.0.0:{port}", flush=True)
    try:
        uvicorn.run("app:app", host="0.0.0.0", port=port)
    except Exception as e:
        print(f"fatal: {e}", flush=True)
        exit(1)
