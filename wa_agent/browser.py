"""Buka WA Web di Chromium headless dengan profil permanen, dan alur login QR."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page

from .config import Config
from .selectors import SELECTORS

WA_URL = "https://web.whatsapp.com/"
OBSERVER_JS = Path(__file__).with_name("observer.js")
log = logging.getLogger("wa_agent")


async def open_context(p, cfg: Config) -> tuple[BrowserContext, Page]:
    os.makedirs(cfg.profile_dir, mode=0o700, exist_ok=True)
    ctx = await p.chromium.launch_persistent_context(
        cfg.profile_dir,
        headless=cfg.headless,  # headless=True memakai chromium-headless-shell
        user_agent=cfg.user_agent or None,
        viewport={"width": 1280, "height": 900},
        locale="id-ID",
        timezone_id=cfg.timezone,
        args=["--disable-dev-shm-usage"],
    )
    # Matikan suara/notifikasi; agen tidak butuh izin apa pun.
    await ctx.clear_permissions()
    await ctx.add_init_script(f"window.__waAgentSelectors = {json.dumps(SELECTORS)};")
    await ctx.add_init_script(path=str(OBSERVER_JS))
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    return ctx, page


async def first_match(page: Page, key: str):
    for sel in SELECTORS[key]:
        loc = page.locator(sel).first
        if await loc.count():
            return loc
    return None


async def wait_state(page: Page, timeout_s: float = 90) -> str:
    """Tunggu sampai halaman jelas: 'logged_in', 'qr', atau 'timeout'."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while loop.time() < end:
        if await first_match(page, "logged_in"):
            return "logged_in"
        if await first_match(page, "qr_canvas"):
            return "qr"
        await asyncio.sleep(1)
    return "timeout"


def _print_ascii_qr(data: str) -> None:
    try:
        import qrcode  # opsional
    except ImportError:
        return
    qr = qrcode.QRCode(border=1)
    qr.add_data(data)
    qr.print_ascii(invert=True)


async def login(cfg: Config, timeout_s: float = 300) -> bool:
    """Tampilkan QR (PNG + ASCII bila bisa) sampai HP menautkan perangkat."""
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        ctx, page = await open_context(p, cfg)
        await page.goto(WA_URL, wait_until="domcontentloaded")
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout_s
        last_ref = None
        while loop.time() < end:
            state = await wait_state(page, 30)
            if state == "logged_in":
                print("Sudah login. Menunggu sinkronisasi awal 30 detik...")
                if os.path.exists(cfg.qr_path):
                    os.remove(cfg.qr_path)
                await asyncio.sleep(30)
                await ctx.close()
                return True
            if state == "qr":
                canvas = await first_match(page, "qr_canvas")
                ref_el = await first_match(page, "qr_ref")
                ref = await ref_el.get_attribute("data-ref") if ref_el else None
                # QR berganti tiap ~20 detik. Tanpa data-ref, PNG ditimpa tiap putaran.
                if ref is None or ref != last_ref:
                    os.makedirs(os.path.dirname(cfg.qr_path), exist_ok=True)
                    await canvas.screenshot(path=cfg.qr_path)
                    os.chmod(cfg.qr_path, 0o600)
                    if ref is not None or last_ref is None:
                        print(f"\nQR disimpan di {cfg.qr_path}")
                        print("HP: WhatsApp > Perangkat tertaut > Tautkan perangkat, lalu pindai.")
                    if ref:
                        _print_ascii_qr(ref)
                    last_ref = ref or "png"
            await asyncio.sleep(3)
        print("Waktu habis, belum login. Jalankan ulang perintah login.")
        await ctx.close()
        return False
