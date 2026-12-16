"""Console entry point for the taas-mcp server (speaks MCP over stdio)."""

from __future__ import annotations

import logging
import sys

import anyio

from .config import ConfigError
from .server import run


def main() -> None:
    # stdout carries the MCP protocol; logs must go to stderr only.
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="taas-mcp %(levelname)s %(name)s: %(message)s",
    )
    try:
        anyio.run(run)
    except ConfigError as exc:
        print(f"taas-mcp: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(0)


if __name__ == "__main__":
    main()
