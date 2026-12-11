"""Loop pengumpul: buka grup di allowlist yang ada pesan baru, rekam, tutup.

Tidak ada kode yang mengetik di kolom pesan atau mengirim apa pun. Interaksi
yang dilakukan hanya: klik baris chat / kotak cari, scroll, dan tombol Escape.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import signal
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from playwright.async_api import Page, async_playwright

from . import db
from .browser import WA_URL, first_match, open_context, wait_state
from .config import Config

log = logging.getLogger("wa_agent")
EXIT_NEED_LOGIN = 2  # systemd: RestartPreventExitStatus=2


class Collector:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.conn = db.connect(cfg.db_path)
        self.tz = ZoneInfo(cfg.timezone)
        self.visit_new: set[str] = set()  # id yang tersimpan selama kunjungan ini
        self.counts: dict[str, int] = {}
        self.stop = asyncio.Event()

    def now(self) -> datetime:
        return datetime.now(self.tz).replace(tzinfo=None, microsecond=0)

    # Dipanggil dari halaman lewat window.__waAgentPush(batch).
    def on_batch(self, batch: list[dict]) -> None:
        now = self.now()
        for raw in batch:
            try:
                res = db.store(
                    self.conn, raw, now,
                    allowed_chats=self.cfg.allowed,
                    min_chars=self.cfg.min_chars,
                    dup_window_hours=self.cfg.dup_window_hours,
                    date_order=self.cfg.date_order,
                    extra_noise=self.cfg.extra_noise_words,
                    max_age_days=self.cfg.retention_days,
                )
            except Exception:  # satu pesan aneh tidak boleh mematikan loop
                log.exception("gagal menyimpan satu pesan")
                continue
            self.counts[res] = self.counts.get(res, 0) + 1
            if res == "stored":
                self.visit_new.add(raw["data_id"])

    def in_active_hours(self) -> bool:
        a, b = self.cfg.active_start, self.cfg.active_end
        if not a or not b:
            return True
        t = self.now().time()
        return a <= t <= b if a <= b else (t >= a or t <= b)

    def due_full_visit(self, group: str) -> bool:
        last = db.last_visit(self.conn, group)
        return last is None or self.now() - last >= timedelta(hours=self.cfg.full_visit_hours)

    async def pause(self, lo: float, hi: float) -> None:
        await asyncio.sleep(random.uniform(lo, hi))

    async def open_chat(self, page: Page, name: str) -> bool:
        title_sel = f"#pane-side span[title={json.dumps(name)}]"
        loc = page.locator(title_sel).first
        if not await loc.count():
            # Grup tidak terlihat di daftar: pakai kotak cari (hanya mencari, tidak mengirim).
            box = await first_match(page, "search_box")
            if not box:
                log.warning("kotak cari tidak ditemukan; cek selectors.py")
                return False
            await box.click()
            await page.keyboard.type(name, delay=random.randint(60, 140))
            await self.pause(1.5, 3)
            loc = page.locator(title_sel).first
            if not await loc.count():
                await page.keyboard.press("Escape")
                log.warning("grup tidak ditemukan: %s", name)
                return False
        await loc.click()
        await self.pause(2, 4)
        current = await page.evaluate("window.__waAgent.currentChat()")
        return bool(current) and current.casefold() == name.casefold()

    async def scan(self, page: Page) -> list[str]:
        return await page.evaluate("window.__waAgent.scanVisible()")

    async def read_open_chat(self, page: Page) -> None:
        await self.scan(page)
        # WA bisa membuka chat di posisi "pesan belum dibaca" pertama: turun dulu.
        for _ in range(10):
            at_bottom = await page.evaluate("window.__waAgent.scroll(1)")
            await self.pause(0.8, 1.6)
            await self.scan(page)
            if at_bottom:
                break
        # Lalu naik sampai bertemu pesan yang sudah tersimpan sebelum kunjungan ini.
        for _ in range(self.cfg.max_scroll_up):
            ids = await self.scan(page)
            if db.known_ids(self.conn, ids) - self.visit_new:
                break
            at_top = await page.evaluate("window.__waAgent.scroll(-1)")
            await self.pause(1.2, 2.5)
            if at_top:
                break

    async def visit(self, page: Page, group: str) -> None:
        self.visit_new = set()
        if not await self.open_chat(page, group):
            return
        await self.read_open_chat(page)
        db.mark_visited(self.conn, group, self.now())
        await page.keyboard.press("Escape")  # tutup chat
        log.info("grup dikunjungi: %s, pesan baru tersimpan: %d", group, len(self.visit_new))

    async def cycle(self, page: Page) -> None:
        unread = {t.casefold() for t in await page.evaluate("window.__waAgent.unreadChats()")}
        targets = [g for g in self.cfg.groups if g.casefold() in unread or self.due_full_visit(g)]
        random.shuffle(targets)
        for g in targets:
            if self.stop.is_set():
                return
            await self.visit(page, g)
            await self.pause(3, 9)
        removed = db.purge(self.conn, self.cfg.retention_days, self.now())
        if removed:
            log.info("retensi: %d pesan lama dihapus", removed)
        log.info("ringkas hitungan sejak start: %s", self.counts)

    async def run(self, max_runtime_hours: float = 12) -> int:
        if not self.cfg.groups:
            log.error("collector.groups kosong. Isi allowlist grup dulu di config.")
            return 1
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop.set)
        deadline = loop.time() + max_runtime_hours * 3600
        async with async_playwright() as p:
            ctx, page = await open_context(p, self.cfg)
            await ctx.expose_function("__waAgentPush", self.on_batch)
            await page.goto(WA_URL, wait_until="domcontentloaded")
            state = await wait_state(page, 120)
            if state != "logged_in":
                log.error("belum login (status: %s). Jalankan: python -m wa_agent login", state)
                await ctx.close()
                return EXIT_NEED_LOGIN
            await self.pause(10, 20)  # biarkan WA selesai sinkron
            await page.evaluate("window.__waAgent.start()")
            log.info("collector jalan, %d grup di allowlist", len(self.cfg.groups))
            while not self.stop.is_set() and loop.time() < deadline:
                if await wait_state(page, 30) == "qr":
                    log.error("sesi WA terputus (QR muncul). Perlu login ulang.")
                    await ctx.close()
                    return EXIT_NEED_LOGIN
                if self.in_active_hours():
                    try:
                        await self.cycle(page)
                    except Exception:
                        log.exception("putaran gagal; lanjut putaran berikutnya")
                wait = (self.cfg.poll_minutes + random.uniform(0, self.cfg.jitter_minutes)) * 60
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass
            await ctx.close()
        # Keluar normal: systemd (Restart=always) menyalakan ulang dengan browser segar.
        return 0


async def doctor(cfg: Config) -> int:
    """Cek selector tanpa membuka chat apa pun."""
    async with async_playwright() as p:
        ctx, page = await open_context(p, cfg)
        await page.goto(WA_URL, wait_until="domcontentloaded")
        state = await wait_state(page, 120)
        print("status:", state)
        await asyncio.sleep(5)
        report = await page.evaluate("window.__waAgent.selectorReport()")
        for key, rows in report.items():
            for sel, n in rows:
                print(f"{'OK ' if n else '-- '} {key:15} {n:4}  {sel}")
        if state == "logged_in":
            unread = await page.evaluate("window.__waAgent.unreadChats()")
            print("chat dengan badge belum dibaca:", len(unread))
            print("grup allowlist yang terlihat di daftar chat:")
            for g in cfg.groups:
                n = await page.locator(f"#pane-side span[title={json.dumps(g)}]").count()
                print(f"  {'ya   ' if n else 'tidak'} {g}")
        await ctx.close()
        return 0
