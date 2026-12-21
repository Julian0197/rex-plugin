"""Usage sources for the Rex card. Discovery never starts a provider process."""
from __future__ import annotations

import heapq
import json
import os
import re
import shutil
from datetime import datetime
from functools import partial
from pathlib import Path

import rex_core

# Seconds between automatic checks.
TTL = {"codex": 120, "antigravity": 180}
BILLING = {}
PROVIDERS = frozenset({"codex", "antigravity"})


def enabled():
    try:
        configured = rex_core.settings().get("providers")
    except (OSError, ValueError):
        return set()
    if configured is None:
        return PROVIDERS
    if not isinstance(configured, list):
        return set()
    return PROVIDERS.intersection(name for name in configured if isinstance(name, str))


def local_usage_config() -> dict:
    try:
        data = json.loads(rex_core.CONFIG.with_name("usage.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_LOCAL_EXT_CACHE: tuple[str, float, object] | None = None


def _local_extension():
    """Load optional unmanaged ~/.config/rex/usage_providers.local.py."""
    global _LOCAL_EXT_CACHE
    path = rex_core.CONFIG.with_name("usage_providers.local.py")
    if not path.is_file() or path.is_symlink():
        return None
    try:
        mtime = path.stat().st_mtime
        key = str(path)
        if _LOCAL_EXT_CACHE and _LOCAL_EXT_CACHE[0] == key and _LOCAL_EXT_CACHE[1] == mtime:
            return _LOCAL_EXT_CACHE[2]
        import importlib.util
        spec = importlib.util.spec_from_file_location("rex_usage_local_providers", path)
        if not spec or not spec.loader:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LOCAL_EXT_CACHE = (key, mtime, mod)
        return mod
    except Exception:
        return None


def ttl_map() -> dict[str, int]:
    merged = dict(TTL)
    ext = _local_extension()
    extra = getattr(ext, "TTL", None) if ext else None
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(k, str) and isinstance(v, (int, float)) and v > 0:
                merged[k] = int(v)
    return merged


def ttl_for(key: str) -> int:
    return ttl_map().get(key, 180)


def all_enabled() -> set[str]:
    selected = set(enabled())
    ext = _local_extension()
    extra = getattr(ext, "TTL", None) if ext else None
    if isinstance(extra, dict):
        selected.update(k for k in extra if isinstance(k, str))
    return selected


def extra_groups(data: dict, helpers: dict):
    ext = _local_extension()
    fn = getattr(ext, "quota_groups", None) if ext else None
    if not callable(fn):
        return []
    try:
        return list(fn(data, helpers) or [])
    except Exception:
        return []


def extra_alerts(data: dict, check) -> None:
    ext = _local_extension()
    fn = getattr(ext, "alerts", None) if ext else None
    if callable(fn):
        try:
            fn(data, check)
        except Exception:
            pass


def available_tasks():
    selected = enabled()
    tasks = {}
    if "codex" in selected and (Path.home() / ".codex/sessions").is_dir():
        tasks["codex"] = fetch_codex
    if "antigravity" in selected:
        cfg_bin = local_usage_config().get("agy_bin")
        agy = (shutil.which(cfg_bin) if isinstance(cfg_bin, str) and cfg_bin else None) or shutil.which(rex_core.binary("agy"))
        if agy:
            tasks["antigravity"] = partial(fetch_antigravity, agy)
    ext = _local_extension()
    fn = getattr(ext, "available_tasks", None) if ext else None
    if callable(fn):
        try:
            extra = fn({
                "run_cli": run_cli,
                "clean_internal_env": clean_internal_env,
                "parse_iso_ts": parse_iso_ts,
                "binary": rex_core.binary,
            }) or {}
            if isinstance(extra, dict):
                tasks.update(extra)
        except Exception:
            pass
    return tasks


def parse_iso_ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def parse_human_number(tok: str) -> float:
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([KMB])?$", tok.strip(), re.I)
    if not m:
        return 0.0
    v = float(m.group(1))
    unit = (m.group(2) or "").upper()
    if unit == "K":
        return v * 1e3
    if unit == "M":
        return v * 1e6
    if unit == "B":
        return v * 1e9
    return v


def clean_internal_env() -> dict[str, str]:
    env = os.environ.copy()
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    path = env.get("PATH", "")
    prefix = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin"
    if "/opt/homebrew/bin" not in path:
        env["PATH"] = f"{prefix}:{path}" if path else prefix
    return env


def run_cli(args, timeout, *, internal=False):
    """Retry a failed read once. Invalid responses wait for the normal retry timer."""
    import subprocess
    for attempt in range(2):
        try:
            proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=timeout, env=clean_internal_env() if internal else None)
        except subprocess.TimeoutExpired:
            if attempt:
                raise ValueError("timeout") from None
            continue
        if proc.returncode == 0:
            return proc.stdout
    raise ValueError(f"exit {proc.returncode}")


def fetch_codex() -> dict:
    try:
        files = (Path.home() / ".codex/sessions").glob("*/*/*/*.jsonl")
        best = None
        best_ts = -1.0
        for fpath in heapq.nlargest(15, files, key=os.path.getmtime):
            try:
                mtime = os.path.getmtime(fpath)
                with open(fpath, "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 300_000))
                    lines = fh.read().decode("utf-8", errors="ignore").splitlines()
            except Exception:
                continue
            for line in reversed(lines):
                if "rate_limits" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                rl = (obj.get("payload") or {}).get("rate_limits") or obj.get("rate_limits")
                if not isinstance(rl, dict):
                    continue
                win_5h = None
                win_total = None
                for key in ("primary", "secondary"):
                    w = rl.get(key)
                    if not isinstance(w, dict):
                        continue
                    used = w.get("used_percent")
                    if not isinstance(used, (int, float)):
                        continue
                    entry = {
                        "used_pct": round(max(0.0, min(100.0, float(used))), 1),
                        "reset_ts": w.get("resets_at"),
                        "window_minutes": w.get("window_minutes") or 0,
                    }
                    mins = entry["window_minutes"]
                    if mins and mins <= 360:
                        win_5h = entry
                    else:
                        win_total = entry
                if win_5h or win_total:
                    obs = parse_iso_ts(obj.get("timestamp"))
                    if obs is None:
                        obs = mtime
                    if obs > best_ts:
                        best_ts = obs
                        best = {
                            "ok": True,
                            "plan": rl.get("plan_type") or "",
                            "w5h": win_5h,
                            "wtotal": win_total,
                            "observed_at": obs,
                        }
                    break
        if best:
            return best
        return {"ok": False, "error": "no local session data"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:60]}


def fetch_antigravity(bin_path: str) -> dict:
    try:
        payload = json.loads(run_cli([bin_path, "usage", "--json"], 30))
        raw_groups = payload.get("command", {}).get("data", {}).get("groups", [])
        groups = []
        for g in raw_groups:
            name = g.get("name", "AGY")
            if "gemini" in name.lower():
                label = "AGY · Gemini"
            elif "claude" in name.lower() or "gpt" in name.lower():
                label = "AGY · Claude/GPT"
            else:
                label = f"AGY · {name[:11]}"
            w5h = None
            wtotal = None
            for b in g.get("buckets") or []:
                rem = b.get("remaining_fraction")
                if not isinstance(rem, (int, float)):
                    continue
                used = round(max(0.0, min(100.0, (1.0 - float(rem)) * 100.0)), 1)
                entry = {"used_pct": used, "reset_ts": parse_iso_ts(b.get("reset_time"))}
                if b.get("window") == "5h":
                    w5h = entry
                elif b.get("window") == "weekly":
                    wtotal = entry
            if w5h or wtotal:
                groups.append({"label": label, "w5h": w5h, "wtotal": wtotal})
        if not groups:
            return {"ok": False, "error": "missing quota windows"}
        return {"ok": True, "groups": groups}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:60], "groups": []}
