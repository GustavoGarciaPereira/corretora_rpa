from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse


def is_allianz_login_url(url: str) -> bool:
    parsed = urlparse(url)
    path = parsed.path.lower()
    return "/idp/" in path or "/login" in path or "/public/home" in path


async def _visible(page: Any, selector: str) -> bool:
    locator = page.locator(selector)
    return bool(await locator.count()) and await locator.first.is_visible()


async def has_login_form(page: Any) -> bool:
    return await _visible(page, "input[name='username']") and await _visible(
        page, "input[name='password']"
    )


async def has_legacy_table(page: Any) -> bool:
    targets = [page, *page.frames]
    for target in targets:
        try:
            table = target.locator("table#tableResult")
            if await table.count() and await table.first.is_visible():
                return True
        except Exception:  # noqa: BLE001 - frame pode estar fechando
            continue
    return False


async def wait_for_legacy_table(page: Any, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if await has_legacy_table(page):
            return True
        await page.wait_for_timeout(500)
    return False


__all__ = [
    "has_legacy_table",
    "has_login_form",
    "is_allianz_login_url",
    "wait_for_legacy_table",
]
