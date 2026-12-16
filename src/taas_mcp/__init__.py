"""taas-mcp: local MCP proxy over Tread's trading-data and order tools."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("taas-mcp")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0+unknown"
