"""
configuration_engine

Deterministic configuration management for home automation devices
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("configuration_engine")
except PackageNotFoundError:
    __version__ = "0+unknown"
