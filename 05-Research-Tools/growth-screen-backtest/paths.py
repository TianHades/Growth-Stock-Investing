"""Shared, environment-controlled locations for inputs and generated files.

GSI_DATA_DIR   input data root (default: ./data beside this module)
GSI_OUTPUT_DIR generated files root (default: GSI_DATA_DIR)

Relative environment values are resolved against the current working directory.
Nothing in this package needs a machine-specific absolute path.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _path_from_env(name, default):
    value = os.environ.get(name)
    return Path(value).expanduser() if value else Path(default)


DATA = _path_from_env("GSI_DATA_DIR", ROOT / "data")
OUTPUT = _path_from_env("GSI_OUTPUT_DIR", DATA)

CACHE = OUTPUT / "cache"
RESULTS = OUTPUT / "结果"
DAILY = OUTPUT / "daily"
FACTORS = OUTPUT / "factors"
REPORTS = OUTPUT / "reports"
