"""Start the app: ``python run.py``.

Listens on GRAVEYARD_HOST (default 127.0.0.1, loopback only; the Docker image sets 0.0.0.0) and
GRAVEYARD_PORT (default 8000).
"""
import os

import uvicorn


def main() -> None:
    host = (os.environ.get("GRAVEYARD_HOST") or "").strip() or "127.0.0.1"
    uvicorn.run("app.main:app", host=host, port=int(os.environ.get("GRAVEYARD_PORT", "8000")))


if __name__ == "__main__":
    main()
