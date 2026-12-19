#!/usr/bin/env python3
"""Minimalist floating usage card for Rex (macOS + remote Linux hosts).

Quotas (consumed % for 5h & Total):
  - Codex       (local ~/.codex/sessions rate_limits)
  - Antigravity (agy usage --json)

Keys inside card:
  r       force refresh all sources (progressive streaming redraw)
  j / k   scroll if needed (also arrows)
  q / Esc / Enter close card
"""
from __future__ import annotations

import json
import math
import os
import re
import select
import sys
import termios
import time
import tty
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Repository on the Mac, flat bin/ deployment on remote hosts.
_here = Path(__file__).resolve().parent
_tools = _here / "tools" if (_here / "tools").is_dir() else _here.parent / "tools"
sys.path[:0] = [str(_here), str(_tools)]
import rex_core
import rex_meter
import rex_usage_providers as providers

BJT = timezone(timedelta(hours=8))

HOME = os.path.expanduser("~")
CACHE_DIR = os.path.join(HOME, ".cache")
CACHE_FILE = os.path.join(CACHE_DIR, "rex-usage-card.json")
LOCK_FILE = os.path.join(CACHE_DIR, "rex-usage-card.lock")
ALERT_FILE = os.path.join(CACHE_DIR, "rex-usage-alerts.json")
HIGH_USAGE_ALERT_PCT = 85.0
IDLE_SKIP_SECONDS = 600

IS_MACOS = sys.platform == "darwin"
RETRY_SECONDS = 30
CARD_WIDTH = 66

# Native 16-color ANSI palette (harmonizes with Kaku Light Soft Graphite & Kaku Dark)
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
YELLOW = "\033[33m"
BLUE = "\033[34m"

ANSI_RE = re.compile(r"\033\[[0-9;]*m")


# ---------------------------------------------------------------------------
# Fast Display-Width & Formatting Helpers (zero heavy imports)
# ---------------------------------------------------------------------------

def term_size() -> tuple[int, int]:
    try:
        sz = os.get_terminal_size()
        return sz.columns, sz.lines
    except OSError:
        return 74, 28


def vis_len(s: str) -> int:
    plain = ANSI_RE.sub("", s)
    w = 0
    for ch in plain:
        o = ord(ch)
        # Fast-path ASCII & common box/symbol chars; only widen CJK/fullwidth ranges
        if o < 0x1100:
            w += 1
        elif (
            0x2E80 <= o <= 0xA4CF
            or 0xAC00 <= o <= 0xD7A3
            or 0xF900 <= o <= 0xFAFF
            or 0xFE10 <= o <= 0xFE6F
            or 0xFF00 <= o <= 0xFF60
            or 0x20000 <= o <= 0x3FFFD
        ):
            w += 2
        else:
            w += 1
    return w


def pad_r(s: str, width: int) -> str:
    return s + " " * max(0, width - vis_len(s))


def pad_l(s: str, width: int) -> str:
    return " " * max(0, width - vis_len(s)) + s


def fmt_reset_dt(ts: float | None) -> str:
    if not ts:
        return ""
    try:
        now_ts = time.time()
        delta = ts - now_ts
        if delta <= 0:
            return "soon"
        dt = datetime.fromtimestamp(ts, BJT)
        today = datetime.fromtimestamp(now_ts, BJT).date()
        return dt.strftime("%H:%M" if dt.date() == today else "%m/%d %H:%M")
    except Exception:
        return ""


def next_month_first_ts() -> float:
    now = datetime.now(BJT)
    y, m = now.year, now.month
    if m == 12:
        nxt = now.replace(year=y + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        nxt = now.replace(month=m + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return nxt.timestamp()


def fmt_age(ts: float | None) -> str:
    if not ts:
        return "—"
    diff = max(0, int(time.time() - ts))
    if diff < 15:
        return "just now"
    if diff < 60:
        return f"{diff}s ago"
    mins = diff // 60
    if mins < 60:
        return f"{mins}m ago"
    return f"{mins // 60}h ago"


def fmt_pct(pct: float | None, stale: bool = False) -> str:
    if pct is None:
        return f"{DIM}{'—':>7}{RESET}"
    txt = f"{pct:4.0f}%" if pct >= 99.95 else f"{pct:4.1f}%"
    if stale:
        return f"{DIM}  {txt:>5}{RESET}"
    # Keep a space between status marker and digits so wide glyphs like ▲ never collide.
    return f"{rex_meter.marker(pct)} {txt:>5}"


def fmt_usd(val: float) -> str:
    if val >= 1000:
        return f"${val:,.0f}"
    if val >= 100:
        return f"${val:.0f}"
    return f"${val:.2f}"


def fmt_tokens(n: float) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.1f}B"
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.1f}K"
    return f"{int(n)}"


