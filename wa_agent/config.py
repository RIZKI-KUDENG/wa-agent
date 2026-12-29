"""Baca config.toml (stdlib tomllib, Python 3.11+)."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import time


@dataclass
class Config:
    profile_dir: str
    headless: bool
    user_agent: str
    qr_path: str
    db_path: str
    retention_days: int
    groups: list[str]
    poll_minutes: float
    jitter_minutes: float
    full_visit_hours: float
    max_scroll_up: int
    active_start: time | None
    active_end: time | None
    timezone: str
    min_chars: int
    dup_window_hours: int
    date_order: str
    extra_noise_words: set[str] = field(default_factory=set)
    # Mode hampir realtime: cek badge di daftar chat tiap N detik (0 = mati).
    watch_seconds: float = 10
    min_visit_gap_seconds: float = 60
    # [send]
    send_enabled: bool = False
    send_max_per_day: int = 10
    send_min_gap_seconds: float = 60
    send_token_ttl_minutes: float = 10
    send_approved_ttl_minutes: float = 30
    send_max_chars: int = 2000
    # [mcp]
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765
    mcp_path: str = ""
    mcp_allowed_hosts: list[str] = field(default_factory=list)
    # [kb]
    kb_sheets: list[str] = field(default_factory=list)
    kb_refresh_hours: float = 6
    kb_service_account_file: str = ""
    kb_embedding_dir: str = ""
    kb_qa_groups: list[str] = field(default_factory=list)
    # [autoreply]
    autoreply_enabled: bool = False
    autoreply_senders: list[str] = field(default_factory=list)
    autoreply_mention: list[str] = field(default_factory=list)
    autoreply_groups: list[str] = field(default_factory=list)
    autoreply_max_age_minutes: float = 30
    autoreply_max_per_day: int = 30
    autoreply_mode: str = "template"  # template (tanpa AI) | claude (butuh ANTHROPIC_API_KEY)
    autoreply_model: str = "claude-opus-5-5"
    autoreply_effort: str = "medium"
    autoreply_top_k: int = 12
    # Penilaian relevansi kasus oleh Claude: auto (kalau ANTHROPIC_API_KEY ada) | claude | mati
    autoreply_rerank: str = "mati"  # mati (tanpa API) | auto | claude
    autoreply_min_cos: float = 0.55  # makna saja cukup jadi kandidat (embedding)
    autoreply_wajib_cos: float = 0.6  # >0: semua kasus wajib secocok ini (embedding)
    autoreply_kuat_cos: float = 0.7  # pembuka "yakin" kalau makna setinggi ini
    autoreply_rerank_effort: str = "low"
    autoreply_pakai_tebakan: bool = False  # kutip obrolan grup yang dijawab tanpa Balas
    # Kalau tidak ada kasus yang cocok: diam (tidak membalas) | balas ("belum menemukan...")
    autoreply_no_match: str = "diam"

    @property
    def allowed(self) -> set[str]:
        return {g.casefold() for g in self.groups}

    @property
    def qa_allowed(self) -> set[str]:
        """Grup tanya-jawab yang juga ada di allowlist."""
        return {g.casefold() for g in self.kb_qa_groups} & self.allowed


def _parse_hours(s: str | None) -> tuple[time | None, time | None]:
    if not s:
        return None, None
    a, b = s.split("-")
    return time.fromisoformat(a.strip()), time.fromisoformat(b.strip())


def load(path: str) -> Config:
    with open(path, "rb") as f:
        d = tomllib.load(f)
    b, s, c, fl = d.get("browser", {}), d.get("storage", {}), d.get("collector", {}), d.get("filter", {})
    se, m = d.get("send", {}), d.get("mcp", {})
    k, ar = d.get("kb", {}), d.get("autoreply", {})
    start, end = _parse_hours(c.get("active_hours"))
    base = os.path.dirname(os.path.abspath(path))

    def loc(v: str) -> str:
        # Path relatif dihitung dari folder config, bukan folder tempat perintah
        # dijalankan (MCP client menjalankan server dari folder lain).
        return v if os.path.isabs(v) else os.path.normpath(os.path.join(base, v))

    groups = [g.strip() for g in c.get("groups", []) if g.strip()]
    return Config(
        profile_dir=loc(b.get("profile_dir", "/var/lib/wa-agent/profile")),
        headless=bool(b.get("headless", True)),
        user_agent=b.get("user_agent", ""),
        qr_path=loc(b.get("qr_path", "/var/lib/wa-agent/qr.png")),
        db_path=loc(s.get("db_path", "/var/lib/wa-agent/wa.db")) if s.get("db_path") != ":memory:" else ":memory:",
        retention_days=int(s.get("retention_days", 14)),
        groups=groups,
        poll_minutes=float(c.get("poll_minutes", 15)),
        jitter_minutes=float(c.get("jitter_minutes", 6)),
        full_visit_hours=float(c.get("full_visit_hours", 6)),
        max_scroll_up=int(c.get("max_scroll_up", 15)),
        watch_seconds=float(c.get("watch_seconds", 10)),
        min_visit_gap_seconds=float(c.get("min_visit_gap_seconds", 60)),
        active_start=start,
        active_end=end,
        timezone=c.get("timezone", "Asia/Jakarta"),
        min_chars=int(fl.get("min_chars", 3)),
        dup_window_hours=int(fl.get("dup_window_hours", 24)),
        date_order=fl.get("date_order", "DMY"),
        extra_noise_words={w.lower() for w in fl.get("extra_noise_words", [])},
        send_enabled=bool(se.get("enabled", False)),
        send_max_per_day=int(se.get("max_per_day", 10)),
        send_min_gap_seconds=float(se.get("min_gap_seconds", 60)),
        send_token_ttl_minutes=float(se.get("token_ttl_minutes", 10)),
        send_approved_ttl_minutes=float(se.get("approved_ttl_minutes", 30)),
        send_max_chars=int(se.get("max_chars", 2000)),
        mcp_host=m.get("host", "127.0.0.1"),
        mcp_port=int(m.get("port", 8765)),
        mcp_path=m.get("path", ""),
        mcp_allowed_hosts=list(m.get("allowed_hosts", [])),
        kb_sheets=[x.strip() for x in k.get("sheets", []) if x.strip()],
        kb_refresh_hours=float(k.get("refresh_hours", 6)),
        kb_qa_groups=[x.strip() for x in k.get("qa_groups", []) if x.strip()],
        kb_embedding_dir=loc(k["embedding_dir"]) if k.get("embedding_dir") else "",
        kb_service_account_file=loc(k["service_account_file"]) if k.get("service_account_file") else "",
        autoreply_enabled=bool(ar.get("enabled", False)),
        autoreply_senders=[x for x in ar.get("senders", []) if x.strip()],
        autoreply_mention=[x for x in ar.get("mention", []) if x.strip()],
        autoreply_groups=[x for x in ar.get("groups", []) if x.strip()],
        autoreply_max_age_minutes=float(ar.get("max_age_minutes", 30)),
        autoreply_max_per_day=int(ar.get("max_per_day", 30)),
        autoreply_mode=ar.get("mode", "template"),
        autoreply_model=ar.get("model", "claude-opus-5-5"),
        autoreply_effort=ar.get("effort", "medium"),
        autoreply_top_k=int(ar.get("top_k", 12)),
        autoreply_rerank=ar.get("rerank", "mati"),
        autoreply_min_cos=float(ar.get("min_cos", 0.55)),
        autoreply_wajib_cos=float(ar.get("wajib_cos", 0.6)),
        autoreply_kuat_cos=float(ar.get("kuat_cos", 0.7)),
        autoreply_pakai_tebakan=bool(ar.get("pakai_tebakan", False)),
        autoreply_rerank_effort=ar.get("rerank_effort", "low"),
        autoreply_no_match=ar.get("no_match", "diam"),
    )
