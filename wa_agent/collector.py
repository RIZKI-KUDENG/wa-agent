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
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Page

from . import autoreply, db, kb, outbox, qa
from .browser import WA_URL, first_match, open_context, wait_state
from .config import Config
from .filters import group_chat_id, identify, msg_uid, parse_pre_text

log = logging.getLogger("wa_agent")
EXIT_NEED_LOGIN = 2  # systemd: RestartPreventExitStatus=2 3
EXIT_BAD_CONFIG = 3
OUTBOX_TICK = 3  # detik antar cek antrean pesan keluar


def same_text(a: str, b: str) -> bool:
    """Bandingkan teks tanpa memedulikan spasi/baris baru dan variation selector emoji."""
    def k(t: str) -> str:
        return "".join((t or "").replace("\ufe0f", "").split())
    return k(a) == k(b)


class Collector:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.conn = db.connect(cfg.db_path)
        self.tz = ZoneInfo(cfg.timezone)
        self.visit_new: set[str] = set()  # id yang tersimpan selama kunjungan ini
        self.counts: dict[str, int] = {}
        self.stop = asyncio.Event()
        # Nama grup persis seperti di config, dicari lewat casefold.
        self.by_key = {g.casefold(): g for g in cfg.groups}
        self.used_search = False
        self.last_attempt: dict[str, float] = {}  # grup -> waktu monotonic kunjungan terakhir
        self.clock = time.monotonic
        self.outbox_done = 0  # jumlah pesan outbox yang sudah diproses (terkirim/gagal)
        self.pending_auto: list[autoreply.Trigger] = []  # tag yang perlu dijawab
        self.tasks: set[asyncio.Task] = set()  # tugas latar (autoreply, sinkron KB)
        self.kb_syncing = False

    def now(self) -> datetime:
        return datetime.now(self.tz).replace(tzinfo=None, microsecond=0)

    # Dipanggil dari halaman lewat window.__waAgentPush(batch).
    # chat_name di tiap pesan berasal dari setChat() yang hanya dipanggil
    # collector setelah header grup diverifikasi, jadi bisa dipercaya.
    def on_batch(self, batch: list[dict]) -> None:
        for raw in batch:
            self._store(raw)

    def _store(self, raw: dict) -> None:
        try:
            res = db.store(
                self.conn, raw, self.now(),
                allowed_chats=self.cfg.allowed,
                min_chars=self.cfg.min_chars,
                dup_window_hours=self.cfg.dup_window_hours,
                date_order=self.cfg.date_order,
                extra_noise=self.cfg.extra_noise_words,
                max_age_days=self.cfg.retention_days,
            )
        except Exception:  # satu pesan aneh tidak boleh mematikan loop
            log.exception("gagal menyimpan satu pesan")
            return
        self.counts[res] = self.counts.get(res, 0) + 1
        if res == "stored":
            pid = identify(raw)
            uid = msg_uid(pid, raw["data_id"])
            self.visit_new.add(uid)
            self._qa(raw, pid, uid)
            if self.cfg.autoreply_enabled:
                sent_at, sender = parse_pre_text(raw.get("pre_text"), self.cfg.date_order)
                if autoreply.is_trigger(
                        self.cfg, chat_name=raw.get("chat_name") or "", sender_name=sender,
                        from_me=pid.from_me, text=raw.get("text") or "", sent_at=sent_at,
                        now=self.now()):
                    log.info("autoreply: tag dari %s di %s", sender, raw.get("chat_name"))
                    self.pending_auto.append(
                        autoreply.Trigger(uid, raw["chat_name"], raw["text"],
                                          raw.get("quoted_text")))

    def _qa(self, raw: dict, pid, uid: str) -> None:
        """Grup tanya-jawab: reply -> pasangan pasti; gelembung lanjutan digabung;
        selain itu coba pasangan tebakan."""
        chat = raw.get("chat_name") or ""
        if chat.casefold() not in self.cfg.qa_allowed:
            return
        try:
            sent_at, sender = parse_pre_text(raw.get("pre_text"), self.cfg.date_order)
            kw = dict(msg_id=uid, chat_name=chat, sender_name=sender,
                      from_me=bool(pid.from_me), sent_at=sent_at, now=self.now())
            if raw.get("quoted_text"):
                res = qa.add(self.conn, chat_id=pid.chat_id, quoted_text=raw["quoted_text"],
                             quoted_author=raw.get("quoted_author"), answer_text=raw["text"], **kw)
            else:
                res = qa.extend(self.conn, **kw)
                if res is None:
                    res = qa.guess(self.conn, chat_id=pid.chat_id, **kw)
            if res in ("disimpan", "lanjutan"):
                log.info("tanya-jawab %s: %s", chat, res)
        except Exception:
            log.exception("gagal memasangkan tanya-jawab")

    # --- tugas latar: jawab tag dan sinkron basis pengetahuan ----------------
    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _answer(self, trig: autoreply.Trigger) -> None:
        try:
            await asyncio.to_thread(autoreply.handle, self.cfg, trig, self.now())
        except Exception:
            log.exception("autoreply gagal")

    async def _kb_sync(self) -> None:
        def work():
            conn = db.connect(self.cfg.db_path)
            try:
                return kb.sync(conn, self.cfg.kb_sheets, self.now(),
                               fetch=kb.fetcher(self.cfg.kb_service_account_file))
            finally:
                conn.close()
        try:
            log.info("basis pengetahuan: sinkron %d sheet", len(self.cfg.kb_sheets))
            log.info("basis pengetahuan: %s", await asyncio.to_thread(work))
        except Exception:
            log.exception("sinkron basis pengetahuan gagal")
        finally:
            self.kb_syncing = False

    def background(self) -> None:
        """Mulai jawaban untuk tag baru, dan sinkron KB kalau sudah waktunya."""
        while self.pending_auto:
            self._spawn(self._answer(self.pending_auto.pop(0)))
        if self.cfg.kb_sheets and self.cfg.kb_refresh_hours > 0 and not self.kb_syncing:
            last = kb.last_sync(self.conn)
            if last is None or self.now() - last >= timedelta(hours=self.cfg.kb_refresh_hours):
                self.kb_syncing = True
                self._spawn(self._kb_sync())

    async def wait_background(self, timeout: float = 180) -> None:
        if self.tasks:
            await asyncio.wait(set(self.tasks), timeout=timeout)

    def uids(self, ids: list[str], group: str) -> list[str]:
        """data-id yang terlihat di layar -> kunci msg_id di DB."""
        out = []
        for i in ids:
            pid = identify({"data_id": i, "chat_name": group, "is_group": True})
            if pid:
                out.append(msg_uid(pid, i))
        return out

    # --- outbox: kirim pesan yang sudah disetujui ---------------------------
    async def process_outbox(self, page: Page) -> None:
        if not self.cfg.send_enabled:
            return
        row = outbox.claim_next(
            self.conn, self.now(),
            approved_ttl_minutes=self.cfg.send_approved_ttl_minutes,
            min_gap_seconds=self.cfg.send_min_gap_seconds,
        )
        if row is None:
            return
        try:
            ok, err = await self.send_one(page, row)
        except Exception as e:  # status tetap final: tidak ada kirim ulang otomatis
            log.exception("outbox #%d: error saat mengirim", row["id"])
            ok, err = False, f"error: {type(e).__name__}"
        outbox.finish(self.conn, row["id"], ok, self.now(), err)
        self.outbox_done += 1
        log.info("outbox #%d: %s", row["id"], "terkirim" if ok else f"gagal ({err})")

    async def drain_outbox(self, page: Page, limit: int = 5) -> None:
        """Kirim pesan disetujui yang sudah boleh dikirim (jeda antar kirim tetap berlaku)."""
        db.beat(self.conn, self.now())  # MCP memakai ini untuk tahu collector hidup
        self.background()
        if not self.cfg.send_enabled:
            return
        for _ in range(limit):
            before = self.outbox_done
            try:
                await self.process_outbox(page)
            except Exception:
                log.exception("outbox gagal diproses")
                return
            if self.outbox_done == before:
                return

    async def send_one(self, page: Page, row) -> tuple[bool, str | None]:
        group = self.by_key.get(row["chat_name"].casefold())
        if not group:
            return False, "grup tidak ada di allowlist"
        text = row["text"]
        self.visit_new = set()
        try:
            # open_chat memverifikasi nama grup di header dan bahwa itu chat grup.
            if not await self.open_chat(page, group):
                return False, "grup tidak bisa dibuka atau bukan grup tujuan"
            await self.scan(page)
            box = await first_match(page, "composer")
            if not box or not await box.evaluate("el => window.__waAgent.inComposer(el)"):
                await page.keyboard.press("Escape")
                return False, "kolom tulis tidak ditemukan; cek selectors.py"
            if (await box.evaluate("el => window.__waAgent.textOf(el)")).strip():
                await page.keyboard.press("Escape")
                return False, "kolom tulis berisi draf lain; tidak dikirim"
            await box.click()
            if not await page.evaluate("window.__waAgent.focusInComposer()"):
                await page.keyboard.press("Escape")
                return False, "fokus keyboard bukan di kolom tulis"
            for i, line in enumerate(text.split("\n")):
                if i:
                    await page.keyboard.press("Shift+Enter")  # baris baru, bukan kirim
                if line:
                    await page.keyboard.insert_text(line)
                await self.pause(0.3, 0.8)
            typed = await box.evaluate("el => window.__waAgent.textOf(el)")
            if not same_text(typed, text):
                await page.keyboard.press("ControlOrMeta+A")
                await page.keyboard.press("Backspace")
                await page.keyboard.press("Escape")
                return False, "teks di kolom tulis tidak sama; dibatalkan"
            await self.pause(0.5, 1.5)
            await page.keyboard.press("Enter")
            for _ in range(20):
                await asyncio.sleep(1)
                last = await page.evaluate("window.__waAgent.lastOutgoingText()")
                if last and same_text(last, text):
                    break
            else:
                await self.close_chat(page)
                return False, "tidak terverifikasi; cek manual di HP (tidak dikirim ulang)"
            await self.close_chat(page)
            return True, None
        finally:
            await page.evaluate("window.__waAgent.setChat(null)")
            await self.clear_search(page)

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

    async def focus_search(self, page: Page) -> bool:
        """Fokus ke kotak cari, dengan pengaman supaya tidak pernah mengetik di kolom pesan."""
        box = await first_match(page, "search_box")
        if not box:
            log.warning("kotak cari tidak ditemukan; cek selectors.py")
            return False
        if not await box.evaluate("el => window.__waAgent.outsideChat(el)"):
            log.error("selector search_box menunjuk ke panel chat; dibatalkan, cek selectors.py")
            return False
        await box.click()
        if not await page.evaluate("window.__waAgent.focusOutsideChat()"):
            log.error("fokus keyboard ada di panel chat; batal mengetik")
            await page.keyboard.press("Escape")
            return False
        return True

    async def clear_search(self, page: Page) -> None:
        if not self.used_search:
            return
        self.used_search = False
        if await self.focus_search(page):
            await page.keyboard.press("ControlOrMeta+A")
            await page.keyboard.press("Backspace")
            await page.keyboard.press("Escape")

    async def close_chat(self, page: Page) -> None:
        await page.evaluate("window.__waAgent.setChat(null)")
        await page.keyboard.press("Escape")

    async def open_chat(self, page: Page, name: str) -> bool:
        """Buka grup, verifikasi header, lalu izinkan observer merekam (setChat)."""
        await page.evaluate("window.__waAgent.setChat(null)")
        title_sel = f"#pane-side span[title={json.dumps(name)}]"
        loc = page.locator(title_sel).first
        if not await loc.count():
            # Grup tidak terlihat di daftar: pakai kotak cari (hanya mencari, tidak mengirim).
            if not await self.focus_search(page):
                return False
            self.used_search = True
            await page.keyboard.type(name, delay=random.randint(60, 140))
            await self.pause(1.5, 3)
            loc = page.locator(title_sel).first
            if not await loc.count():
                await page.keyboard.press("Escape")
                log.warning("grup tidak ditemukan: %s", name)
                return False
        await loc.click()
        await self.pause(2, 4)
        titles = await page.evaluate("window.__waAgent.headerTitles()")
        if name.casefold() not in {t.casefold() for t in titles}:
            log.warning("chat yang terbuka bukan %s; ditutup", name)
            await page.keyboard.press("Escape")
            return False
        if not await page.evaluate("window.__waAgent.isGroupChat()"):
            log.warning("%s bukan chat grup; ditutup dan tidak direkam", name)
            await page.keyboard.press("Escape")
            return False
        await page.evaluate("name => window.__waAgent.setChat(name)", name)
        db.set_chat_group(self.conn, group_chat_id(name), name)
        return True

    async def scan(self, page: Page) -> list[str]:
        return await page.evaluate("window.__waAgent.scanVisible()")

    async def read_open_chat(self, page: Page, group: str) -> None:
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
            ids = self.uids(await self.scan(page), group)
            if db.known_ids(self.conn, ids) - self.visit_new:
                break
            at_top = await page.evaluate("window.__waAgent.scroll(-1)")
            await self.pause(1.2, 2.5)
            if at_top:
                break

    async def visit(self, page: Page, group: str) -> None:
        self.last_attempt[group] = self.clock()
        self.visit_new = set()
        try:
            if not await self.open_chat(page, group):
                return
            await self.read_open_chat(page, group)
            db.mark_visited(self.conn, group, self.now())
            await self.close_chat(page)
        finally:
            await page.evaluate("window.__waAgent.setChat(null)")
            await self.clear_search(page)
        log.info("grup dikunjungi: %s, pesan baru tersimpan: %d", group, len(self.visit_new))

    async def watch_badges(self, page: Page) -> None:
        """Mode hampir realtime: buka grup allowlist yang baru punya badge belum dibaca."""
        unread = {t.casefold() for t in await page.evaluate("window.__waAgent.unreadChats()")}
        for g in self.cfg.groups:
            if self.stop.is_set():
                return
            if g.casefold() not in unread:
                continue
            if self.clock() - self.last_attempt.get(g, float("-inf")) < self.cfg.min_visit_gap_seconds:
                continue
            log.info("badge baru di %s", g)
            await self.pause(2, 8)  # jangan langsung, biar tidak terlalu mekanis
            await self.visit(page, g)

    async def cycle(self, page: Page, force: bool = False) -> None:
        unread = {t.casefold() for t in await page.evaluate("window.__waAgent.unreadChats()")}
        badge = [g for g in self.cfg.groups if g.casefold() in unread]
        due = [g for g in self.cfg.groups if self.due_full_visit(g)]
        targets = list(self.cfg.groups) if force else sorted(set(badge) | set(due))
        log.info("putaran: %d grup ber-badge, %d jatuh tempo kunjungan, %d dikunjungi%s",
                 len(badge), len(due), len(targets), " (paksa)" if force else "")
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

    async def run(self, max_runtime_hours: float = 12, once: bool = False) -> int:
        if not self.cfg.groups:
            log.error("collector.groups kosong. Isi allowlist grup dulu di config.")
            return EXIT_BAD_CONFIG
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop.set)
        deadline = loop.time() + max_runtime_hours * 3600
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            ctx, page = await open_context(p, self.cfg)
            await ctx.expose_function("__waAgentPush", self.on_batch)
            await page.goto(WA_URL, wait_until="domcontentloaded")
            state = await wait_state(page, 120)
            if state != "logged_in":
                log.error("belum login (status: %s). Jalankan: python -m wa_agent login", state)
                await ctx.close()
                return EXIT_NEED_LOGIN
            await self.pause(6, 10)  # biarkan WA selesai sinkron
            await page.evaluate("window.__waAgent.start()")
            log.info("collector jalan, %d grup di allowlist", len(self.cfg.groups))
            while not self.stop.is_set() and loop.time() < deadline:
                if await wait_state(page, 30) == "qr":
                    log.error("sesi WA terputus (QR muncul). Perlu login ulang.")
                    await ctx.close()
                    return EXIT_NEED_LOGIN
                # Pesan yang sudah disetujui didahulukan sebelum membaca grup.
                await self.drain_outbox(page)
                if once:
                    # Mode uji: kirim outbox, kunjungi semua grup allowlist sekali, lalu keluar.
                    await self.cycle(page, force=True)
                    self.background()
                    await self.wait_background()
                    await self.drain_outbox(page)
                    break
                if self.in_active_hours():
                    try:
                        await self.cycle(page)
                    except Exception:
                        log.exception("putaran gagal; lanjut putaran berikutnya")
                else:
                    log.info("di luar jam aktif; menunggu")
                wait = (self.cfg.poll_minutes + random.uniform(0, self.cfg.jitter_minutes)) * 60
                until = loop.time() + wait
                # Sambil menunggu putaran berikutnya: cek outbox tiap OUTBOX_TICK
                # detik (query DB, murah), dan kalau mode hampir realtime aktif,
                # cek badge tiap watch_seconds.
                watch = self.cfg.watch_seconds
                next_watch = loop.time()
                while not self.stop.is_set() and loop.time() < until:
                    await self.drain_outbox(page)
                    if watch > 0 and loop.time() >= next_watch and self.in_active_hours():
                        next_watch = loop.time() + watch
                        try:
                            await self.watch_badges(page)
                        except Exception:
                            log.exception("cek badge gagal")
                    try:
                        await asyncio.wait_for(
                            self.stop.wait(),
                            timeout=max(0.1, min(OUTBOX_TICK, until - loop.time())))
                    except asyncio.TimeoutError:
                        pass
            await ctx.close()
        # Keluar normal: systemd (Restart=always) menyalakan ulang dengan browser segar.
        return 0