def fmt_calls(n: int) -> str:
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


def dot(color: str) -> str:
    return f"{color}●{RESET}"


def load_cache() -> dict | None:
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            selected = providers.enabled()
            return {k: v for k, v in data.items() if k == "updated_at" or k in selected}
    except (OSError, ValueError):
        pass
    return None


def save_cache(data: dict) -> None:
    rex_core.atomic_json(CACHE_FILE, data)


# ---------------------------------------------------------------------------
# Minimalist Card Renderer (zero heavy imports — runs in < 2ms)
# ---------------------------------------------------------------------------

def clip(text: str, width: int) -> str:
    """Clip one terminal line without cutting an ANSI sequence or a wide character."""
    if width <= 0:
        return ""
    if vis_len(text) <= width:
        return text
    plain = ANSI_RE.sub("", text)
    end = 0
    for char in plain:
        width -= vis_len(char)
        if width < 1:
            break
        end += 1
    return plain[:end] + "…"


def clean_label(value: str) -> str:
    return "".join(c for c in str(value) if c.isprintable())


def is_stale(key: str, source: dict, fallback: float | None) -> bool:
    stamp = source.get("updated_at", fallback)
    # A mirrored remote host should tolerate a missed 3-minute push from the Mac.
    ttl = max(600, providers.TTL[key]) if source.get("mirrored") else providers.TTL[key]
    return bool(source.get("stale") or not stamp or not 0 <= time.time() - stamp < ttl)


def quota_groups(data: dict):
    """Yield source key, name, optional subtitle, source and (period, window, spend) rows."""
    codex = data.get("codex") or {}
    yield "codex", "Codex", codex.get("plan"), codex, [
        ("5h", codex.get("w5h"), "no 5h cap" if not codex.get("w5h") else ""),
        ("7d", codex.get("wtotal"), ""),
    ]
    agy = data.get("antigravity") or {}
    for group in agy.get("groups") or [{}]:
        label = clean_label(group.get("label", "Antigravity"))
        yield "antigravity", label.replace("AGY · ", "Antigravity · "), "", agy, [
            ("5h", group.get("w5h"), ""), ("7d", group.get("wtotal"), ""),
        ]


