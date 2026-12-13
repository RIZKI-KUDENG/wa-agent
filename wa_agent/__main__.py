"""CLI: python -m wa_agent -c config.toml {login,collect,doctor,purge,stats,kb-sync,kb-cari,jawab,mcp}"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, db, kb


def main() -> int:
    ap = argparse.ArgumentParser(prog="wa_agent", description="Pengumpul grup WA (baca saja)")
    ap.add_argument("-c", "--config", default="/etc/wa-agent/config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("login", help="tampilkan QR dan tautkan perangkat")
    lg.add_argument("--headed", action="store_true", help="tampilkan jendela browser (di desktop)")
    co = sub.add_parser("collect", help="jalankan pengumpul")
    co.add_argument("--max-hours", type=float, default=12, help="keluar setelah N jam (systemd restart)")
    co.add_argument("--sekali", action="store_true",
                    help="uji: kunjungi semua grup allowlist satu kali lalu keluar")
    dr = sub.add_parser("doctor", help="cek selector DOM (tanpa membuka chat, kecuali --buka)")
    dr.add_argument("--buka", metavar="GRUP", help="buka satu grup allowlist untuk cek selector pesan")
    sub.add_parser("purge", help="hapus pesan lebih tua dari retention_days")
    sub.add_parser("stats", help="jumlah pesan per grup dan yang dibuang")
    sub.add_parser("kb-sync", help="unduh dan indeks ulang sheet [kb] sekarang")
    ki = sub.add_parser("kb-impor", help="impor file .xlsx (unduhan manual) untuk satu sheet")
    ki.add_argument("sheet", help="link atau ID Google Sheets asal file")
    ki.add_argument("file")
    kc = sub.add_parser("kb-cari", help="uji pencarian basis pengetahuan")
    kc.add_argument("teks")
    kc.add_argument("-n", type=int, default=8)
    jw = sub.add_parser("jawab", help="uji jawaban autoreply (tidak mengirim apa pun)")
    jw.add_argument("teks")
    mc = sub.add_parser("mcp", help="jalankan MCP server (stdio, atau --http untuk custom connector)")
    mc.add_argument("--http", action="store_true", help="Streamable HTTP di [mcp] host:port")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = config.load(args.config)

    if args.cmd == "login":
        from .browser import login
        if args.headed:
            cfg.headless = False
        return 0 if asyncio.run(login(cfg)) else 1
    if args.cmd == "collect":
        from .collector import Collector
        return asyncio.run(Collector(cfg).run(args.max_hours, once=args.sekali))
    if args.cmd == "mcp":
        from .mcp_server import run
        return run(cfg, args.http)
    if args.cmd == "doctor":
        from .collector import doctor
        return asyncio.run(doctor(cfg, args.buka))

    conn = db.connect(cfg.db_path)
    now = datetime.now(ZoneInfo(cfg.timezone)).replace(tzinfo=None, microsecond=0)
    if args.cmd == "purge":
        print("dihapus:", db.purge(conn, cfg.retention_days, now))
    elif args.cmd == "stats":
        st = db.stats(conn)
        st["basis_pengetahuan"] = kb.stats(conn)
        print(json.dumps(st, indent=2, ensure_ascii=False))
    elif args.cmd == "kb-sync":
        if not cfg.kb_sheets:
            print("[kb] sheets kosong di config")
            return 3
        res = kb.sync(conn, cfg.kb_sheets, now, fetch=kb.fetcher(cfg.kb_service_account_file))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 1 if any(v.startswith("gagal") for v in res.values()) else 0
    elif args.cmd == "kb-impor":
        with open(args.file, "rb") as f:
            data = f.read()
        res = kb.sync(conn, [args.sheet], now, fetch=lambda sid: data)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "kb-cari":
        from . import embed
        for r in kb.search(conn, args.teks, args.n, emb=embed.get(cfg.kb_embedding_dir)):
            print(f"{r['tanggal']} cos={r['cos']:.2f} kata={r['cocok']}/{r['kata']} "
                  f"[{r['kategori']}] {r['permasalahan']}  ->  {r['tindak_lanjut']}")
    elif args.cmd == "jawab":
        from . import autoreply
        jawab = autoreply.answer(cfg, conn, autoreply.question_of(cfg, args.teks))
        print(jawab if jawab is not None else "(tidak ada kasus yang cocok; tidak dijawab)")
    return 0


def main_exit() -> None:
    sys.exit(main())


if __name__ == "__main__":
    main_exit()
