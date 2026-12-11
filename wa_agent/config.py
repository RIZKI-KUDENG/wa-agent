"""Baca config.toml (stdlib tomllib, Python 3.11+)."""
from __future__ import annotations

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

    @property
    def allowed(self) -> set[str]:
        return {g.casefold() for g in self.groups}


def _parse_hours(s: str | None) -> tuple[time | None, time | None]:
    if not s:
        return None, None
    a, b = s.split("-")
    return time.fromisoformat(a.strip()), time.fromisoformat(b.strip())


def load(path: str) -> Config:
    with open(path, "rb") as f:
        d = tomllib.load(f)
    b, s, c, fl = d.get("browser", {}), d.get("storage", {}), d.get("collector", {}), d.get("filter", {})
    start, end = _parse_hours(c.get("active_hours"))
    groups = [g.strip() for g in c.get("groups", []) if g.strip()]
    return Config(
        profile_dir=b.get("profile_dir", "/var/lib/wa-agent/profile"),
        headless=bool(b.get("headless", True)),
        user_agent=b.get("user_agent", ""),
        qr_path=b.get("qr_path", "/var/lib/wa-agent/qr.png"),
        db_path=s.get("db_path", "/var/lib/wa-agent/wa.db"),
        retention_days=int(s.get("retention_days", 14)),
        groups=groups,
        poll_minutes=float(c.get("poll_minutes", 15)),
        jitter_minutes=float(c.get("jitter_minutes", 6)),
        full_visit_hours=float(c.get("full_visit_hours", 6)),
        max_scroll_up=int(c.get("max_scroll_up", 15)),
        active_start=start,
        active_end=end,
        timezone=c.get("timezone", "Asia/Jakarta"),
        min_chars=int(fl.get("min_chars", 3)),
        dup_window_hours=int(fl.get("dup_window_hours", 24)),
        date_order=fl.get("date_order", "DMY"),
        extra_noise_words={w.lower() for w in fl.get("extra_noise_words", [])},
    )
