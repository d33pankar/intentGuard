"""IntentGuard backend package."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("intentguard-api")
except PackageNotFoundError:  # pragma: no cover - only when not installed
    __version__ = "0.0.0"
