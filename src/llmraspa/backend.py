"""JSON entry point for the web frontend.

    python -m llmraspa.backend "<request>" [<base64-encoded state JSON>]

Prints exactly one JSON object on stdout; all logging goes to stderr.
"""

from __future__ import annotations

import base64
import json
import logging
import sys

from .config import Settings
from .workflow import WorkflowEngine


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")

    if not argv:
        print(json.dumps({"status": "failed", "message": "No input provided"}))
        return 1

    state = None
    if len(argv) > 1:
        try:
            state = json.loads(base64.b64decode(argv[1]).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            print(json.dumps({"status": "failed", "message": f"Could not decode state: {exc}"}))
            return 1

    try:
        result = WorkflowEngine(Settings.from_env()).run_api(argv[0], state=state)
    except Exception as exc:
        logging.exception("Backend request failed")
        print(json.dumps({"status": "failed", "message": str(exc)}))
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
