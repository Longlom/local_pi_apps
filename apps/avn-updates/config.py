"""Runtime configuration, read from the environment with defaults."""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def _data_dir() -> Path:
    raw = os.environ.get("DATA_DIR")
    if not raw:
        return APP_DIR / "data"
    p = Path(raw)
    return p if p.is_absolute() else APP_DIR / p


DATA_DIR = _data_dir()
DB_PATH = DATA_DIR / "avn.sqlite"
PROFILE_DIR = DATA_DIR / "profile"
LOCK_PATH = DATA_DIR / "profile.lock"
IMAGES_DIR = DATA_DIR / "images"

GROUP_URL = os.environ.get("GROUP_URL", "https://vk.ru/beingadik")
OWNER_ID = int(os.environ.get("OWNER_ID", "-192514672"))
CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
)
