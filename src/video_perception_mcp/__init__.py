"""video-perception-mcp: a local-first video perception layer for AI agents, served over MCP."""

from importlib.metadata import PackageNotFoundError, version

try:  # single source of truth: the version in pyproject.toml
    __version__ = version("video-perception-mcp")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0.0.0+unknown"
