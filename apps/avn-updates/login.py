"""Open a headed Chromium window on the Pi desktop so the user can log in to VK.

Holds the profile lock for the whole session so the collector cannot run.
"""
from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
os.environ.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
os.environ.setdefault("XDG_SESSION_TYPE", "wayland")

import config
from lock import ProfileBusy, profile_lock

MAX_SECONDS = 15 * 60


def main() -> int:
    from playwright.sync_api import sync_playwright

    try:
        with profile_lock(config.LOCK_PATH, "login"):
            config.PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    str(config.PROFILE_DIR),
                    executable_path=config.CHROMIUM,
                    headless=False,
                    no_viewport=True,
                    args=[
                        "--ozone-platform=wayland",
                        "--start-maximized",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                    ignore_default_args=["--enable-automation"],
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto("https://vk.ru/login", wait_until="domcontentloaded")
                print("Log in to VK, then close the browser window.", flush=True)
                deadline = time.time() + MAX_SECONDS
                while time.time() < deadline:
                    try:
                        if not ctx.pages:
                            break
                        ctx.pages[0].wait_for_timeout(1000)
                    except Exception:
                        break
                print("closing", flush=True)
                try:
                    ctx.close()
                except Exception:
                    pass
    except ProfileBusy:
        print("collector is running, try again in a minute", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