def card_frame(data: dict, sync_status: str = "", billing_view: str = "today",
               details: bool | None = None, scroll: int | None = 0, tab_mode: bool = False) -> tuple[str, int, bool]:
    cols, height = term_size()
    w = max(1, min(CARD_WIDTH, cols - 2))
    groups = [group for group in quota_groups(data) if group[0] in data]
    full_rows = 4 + sum(len(rows) + 2 for _, _, _, _, rows in groups)
    compact = w < 56 or height < full_rows
    show_details = False
    lines = []
    fallback = data.get("updated_at")
    hairline = f"{DIM}{'─' * w}{RESET}"
    stacked = not compact or w < 34
    reset_w = 5 if compact and w < 54 else 11
    name_w = min(20, w - 7 - 7 - reset_w - 1)
    # Keep percentages aligned even for uncapped periods and rows with dollar totals.
    spend_width = max((vis_len(spend) for _, _, _, _, rows in groups for _, _, spend in rows), default=0)
    period_width = 6 if w >= 48 else 5
    label_width = 8 if stacked else name_w + 1 + period_width
    room = w - label_width - 8 - reset_w - (0 if compact else spend_width + 1) - 1
    bar_width = min(16, room) if room >= 4 else 0
    used_end = label_width + (bar_width + 1 if bar_width else 0) + 7
    if not groups:
        lines.append(sync_status or 'No usage data · run rex-plugin doctor')
    if groups:
        lines.append(BOLD + pad_r("QUOTAS", used_end - 4) + RESET + DIM + "Used" + pad_l("Reset", w - used_end) + RESET)
        if not compact:
            lines.append(hairline)
    for key, name, subtitle, source, rows in groups:
        stale = source.get("ok") and is_stale(key, source, fallback)
        if compact:
            name = name.replace("Antigravity · ", "AGY ")
        suffix = f"{YELLOW} stale{RESET}" if stale else ""
        if not source.get("ok"):
            error = clean_label(source.get("error") or ("syncing…" if sync_status else "unavailable"))
            lines.append(f"{BOLD}{name}{RESET}  {DIM}{error}{RESET}")
            continue
        if stacked:
            sub = f"{DIM} · {clean_label(subtitle)}{RESET}" if subtitle and not compact else ""
            lines.append(f"{BOLD}{name}{RESET}{suffix}{sub}")
        for index, (period, win, spend) in enumerate(rows):
            used = (win or {}).get("used_pct")
            reset = fmt_reset_dt((win or {}).get("reset_ts")) or "—"
            if reset_w == 5:
                reset = reset.split()[0]
            if stacked:
                label = "  " + pad_r(period, 6)
            else:
                label = clip(name, name_w - vis_len(suffix)) + suffix if index == 0 else ""
                label = pad_r(label, name_w + 1) + pad_r(period, period_width)
            if bar_width:
                label += rex_meter.bar(used, bar_width, stale) + " "
            middle = label + fmt_pct(used, stale)
            if spend and not compact:
                middle += f" {DIM}{spend}{RESET}"
            lines.append(pad_r(middle, w - reset_w) + pad_l(f"{DIM}{reset}{RESET}", reset_w))
        if not compact:
            lines.append("")

    capacity = max(1, height - 2)
    max_scroll = max(0, len(lines) - capacity)
    offset = max_scroll if scroll is None else min(max_scroll, max(0, scroll))
    right = sync_status or fmt_age(fallback)
    if w >= 46:
        right = datetime.now(BJT).strftime("%H:%M") + " · " + right
    header = f"{dot(BLUE)} {BOLD}Usage{RESET}" + pad_l(DIM + right + RESET, w - 7)
    footer = "r refresh   auto-sync   q close tab" if tab_mode else "r refresh   q close"
    if max_scroll:
        footer = f"j/k {offset + 1}/{max_scroll + 1}  " + footer
    page = [header, *lines[offset:offset + capacity], f"{DIM}{footer}{RESET}"]
    top = max(0, (height - len(page)) // 2)
    pad = " " * max(0, (cols - w) // 2)
    frame = "\n" * top + "\n".join(pad + clip(line, w) for line in page[:max(1, height)])
    return "\033[2J\033[H" + frame, max_scroll, show_details


def compact_tab_label(data: dict, sync_status: str = "") -> str:
    """One-line quota summary for a pinned Rex sidebar Tab."""
    fallback = data.get("updated_at")
    parts = []
    max_pct: float | None = None
    any_stale = False

    def fmt_num(win: dict | None) -> str | None:
        nonlocal max_pct
        if not isinstance(win, dict) or win.get("used_pct") is None:
            return None
        pct = float(win["used_pct"])
        max_pct = pct if max_pct is None else max(max_pct, pct)
        return f"{round(pct)}%"

    codex = data.get("codex") or {}
    if "codex" in data and codex.get("ok"):
        if is_stale("codex", codex, fallback):
            any_stale = True
        p5, pt = fmt_num(codex.get("w5h")), fmt_num(codex.get("wtotal"))
        if p5 and pt:
            parts.append(f"Cdx {p5}/{pt}")
        elif pt or p5:
            parts.append(f"Cdx {pt or p5}")

    agy = data.get("antigravity") or {}
    if "antigravity" in data and agy.get("ok"):
        if is_stale("antigravity", agy, fallback):
            any_stale = True
        groups = agy.get("groups") or []
        gem = next((g for g in groups if "gemini" in str(g.get("label", "")).lower()), None)
        cld = next((g for g in groups if "claude" in str(g.get("label", "")).lower()
                    or "gpt" in str(g.get("label", "")).lower()), None)
        cld_vals = [float(cld[k]["used_pct"]) for k in ("w5h", "wtotal")
                    if cld and isinstance(cld.get(k), dict) and cld[k].get("used_pct") is not None]
        show_cld = any(v >= 0.5 for v in cld_vals)
        if gem:
            g5, gt = fmt_num(gem.get("w5h")), fmt_num(gem.get("wtotal"))
            if show_cld:
                g_vals = [float(gem[k]["used_pct"]) for k in ("w5h", "wtotal")
                          if isinstance(gem.get(k), dict) and gem[k].get("used_pct") is not None]
                if g_vals:
                    parts.append(f"Gem {round(max(g_vals))}%")
            elif g5 and gt:
                parts.append(f"Gem {g5}/{gt}")
            elif gt or g5:
                parts.append(f"Gem {gt or g5}")
        if show_cld:
            for k in ("w5h", "wtotal"):
                fmt_num(cld.get(k))
            parts.append(f"Cld {round(max(cld_vals))}%")
        elif not gem and groups:
            g0 = groups[0]
            g5, gt = fmt_num(g0.get("w5h")), fmt_num(g0.get("wtotal"))
            if g5 and gt:
                parts.append(f"AGY {g5}/{gt}")
            elif gt or g5:
                parts.append(f"AGY {gt or g5}")

    if not parts:
        return "⚡ Usage ↻" if sync_status else "⚡ Usage"
    if any_stale:
        badge = "⚪"
    elif max_pct is not None and max_pct >= 90:
        badge = "🔴"
    elif max_pct is not None and max_pct >= 80:
        badge = "🟡"
    else:
        badge = "🟢"
    return f"⚡ {' · '.join(parts)} {badge}"


def locate_own_window() -> tuple[str, str] | None:
    """Resolve (session_id, window_id) containing $REX_BLOCK."""
    bid = os.environ.get("REX_BLOCK", "")
    if not bid or not os.environ.get("REX_SERVER"):
        return None
    import subprocess
    rex = rex_core.binary("rex")
    try:
        raw = subprocess.check_output([rex, "--autostart=false", "session", "list", "--json"],
                                      stderr=subprocess.DEVNULL, timeout=3)
        for sess in json.loads(raw).get("sessions") or []:
            sid = sess.get("session_id")
            if not sid:
                continue
            view_raw = subprocess.check_output(
                [rex, "--autostart=false", "session", "inspect", sid, "--json"],
                stderr=subprocess.DEVNULL, timeout=3,
            )
            for win in json.loads(view_raw).get("windows") or []:
                for layer in win.get("layers") or []:
                    for blk in layer.get("blocks") or []:
                        if blk.get("block_id") == bid:
                            return sid, win.get("window_id")
    except Exception:
        pass
    return None


def set_window_label(sid: str, wid: str, label: str) -> bool:
    import subprocess
    rex = rex_core.binary("rex")
    try:
        payload = json.dumps({"session_id": sid, "window_id": wid, "label": label}, ensure_ascii=False)
        res = subprocess.run(
            [rex, "--autostart=false", "api", "call", "session.set_window_label", payload],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        )
        return res.returncode == 0
    except Exception:
        return False


def render_card(data: dict, sync_status: str = "", billing_view: str = "today",
                details: bool | None = None, scroll: int = 0) -> str:
    return card_frame(data, sync_status, billing_view, details, scroll)[0]


def maybe_notify_high_usage(data: dict) -> None:
    """Send at most one macOS notification per reset window when usage >= 85%."""
    if not IS_MACOS:
        return
    import subprocess
    try:
        with open(ALERT_FILE, "r", encoding="utf-8") as fh:
            sent = json.load(fh)
    except Exception:
        sent = {}

    alerts = []

    def check(key_prefix: str, label: str, win: dict | None):
        if not win or win.get("used_pct") is None:
            return
        pct = float(win["used_pct"])
        if pct < HIGH_USAGE_ALERT_PCT:
            return
        rst = int(win.get("reset_ts") or 0)
        key = f"{key_prefix}:{rst}"
        if key not in sent:
            sent[key] = time.time()
            alerts.append(f"{label} 已用 {pct:.0f}%")

    codex = data.get("codex") or {}
    if codex.get("ok"):
        check("codex:5h", "Codex 5h", codex.get("w5h"))
        check("codex:7d", "Codex 7d", codex.get("wtotal"))

    agy = data.get("antigravity") or {}
    if agy.get("ok"):
        for g in agy.get("groups") or []:
            lbl = g.get("label", "AGY")
            check(f"agy:{lbl}:5h", f"{lbl} 5h", g.get("w5h"))
            check(f"agy:{lbl}:7d", f"{lbl} 7d", g.get("wtotal"))

    if not alerts:
        return

    cutoff = time.time() - 14 * 86400
    sent = {k: v for k, v in sent.items() if isinstance(v, (int, float)) and v > cutoff}
    try:
        rex_core.atomic_json(ALERT_FILE, sent)
    except Exception:
        pass

    msg = "；".join(alerts[:3])
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification {json.dumps(msg, ensure_ascii=False)} with title "Rex 额度提醒"',
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception:
        pass


def should_skip_bg_refresh() -> bool:
    """Skip background polling when Rex isn't running or Mac has been idle > 10 min."""
    if not IS_MACOS:
        return False
    import subprocess
    try:
        p = subprocess.run(["pgrep", "-x", "Rex"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        if p.returncode != 0:
            return True
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["ioreg", "-c", "IOHIDSystem", "-d", "4"],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        if m:
            idle_sec = int(m.group(1)) / 1e9
            if idle_sec > IDLE_SKIP_SECONDS:
                return True
    except Exception:
        pass
    return False


@contextmanager
def refresh_lock():
    """All local writers share one nonblocking lock, including the SSH receiver."""
    import fcntl
    os.makedirs(CACHE_DIR, mode=0o700, exist_ok=True)
    fd = os.open(LOCK_FILE, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def remote_summary(data: dict) -> dict:
    """Build a fresh allowlist at each level. Never forward arbitrary strings."""
    def numbers(block, *fields):
        return {k: block[k] for k in fields
                if type(block.get(k)) in (int, float) and math.isfinite(block[k])}

    def metadata(block):
        out = numbers(block, "updated_at")
        if block.get("stale"):
            out["stale"] = True
        return out

    def windows(block):
        out = {}
        for key in ("w5h", "wtotal"):
            win = numbers(block.get(key) or {}, "used_pct", "reset_ts")
            if "used_pct" in win:
                out[key] = win
        return out

    result = numbers(data, "updated_at")
    codex = data.get("codex") or {}
    if codex.get("ok") and (wins := windows(codex)):
        result["codex"] = {"ok": True, **metadata(codex), **wins}
    agy = data.get("antigravity") or {}
    groups = []
    for group in agy.get("groups") or []:
        if wins := windows(group):
            label = group.get("label")
            if label not in ("AGY · Gemini", "AGY · Claude/GPT"):
                label = "AGY"
            groups.append({"label": label, **wins})
    if agy.get("ok") and groups:
        result["antigravity"] = {"ok": True, **metadata(agy), "groups": groups}
    return result


def source_block(data, key):
    return data.get(key) or {}


def receive_cache() -> int:
    # Parse the entire stream before writing so a broken SSH connection is harmless.
    try:
        summary = remote_summary(json.load(sys.stdin))
        if not providers.PROVIDERS.intersection(summary):
            return 1
        for key in providers.TTL:
            if block := source_block(summary, key):
                block["mirrored"] = True
        with refresh_lock() as acquired:
            if not acquired:
                return 1
            save_cache(summary)
    except (AttributeError, OSError, OverflowError, TypeError, ValueError):
        return 1
    return 0


def sync_cache_to_remote_hosts() -> None:
    """Only explicitly opted-in, trusted labels can receive summary data."""
    if not IS_MACOS:
        return
    import concurrent.futures
    import subprocess

    try:
        config = rex_core.settings()
        selected, trusted = config.get("usage_hosts"), config.get("trusted_hosts")
        if not isinstance(selected, list) or not isinstance(trusted, list):
            return
        labels = set(selected).intersection(trusted)
        if not labels:
            return
        summary = remote_summary(load_cache() or {})
        if not providers.PROVIDERS.intersection(summary):
            return
        payload = json.dumps(summary, allow_nan=False).encode()
        endpoints = {host for label, host in rex_core.targets().items() if label in labels}
    except (AttributeError, OSError, OverflowError, TypeError, ValueError, subprocess.SubprocessError):
        return
    if not endpoints:
        return

    def push_one(host):
        try:
            subprocess.run(
                [rex_core.binary("ssh"), "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3",
                 "-o", "StrictHostKeyChecking=yes", "--", host,
                 'umask 077 && python3 -I "$HOME/.config/rex/bin/rex-usage-card.py" --receive-cache'],
                input=payload, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(endpoints))) as pool:
        list(pool.map(push_one, endpoints))


def due_tasks(data, force=False):
    tasks = providers.available_tasks()
    if force:
        return tasks
    due = {}
    for key, fetch in tasks.items():
        block = source_block(data, key)
        if block.get("retry_at", 0) > time.time():
            continue
        valid = "cost" in block if key in providers.BILLING else block.get("ok")
        if not valid or is_stale(key, block, data.get("updated_at")):
            due[key] = fetch
    return due


def refresh_streaming(on_update=None, *, force=False) -> dict:
    """Recheck freshness under the lock, then publish each completed source."""
    import concurrent.futures

    with refresh_lock() as acquired:
        data = load_cache() or {}
        if not acquired:
            return data
        tasks = due_tasks(data, force)
        if not tasks:
            return data
        # Anchor legacy sources before any one fetch advances the global clock.
        for key in providers.TTL:
            if block := source_block(data, key):
                block.setdefault("updated_at", data.get("updated_at"))

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            futures = {pool.submit(fn): key for key, fn in tasks.items()}
            for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
                key = futures[future]
                try:
                    res = future.result()
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)[:60]}

                now = time.time()
                previous = data.get(key) or {}
                if res.get("ok"):
                    data[key] = {**res, "updated_at": now}
                    data["updated_at"] = now
                else:
                    valid = previous.get("ok")
                    failed = {**previous, "stale": True} if valid else res
                    data[key] = {**failed, "retry_at": now + RETRY_SECONDS}
                save_cache(data)
                if on_update:
                    on_update(data, done, len(tasks))

        maybe_notify_high_usage(data)
        sync_cache_to_remote_hosts()
        return data


# ---------------------------------------------------------------------------
# Fast Interactive Entry (Frame 1 paints in ~30ms before spawning threads)
# ---------------------------------------------------------------------------

def run_card(tab_mode: bool = False) -> int:
    cached = load_cache() or {}
    stale = bool(due_tasks(cached))

    if not sys.stdin.isatty():
        data = refresh_streaming() if stale else cached
        sys.stdout.write(render_card(data, sync_status=""))
        return 0

    # Paint Frame 1 IMMEDIATELY in alternate screen buffer before spawning threads
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?1049h\033[?25l")
        scroll = 0
        details = None
        first, max_scroll, expanded = card_frame(
            cached, sync_status="syncing…" if stale else "", tab_mode=tab_mode
        )
        sys.stdout.write(first)
        sys.stdout.flush()

        # Now lazily import threading only after Frame 1 is already visible on screen
        import threading

        state = {"data": cached, "sync_status": "syncing…" if stale else "", "billing_view": "today"}
        lock = threading.Lock()
        dirty = threading.Event()
        refreshing = threading.Event()
        tab_loc = [locate_own_window()] if tab_mode else [None]
        last_tab_label = [""]

        def sync_tab_title(data: dict, status: str = "") -> None:
            if not tab_mode:
                return
            label = compact_tab_label(data, status)
            if label == last_tab_label[0]:
                return
            if not tab_loc[0]:
                tab_loc[0] = locate_own_window()
            if not tab_loc[0]:
                return
            if set_window_label(tab_loc[0][0], tab_loc[0][1], label):
                last_tab_label[0] = label
            else:
                # Re-locate once if the tab was moved to another session.
                tab_loc[0] = locate_own_window()
                if tab_loc[0] and set_window_label(tab_loc[0][0], tab_loc[0][1], label):
                    last_tab_label[0] = label

        if tab_mode:
            sync_tab_title(cached, state["sync_status"])

        def do_refresh(force=False):
            if refreshing.is_set():
                return
            refreshing.set()
            with lock:
                state["sync_status"] = "syncing…"
            dirty.set()

            def on_step(updated: dict, done_n: int, total_n: int):
                with lock:
                    state["data"] = dict(updated)
                    state["sync_status"] = f"syncing {done_n}/{total_n}…" if done_n < total_n else ""
                sync_tab_title(updated, state["sync_status"])
                dirty.set()

            try:
                updated = refresh_streaming(on_update=on_step, force=force)
                with lock:
                    state["data"] = updated
                sync_tab_title(updated, "")
            finally:
                with lock:
                    state["sync_status"] = ""
                refreshing.clear()
                dirty.set()

        if stale:
            threading.Thread(target=do_refresh, daemon=True).start()

        def cache_mtime() -> float:
            try:
                return os.path.getmtime(CACHE_FILE)
            except OSError:
                return 0.0

        last_size = term_size()
        last_mtime = cache_mtime()
        next_clock = time.monotonic() + 15
        next_cache_poll = time.monotonic() + 2
        next_due_poll = time.monotonic() + 60
        while True:
            now_mono = time.monotonic()
            cur_size = term_size()
            if cur_size != last_size or now_mono >= next_clock:
                last_size = cur_size
                next_clock = now_mono + 15
                if tab_mode:
                    with lock:
                        sync_tab_title(state["data"], state["sync_status"])
                dirty.set()
            if tab_mode and now_mono >= next_cache_poll:
                next_cache_poll = now_mono + 2
                mt = cache_mtime()
                if mt != last_mtime:
                    last_mtime = mt
                    fresh = load_cache()
                    if fresh:
                        with lock:
                            state["data"] = fresh
                            cur_status = state["sync_status"]
                        sync_tab_title(fresh, cur_status)
                        dirty.set()
            if tab_mode and now_mono >= next_due_poll:
                next_due_poll = now_mono + 60
                with lock:
                    cur_data = dict(state["data"])
                if not refreshing.is_set() and due_tasks(cur_data):
                    threading.Thread(target=do_refresh, daemon=True).start()
            if dirty.is_set():
                dirty.clear()
                with lock:
                    frame, max_scroll, expanded = card_frame(
                        state["data"], state["sync_status"], state["billing_view"], details, scroll, tab_mode=tab_mode
                    )
                    scroll = max_scroll if scroll is None else min(scroll, max_scroll)
                sys.stdout.write(frame)
                sys.stdout.flush()

            rlist, _, _ = select.select([sys.stdin], [], [], 0.15)
            if rlist:
                ch = os.read(fd, 1)
                if ch == b"\x1b":
                    if not select.select([sys.stdin], [], [], 0.025)[0]:
                        if not tab_mode:
                            break
                        continue
                    seq = os.read(fd, 1)
                    if seq not in (b"[", b"O"):
                        continue
                    while len(seq) < 32 and select.select([sys.stdin], [], [], 0.025)[0]:
                        seq += os.read(fd, 1)
                        if 64 <= seq[-1] <= 126:
                            break
                    ch = {b"[A": b"k", b"[B": b"j", b"OA": b"k", b"OB": b"j"}.get(seq)
                exit_keys = (b"q", b"Q", b"\x03", b"") if tab_mode else (b"q", b"Q", b"\x03", b"\r", b"\n", b"")
                if ch in exit_keys:
                    break
                if ch in (b"j", b"k"):
                    scroll = min(max_scroll, max(0, scroll + (1 if ch == b"j" else -1)))
                    dirty.set()
                if ch == b" ":
                    details = not expanded
                    scroll = None if details else 0  # Reveal the breakdown on small screens.
                    dirty.set()
                if ch == b"\t":
                    with lock:
                        state["billing_view"] = "d7" if state["billing_view"] == "today" else "today"
                    dirty.set()
                if ch in (b"r", b"R"):
                    threading.Thread(target=do_refresh, args=(True,), daemon=True).start()
    finally:
        sys.stdout.write("\033[?25h\033[?1049l")
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    return 0


def main() -> int:
    # Fast path: zero argparse overhead when launched interactively with no flags
    if len(sys.argv) == 1:
        return run_card()

    arg = sys.argv[1]
    if arg == "--tab":
        return run_card(tab_mode=True)
    if arg == "--tab-label":
        data = load_cache() or {}
        print(compact_tab_label(data))
        return 0
    if arg == "--receive-cache":
        return receive_cache()
    if arg == "--sync-cache":
        sync_cache_to_remote_hosts()
        return 0
    if arg == "--refresh-quiet":
        if not should_skip_bg_refresh():
            refresh_streaming()
        return 0
    if arg == "--refresh":
        data = refresh_streaming(force=True)
        sys.stdout.write(render_card(data, sync_status=""))
        return 0
    if arg == "--json":
        data = refresh_streaming(force=True) if "--refresh" in sys.argv else (load_cache() or refresh_streaming())
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    return run_card()


if __name__ == "__main__":
    sys.exit(main())
