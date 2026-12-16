"""Image download helper."""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path


def download_image(url: str, dest: Path, timeout: float = 30) -> bool:
    if not url.lower().startswith(("http://", "https://")):
        return False
    part = dest.with_name(dest.name + ".part")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(part, dest)
        return True
    except Exception:
        try:
            part.unlink()
        except OSError:
            pass
        return False
