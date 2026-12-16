"""Launch the local MCP transport. Reserve a dedicated descriptor for protocol replies."""

import os
import sys
from pathlib import Path


def main():
    sys.stdout.flush()
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from apps.integrations.grok_mcp.server import serve

        serve(sys.stdin.buffer, protocol)


if __name__ == "__main__":
    main()