async def doctor(cfg: Config, buka: str | None = None) -> int:
    """Cek selector. Tanpa --buka tidak ada chat yang dibuka.

    Dengan --buka "Nama Grup" (harus di allowlist), grup itu dibuka untuk
    mengecek selector pesan. Isi pesan tidak dicetak, hanya panjangnya.
    """
    from playwright.async_api import async_playwright

    if buka and buka.casefold() not in cfg.allowed:
        print(f"'{buka}' tidak ada di collector.groups; --buka hanya untuk grup allowlist")
        return 3

    def print_report(report: dict, keys: set[str] | None = None) -> None:
        for key, rows in report.items():
            if keys and key not in keys:
                continue
            for sel, n in rows:
                print(f"{'OK ' if n else '-- '} {key:15} {n:4}  {sel}")

    async with async_playwright() as p:
        ctx, page = await open_context(p, cfg)
        await page.goto(WA_URL, wait_until="domcontentloaded")
        state = await wait_state(page, 120)
        print("status:", state)
        await asyncio.sleep(5)
        print_report(await page.evaluate("window.__waAgent.selectorReport()"))
        if state == "logged_in":
            unread = await page.evaluate("window.__waAgent.unreadChats()")
            print("chat dengan badge belum dibaca:", len(unread))
            unread_set = {t.casefold() for t in unread}
            print("grup allowlist yang terlihat di daftar chat (dan ada badge belum dibaca?):")
            for g in cfg.groups:
                n = await page.locator(f"#pane-side span[title={json.dumps(g)}]").count()
                b = "badge" if g.casefold() in unread_set else "-"
                print(f"  {'ya   ' if n else 'tidak'} {b:5} {g}")
            print("\nkandidat kotak cari / input di luar panel chat:")
            for c in await page.evaluate("window.__waAgent.inputCandidates()"):
                print("  ", json.dumps(c, ensure_ascii=False))
        if state == "logged_in" and buka:
            col = Collector(cfg)
            group = next(g for g in cfg.groups if g.casefold() == buka.casefold())
            print(f"\nmembuka grup: {group}")
            opened = await col.open_chat(page, group)
            print("terbuka:", opened, "| teks header:",
                  await page.evaluate("window.__waAgent.headerTitles()"))
            await asyncio.sleep(3)
            print_report(await page.evaluate("window.__waAgent.selectorReport()"),
                         {"main", "main_title", "group_header", "message", "copyable", "text",
                          "media", "composer", "quoted", "quoted_text"})
            print("chat grup terdeteksi:", await page.evaluate("window.__waAgent.isGroupChat()"))
            # Chat bisa terbuka di posisi lama: turun ke pesan paling baru dulu.
            for _ in range(15):
                if await page.evaluate("window.__waAgent.scroll(1)"):
                    break
                await asyncio.sleep(1)
            await asyncio.sleep(2)
            print("\ndata-testid di dalam pesan (jumlah):")
            print("  ", json.dumps(await page.evaluate("window.__waAgent.testidSummary()"),
                                   ensure_ascii=False))
            sample = await page.evaluate("window.__waAgent.messageSample(30)")
            print("\ncontoh 5 pesan terakhir (isi tidak dicetak):")
            for m in [dict(x) for x in sample[-5:]]:
                m.pop("data_id", None)
                sent, sender = parse_pre_text(m.get("pre_text"), cfg.date_order)
                m["terbaca_sent_at"], m["terbaca_pengirim"] = sent, sender
                print("  ", json.dumps(m, ensure_ascii=False))
            # Kerangka pesan yang paling berguna: pesan terbaru dari saya, dan
            # pesan terbaru tanpa pembungkus teks lama dan tanpa media.
            picks = {}
            for m in reversed(sample):
                if "saya" not in picks and m.get("dari_saya"):
                    picks["saya"] = m["data_id"]
                if "teks_baru" not in picks and not m["ada_copyable"] and not m["ada_media"]:
                    picks["teks_baru"] = m["data_id"]
                if "balasan" not in picks and m.get("ada_kutipan"):
                    picks["balasan"] = m["data_id"]
            n_quote = sum(1 for m in sample if m.get("ada_kutipan"))
            print(f"\npesan yang membalas (ada kutipan): {n_quote} dari {len(sample)}"
                  + ("" if n_quote else "  <- kalau grup ini punya balasan, cek selector 'quoted'"))
            for label, mid in picks.items():
                print(f"\nkerangka HTML pesan terbaru ({label}), teks diganti panjangnya:")
                for line in (await page.evaluate("id => window.__waAgent.messageSkeleton(id)", mid))[:70]:
                    print("  ", line)
            print("\nstruktur DOM (untuk mencari id grup dan penanda pesan saya):")
            print(json.dumps(await page.evaluate("window.__waAgent.domProbe()"),
                             ensure_ascii=False, indent=1))
            if opened:
                await col.close_chat(page)
            await col.clear_search(page)
            col.conn.close()
        await ctx.close()
        return 0
