"""Lance le serveur : python -m meetrec.server  (variables : MEETREC_HOST, MEETREC_PORT, MEETREC_TOKEN, MEETREC_DATA_DIR)

Avec --worker, lance à la place le worker GPU (transcription seulement) : voir worker.py.
"""
from __future__ import annotations

import os
import sys


def main() -> int:
    import uvicorn

    host = os.environ.get("MEETREC_HOST", "0.0.0.0")
    if "--worker" in sys.argv:
        from .worker import create_worker

        uvicorn.run(create_worker(), host=host, port=int(os.environ.get("MEETREC_PORT", "8100")), log_level="info")
        return 0
    from .app import create_app

    uvicorn.run(create_app(), host=host, port=int(os.environ.get("MEETREC_PORT", "8000")), log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
