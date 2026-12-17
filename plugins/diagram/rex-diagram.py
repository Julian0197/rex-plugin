#!/usr/bin/env python3
"""High-DPI terminal diagram renderer for Rex (D2 / Mermaid / SVG / PNG -> Kitty Graphics).

Modes:
  rex-diagram [file]                 Render inline into the current Rex terminal via Kitty Graphics
  cat flow.d2 | rex-diagram          Read D2/Mermaid from stdin and render inline
  rex-diagram --float [file]         Render and pop open a centered Rex floating preview pane
  rex-diagram --viewer [file]        Interactive floating viewer (clipboard / file / last diagram)

Viewer keys:
  t       toggle Light (#FFFCF0) / Dark (#15141b) theme
  s       toggle Sketch (hand-drawn) / Clean style (for D2)
  o       open full-resolution SVG/PNG in macOS Preview / Browser (`rex open`)
  q / Esc close floating viewer
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import re
import select
import shutil
import struct
import subprocess
import sys
import termios
import textwrap
import tty
import time
from pathlib import Path

HOME = Path.home()
CACHE_DIR = HOME / ".cache" / "rex-diagram"
LAST_META = CACHE_DIR / "last.json"

def _find_bin(name: str, fallback: str | None = None) -> str | None:
    for candidate in (
        Path("/opt/homebrew/bin") / name,
        HOME / ".local/bin" / name,
        HOME / "go/bin" / name,
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name) or fallback


IS_MACOS = sys.platform == "darwin"
D2_BIN = _find_bin("d2", "d2")
RSVG_BIN = _find_bin("rsvg-convert")
RESVG_BIN = _find_bin("resvg")
MMDC_BIN = _find_bin("mmdc")
REX_BIN = os.environ.get("REX_BIN") or _find_bin("rex", "rex")

LIGHT_BG = "#FFFCF0"  # Kaku Light Soft Graphite
DARK_BG = "#15141b"   # Kaku Dark

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
RED = "\033[31m"


# ---------------------------------------------------------------------------
# Theme & Terminal Geometry
# ---------------------------------------------------------------------------

def detect_rex_theme() -> str:
    """Return 'light' or 'dark' matching Rex.app's current appearance."""
    if not IS_MACOS:
        return "light"
    try:
        out = subprocess.check_output(
            ["defaults", "read", "com.superlogical.rex", "Workspace.appearance"],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        ).strip().lower()
        if out == "dark":
            return "dark"
    except Exception:
        pass
    return "light"


def get_term_geometry() -> tuple[int, int, int, int]:
    """Return (cols, rows, xpixel, ypixel)."""
    fd = sys.stdout.fileno() if sys.stdout.isatty() else -1
    if fd >= 0:
        try:
            packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\x00" * 8)
            rows, cols, xpx, ypx = struct.unpack("HHHH", packed)
            if cols > 0 and rows > 0:
                return cols, rows, xpx, ypx
        except Exception:
            pass
    sz = shutil.get_terminal_size((100, 32))
    return sz.columns, sz.lines, 0, 0


def png_dimensions(png_path: Path) -> tuple[int, int]:
    with open(png_path, "rb") as fh:
        hdr = fh.read(24)
    if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", hdr[16:24])
    return 1200, 800


def compute_fit_cells(
    img_w: int,
    img_h: int,
    max_cols: int,
    max_rows: int,
    term_cols: int,
    term_rows: int,
    xpx: int,
    ypx: int,
) -> tuple[int, int]:
    """Compute (cols, rows) that fit inside (max_cols, max_rows) preserving aspect ratio."""
    if img_w <= 0 or img_h <= 0:
        return min(max_cols, 60), min(max_rows, 20)

    if xpx > 0 and ypx > 0 and term_cols > 0 and term_rows > 0:
        cell_w = xpx / term_cols
        cell_h = ypx / term_rows
    else:
        # Typical terminal cell aspect ratio (18pt mono + 16% line height)
        cell_w, cell_h = 10.0, 22.0

    avail_w = max_cols * cell_w
    avail_h = max_rows * cell_h
    scale = min(avail_w / img_w, avail_h / img_h, 1.0)  # never upscale past native Retina pixels
    fit_cols = max(8, min(max_cols, int(round(img_w * scale / cell_w))))
    fit_rows = max(4, min(max_rows, int(round(img_h * scale / cell_h))))
    return fit_cols, fit_rows


# ---------------------------------------------------------------------------
# Kitty Graphics Protocol Emitter (native libghostty / Rex support)
# ---------------------------------------------------------------------------

def emit_kitty_png(png_path: Path, cols: int, rows: int, image_id: int = 0) -> None:
    """Transmit a PNG file directly using Kitty Graphics Protocol (f=100, chunked base64)."""
    raw = png_path.read_bytes()
    b64 = base64.standard_b64encode(raw).decode("ascii")
    chunk_size = 4096
    out = sys.stdout

    # Clear any previous image in the same slot if image_id specified
    if image_id:
        out.write(f"\033_Ga=d,d=i,i={image_id},q=2\033\\")

    total = len(b64)
    pos = 0
    first = True
    while pos < total:
        chunk = b64[pos : pos + chunk_size]
        pos += chunk_size
        more = 1 if pos < total else 0
        if first:
            id_part = f",i={image_id}" if image_id else ""
            out.write(f"\033_Ga=T,f=100,q=2,c={cols},r={rows}{id_part},m={more};{chunk}\033\\")
            first = False
        else:
            out.write(f"\033_Gm={more};{chunk}\033\\")
    out.flush()


# ---------------------------------------------------------------------------
# Source Detection, Simple Mermaid->D2 Converter & Rendering Pipeline
# ---------------------------------------------------------------------------

def strip_code_fences(text: str) -> tuple[str, str]:
    """Strip optional ```d2 / ```mermaid markdown fences; return (hint_lang, body)."""
    s = text.strip()
    m = re.match(r"^```([a-zA-Z0-9_-]*)\s*\n(.*?)\n```\s*$", s, re.S)
    if m:
        return m.group(1).lower(), m.group(2).strip()
    return "", s


def detect_kind(text: str, filename: str = "", fence_lang: str = "") -> str:
    ext = Path(filename).suffix.lower() if filename else ""
    if ext == ".png":
        return "png"
    if ext == ".svg":
        return "svg"
    if ext in (".mmd", ".mermaid") or fence_lang in ("mermaid", "mmd"):
        return "mermaid"
    if ext == ".d2" or fence_lang == "d2":
        return "d2"
    first = ""
    for ln in text.splitlines():
        st = ln.strip()
        if st and not st.startswith("%%") and not st.startswith("#"):
            first = st
            break
    if re.match(r"^(flowchart|graph|sequenceDiagram|stateDiagram|classDiagram|erDiagram)\b", first):
        return "mermaid"
    # Clipboard input is persisted in the diagram cache. A brace alone also
    # matches arbitrary JSON and source code, so require diagram syntax.
    if re.search(r'(?m)^\s*(?:[\w.-]+|"[^"\n]+")\s*(?:<?-+>|<-+)|^\s*[\w.-]+:\s*[^\n{}]*\{', text):
        return "d2"
    return ""


def mermaid_flowchart_to_d2(src: str) -> str | None:
    """Best-effort converter for common Mermaid flowchart/graph diagrams into clean D2."""
    lines = [ln.strip() for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("%%")]
    if not lines:
        return None
    m_hdr = re.match(r"^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)\b", lines[0], re.I)
    if not m_hdr:
        return None
    dir_map = {"TD": "down", "TB": "down", "LR": "right", "RL": "left", "BT": "up"}
    d2_lines = [f"direction: {dir_map[m_hdr.group(1).upper()]}"]
    declared: dict[str, str] = {}

    def parse_node(tok: str) -> tuple[str, str | None]:
        tok = tok.strip()
        m = re.match(r'^([A-Za-z0-9_.-]+)\s*(?:\[\s*"?([^"\]]+)"?\s*\]|\(\s*"?([^"\)]+)"?\s*\)|\{\s*"?([^"\}]+)"?\s*\})$', tok)
        if m:
            nid = m.group(1)
            lbl = m.group(2) or m.group(3) or m.group(4) or nid
            return nid, lbl.replace("<br/>", "\\n").replace("<br>", "\\n")
        m_id = re.match(r"^([A-Za-z0-9_.-]+)$", tok)
        if m_id:
            return m_id.group(1), None
        return "", None

    indent = ""
    for ln in lines[1:]:
        m_sub = re.match(r'^subgraph\s+([^\s\[]+)(?:\s*\[?"?([^"\]]+)"?\]?)?$', ln)
        if m_sub:
            sid = re.sub(r"[^A-Za-z0-9_]", "_", m_sub.group(1))
            slbl = (m_sub.group(2) or m_sub.group(1)).strip('"')
            d2_lines.append(f'{indent}{sid}: "{slbl}" {{')
            indent += "  "
            continue
        if ln == "end":
            indent = indent[:-2] if len(indent) >= 2 else ""
            d2_lines.append(f"{indent}}}")
            continue
        # Match edge: A -->|label| B  or  A -- label --> B  or  A --> B
        m_edge = re.match(r"^(.+?)\s*(?:--+>\s*\|([^|]+)\||--\s+([^->]+?)\s+-->|--+>|==+>|\.-+>)\s*(.+)$", ln)
        if m_edge:
            lhs, lbl1, lbl2, rhs = m_edge.group(1), m_edge.group(2), m_edge.group(3), m_edge.group(4)
            elbl = (lbl1 or lbl2 or "").strip()
            a_id, a_lbl = parse_node(lhs)
            b_id, b_lbl = parse_node(rhs)
            if a_id and b_id:
                if a_lbl and a_id not in declared:
                    declared[a_id] = a_lbl
                    d2_lines.append(f'{indent}{a_id}: "{a_lbl}" {{ style.border-radius: 8 }}')
                if b_lbl and b_id not in declared:
                    declared[b_id] = b_lbl
                    d2_lines.append(f'{indent}{b_id}: "{b_lbl}" {{ style.border-radius: 8 }}')
                if elbl:
                    d2_lines.append(f'{indent}{a_id} -> {b_id}: "{elbl}"')
                else:
                    d2_lines.append(f"{indent}{a_id} -> {b_id}")
                continue
        nid, nlbl = parse_node(ln)
        if nid and nlbl:
            declared[nid] = nlbl
            d2_lines.append(f'{indent}{nid}: "{nlbl}" {{ style.border-radius: 8 }}')

    return "\n".join(d2_lines) + "\n"


def svg_to_png(svg_path: Path, png_path: Path, bg_hex: str) -> None:
    if RSVG_BIN:
        subprocess.run(
            [RSVG_BIN, "--zoom=2", f"--background-color={bg_hex}", str(svg_path), "-o", str(png_path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=15,
        )
        return
    if RESVG_BIN:
        subprocess.run(
            [RESVG_BIN, "--zoom=2", f"--background={bg_hex}", str(svg_path), str(png_path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=15,
        )
        return
    raise RuntimeError("Neither rsvg-convert nor resvg is installed")


def compile_to_png(
    kind: str,
    src_text: str | None,
    src_path: Path | None,
    theme: str,
    sketch: bool = False,
) -> tuple[Path, Path]:
    """Compile source to (svg_or_orig_path, png_path) inside CACHE_DIR."""
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    bg_hex = DARK_BG if theme == "dark" else LIGHT_BG

    if kind == "png" and src_path:
        return src_path, src_path

    if kind == "svg" and src_path:
        h = hashlib.sha256(src_path.read_bytes() + bg_hex.encode()).hexdigest()[:12]
        png_path = CACHE_DIR / f"svg_{h}.png"
        if not png_path.exists():
            svg_to_png(src_path, png_path, bg_hex)
        return src_path, png_path

    body = src_text or (src_path.read_text(encoding="utf-8") if src_path else "")
    if kind == "mermaid":
        if MMDC_BIN:
            h = hashlib.sha256((body + theme).encode()).hexdigest()[:12]
            mmd_in = CACHE_DIR / f"mmd_{h}.mmd"
            svg_out = CACHE_DIR / f"mmd_{h}.svg"
            png_out = CACHE_DIR / f"mmd_{h}.png"
            if not png_out.exists():
                mmd_in.write_text(body, encoding="utf-8")
                m_theme = "dark" if theme == "dark" else "default"
                subprocess.run(
                    [MMDC_BIN, "-i", str(mmd_in), "-o", str(svg_out), "-t", m_theme, "-b", bg_hex],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    check=True,
                    timeout=25,
                )
                svg_to_png(svg_out, png_out, bg_hex)
            return svg_out, png_out
        converted = mermaid_flowchart_to_d2(body)
        if not converted:
            raise RuntimeError("Mermaid diagram type needs `mmdc` installed (only flowchart/graph auto-converts to D2)")
        body = converted
        kind = "d2"

    # D2 compilation (fast native Go binary + rsvg-convert Retina 2x PNG)
    d2_theme = "200" if theme == "dark" else "0"
    key = hashlib.sha256(f"{body}|{d2_theme}|{int(sketch)}".encode("utf-8")).hexdigest()[:12]
    d2_file = CACHE_DIR / f"d2_{key}.d2"
    svg_file = CACHE_DIR / f"d2_{key}.svg"
    png_file = CACHE_DIR / f"d2_{key}.png"

    if not png_file.exists():
        d2_file.write_text(body, encoding="utf-8")
        cmd = [D2_BIN, "--layout=elk", f"--theme={d2_theme}", "--pad=24"]
        if sketch:
            cmd.append("--sketch")
        cmd.extend([str(d2_file), str(svg_file)])
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"d2 error: {err[:240]}")
        svg_to_png(svg_file, png_file, bg_hex)

    return svg_file, png_file


def save_last_meta(
    kind: str,
    src_text: str | None,
    src_path: Path | None,
    title: str = "",
    block_id: str = "",
) -> Path:
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved_src = None
    if src_text is not None:
        ext = ".mmd" if kind == "mermaid" else ".d2"
        saved_src = CACHE_DIR / f"last{ext}"
        saved_src.write_text(src_text, encoding="utf-8")
    meta = {
        "kind": kind,
        "src_path": str(saved_src or src_path or ""),
        "title": title,
        "block_id": block_id or os.environ.get("REX_BLOCK", ""),
    }
    LAST_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return saved_src or (src_path or CACHE_DIR)


def load_last_meta() -> dict | None:
    try:
        if LAST_META.exists():
            return json.loads(LAST_META.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def read_clipboard() -> str:
    if not IS_MACOS:
        return ""
    try:
        return subprocess.check_output(["pbpaste"], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=2)
    except Exception:
        return ""


def extract_diagram_from_text(text: str) -> tuple[str, str] | None:
    """Return the most recent valid (kind, body) fenced D2/Mermaid block in terminal text."""
    if not text:
        return None
    tail = text[-131072:]
    fence_open_re = re.compile(r"^(\s*(?:[│┃|>]\s*)*)```([a-zA-Z0-9_-]*)\s*$")
    fence_close_re = re.compile(r"^\s*(?:[│┃|>]\s*)*```\s*$")

    in_fence = False
    fence_lang = ""
    has_gutter = False
    buf: list[str] = []
    found: tuple[str, str] | None = None

    for line in tail.splitlines()[-400:]:
        if not in_fence:
            m = fence_open_re.match(line)
            if m:
                prefix, lang = m.group(1), m.group(2).lower()
                in_fence = True
                fence_lang = lang
                has_gutter = any(ch in prefix for ch in "│┃|>")
                buf = []
            continue

        if fence_close_re.match(line):
            raw_lines = [re.sub(r"^\s*[│┃|>]\s?", "", ln) for ln in buf] if has_gutter else buf
            body = textwrap.dedent("\n".join(raw_lines)).strip()
            if body:
                kind = detect_kind(body, "", fence_lang)
                if fence_lang in ("d2", "mermaid", "mmd") and kind in ("d2", "mermaid"):
                    found = (kind, body)
                elif not fence_lang and kind in ("d2", "mermaid") and ("\n" in body or "->" in body):
                    found = (kind, body)
            in_fence = False
            fence_lang = ""
            has_gutter = False
            buf = []
        else:
            buf.append(line)

    return found


def capture_pane_text(block_id: str) -> str:
    """Capture recent unwrapped text from a Rex terminal block on this host."""
    if not block_id or not re.fullmatch(r"block:[0-9a-fA-F-]+", block_id):
        return ""
    try:
        proc = subprocess.run(
            [REX_BIN, "capture", "-s", block_id, "-b", block_id, "--unwrap", "--trim"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=True,
        )
        return proc.stdout or ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Floating Viewer & Inline Render
# ---------------------------------------------------------------------------

def open_in_rex_float(src_file: Path, title: str = "Diagram", theme: str = "", sketch: bool = False) -> int:
    py_bin = sys.executable
    cmd = [py_bin, os.path.abspath(__file__), "--viewer", "--title", title or "Diagram"]
    if theme in ("light", "dark"):
        cmd.append(f"--{theme}")
    if sketch:
        cmd.append("--sketch")
    cmd.append(str(src_file))

    label = "Diagram" if not title or title == "Diagram" else f"Diagram · {title}"
    args_payload = {
        "bounds": [0.08, 0.06, 0.84, 0.88],
        "label": label,
        "command": cmd,
        "block_id": os.environ.get("REX_BLOCK", ""),
    }
    lua_script = """
local view = assert(rex.session.view{})
local wid = view.active_window_id
local bid = rex.args.block_id
if bid and bid ~= '' then
  for _, w in ipairs(view.windows or {}) do
    for _, layer in ipairs(w.layers or {}) do
      for _, b in ipairs(layer.blocks or {}) do
        if b.block_id == bid then wid = w.window_id end
      end
    end
  end
end
for _, w in ipairs(view.windows or {}) do
  if w.window_id == wid then
    for _, layer in ipairs(w.layers or {}) do
      if layer.kind ~= 'tiled' then
        for _, b in ipairs(layer.blocks or {}) do
          if type(b.label) == 'string' and b.label:match('^Diagram') then
            pcall(rex.session.close_layer, {layer_id = layer.layer_id})
          end
        end
      end
    end
  end
end
return assert(rex.session.new_layer{
  window_id = wid,
  bounds = rex.args.bounds,
  focus = true,
  layout = rex.layout.block{
    flavor = 'com.superlogical.terminal.shell',
    label = rex.args.label,
    options = {
      shell = 'none',
      command = rex.args.command,
    },
  },
})
"""
    p = subprocess.run(
        [REX_BIN, "do", "-e", lua_script, "--args", json.dumps(args_payload, ensure_ascii=False)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if p.returncode != 0:
        sys.stderr.write(p.stderr or p.stdout)
        return p.returncode
    return 0


def run_viewer(
    kind: str,
    src_text: str | None,
    src_path: Path | None,
    title: str = "Diagram",
    init_theme: str = "",
    init_sketch: bool = False,
) -> int:
    theme = init_theme if init_theme in ("light", "dark") else detect_rex_theme()
    sketch = init_sketch
    error_msg = ""

    def render_frame() -> tuple[Path | None, Path | None]:
        nonlocal error_msg
        cols, rows, xpx, ypx = get_term_geometry()
        out = sys.stdout
        out.write("\033[2J\033[H")
        # Clear all Kitty graphics before drawing new frame
        out.write("\033_Ga=d,d=A,q=2\033\\")

        tag_theme = "dark" if theme == "dark" else "light"
        tag_style = "sketch" if sketch else "clean"
        meta_bits = [kind.upper()] if kind else []
        meta_bits.append(tag_theme)
        if kind == "d2":
            meta_bits.append(tag_style)
        hdr_left = f"  {BLUE}●{RESET} {BOLD}{title}{RESET}  {DIM}{' · '.join(meta_bits)}{RESET}"
        out.write(hdr_left + "\n")

        svg_path = None
        png_path = None
        if not kind:
            out.write("\n")
            if IS_MACOS:
                out.write(f"  {DIM}当前剪贴板和当前窗格未找到 D2 / Mermaid 图。复制源码后按{RESET} {BLUE}Option+Cmd+G{RESET}\n\n")
                out.write(f"    {BLUE}rex-diagram --float flow.d2{RESET}      {DIM}浮窗高清渲染{RESET}\n")
                out.write(f"    {BLUE}cat flow.d2 | rex-diagram{RESET}        {DIM}终端行内渲染{RESET}\n")
            else:
                out.write(f"  {DIM}当前窗格未找到 D2 / Mermaid 图。要预览 Mac 剪贴板，请切到 Mac 窗格。{RESET}\n\n")
                out.write(f"    {BLUE}rex-diagram --float flow.d2{RESET}      {DIM}浮窗高清渲染{RESET}\n")
                out.write(f"    {BLUE}cat flow.d2 | rex-diagram{RESET}        {DIM}终端行内渲染{RESET}\n")
        else:
            try:
                svg_path, png_path = compile_to_png(kind, src_text, src_path, theme=theme, sketch=sketch)
                img_w, img_h = png_dimensions(png_path)
                max_c = max(20, cols - 4)
                max_r = max(6, rows - 5)
                fit_c, fit_r = compute_fit_cells(img_w, img_h, max_c, max_r, cols, rows, xpx, ypx)
                left_col = max(3, (cols - fit_c) // 2 + 1)
                top_row = 3 + max(0, (max_r - fit_r) // 2)
                out.write(f"\033[{top_row};{left_col}H")
                out.flush()
                emit_kitty_png(png_path, fit_c, fit_r, image_id=1)
                error_msg = ""
            except Exception as exc:
                error_msg = str(exc)
                out.write(f"\n  {RED}Render error:{RESET} {error_msg}\n")

        # Footer anchored near bottom
        footer_row = max(4, rows - 1)
        out.write(f"\033[{footer_row};3H")
        if kind:
            sketch_hint = f"{MAGENTA}s{RESET}{DIM} style   ·   {RESET}" if kind == "d2" else ""
            out.write(
                f"{BLUE}t{RESET}{DIM} theme   ·   {RESET}"
                f"{sketch_hint}"
                f"{BLUE}o{RESET}{DIM} open full   ·   {RESET}"
                f"{BLUE}q{RESET}{DIM} close{RESET}"
            )
        else:
            out.write(f"{BLUE}q{RESET}{DIM} close{RESET}")
        out.flush()
        return svg_path, png_path

    if not sys.stdin.isatty():
        if not kind:
            print("empty: no clipboard or cached diagram")
            return 0
        svg_p, png_p = compile_to_png(kind, src_text, src_path, theme=theme, sketch=sketch)
        print(f"rendered: {png_p} (svg: {svg_p})")
        return 0

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?1049h\033[?25l")
        svg_path, png_path = render_frame()
        last_geom = get_term_geometry()
        while True:
            cur_geom = get_term_geometry()
            if cur_geom[:2] != last_geom[:2]:
                last_geom = cur_geom
                svg_path, png_path = render_frame()
            rlist, _, _ = select.select([sys.stdin], [], [], 0.15)
            if rlist:
                ch = os.read(fd, 1)
                if ch == b"\x1b":
                    if select.select([sys.stdin], [], [], 0.025)[0]:
                        while select.select([sys.stdin], [], [], 0.005)[0]:
                            os.read(fd, 32)
                        continue
                    break
                if ch in (b"q", b"Q", b"\x03", b"\r", b"\n"):
                    break
                if ch in (b"t", b"T") and kind:
                    theme = "light" if theme == "dark" else "dark"
                    svg_path, png_path = render_frame()
                elif ch in (b"s", b"S") and kind == "d2":
                    sketch = not sketch
                    svg_path, png_path = render_frame()
                elif ch in (b"o", b"O") and kind:
                    target = svg_path or png_path
                    if target and target.exists():
                        opener = ["/usr/bin/open", str(target)] if IS_MACOS else [REX_BIN, "open", str(target)]
                        subprocess.Popen(opener, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        sys.stdout.write("\033_Ga=d,d=A,q=2\033\\\033[?25h\033[?1049l")
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    return 0


def prune_cache(max_bytes=100 * 1024 * 1024, days=30):
    """Explicit cleanup of generated artifacts only. Preserve last.* and user files."""
    if not CACHE_DIR.is_dir() or CACHE_DIR.is_symlink():
        return 0
    entries = []
    cutoff = time.time() - days * 86400
    for path in CACHE_DIR.iterdir():
        if re.fullmatch(r"(?:svg|mmd|d2)_[0-9a-f]{12}\.(?:png|svg|mmd|d2)", path.name):
            if path.is_file() and not path.is_symlink():
                st = path.stat()
                entries.append((st.st_mtime, st.st_size, path))
    total = removed = 0
    for stamp, size, path in sorted(entries, reverse=True):
        if stamp < cutoff or total + size > max_bytes:
            path.unlink(missing_ok=True)
            removed += 1
        else:
            total += size
    return removed


def main() -> int:
    args = sys.argv[1:]
    if args == ["--prune-cache"]:
        print(f"Removed {prune_cache()} generated files")
        return 0
    mode = "inline"
    sketch = False
    theme_override = ""
    title = "Diagram"
    file_arg = ""
    source_block = ""

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--float":
            mode = "float"
        elif a == "--viewer":
            mode = "viewer"
        elif a == "--sketch":
            sketch = True
        elif a in ("--light", "--dark"):
            theme_override = a[2:]
        elif a == "--title" and i + 1 < len(args):
            i += 1
            title = args[i]
        elif a == "--source-block" and i + 1 < len(args):
            i += 1
            source_block = args[i]
        elif not a.startswith("-"):
            file_arg = a
        i += 1

    kind = ""
    src_text: str | None = None
    src_path: Path | None = None

    if file_arg:
        p = Path(file_arg).expanduser().resolve()
        if not p.exists():
            print(f"File not found: {p}", file=sys.stderr)
            return 1
        src_path = p
        title = title if title != "Diagram" else p.stem
        if p.suffix.lower() in (".png", ".svg"):
            kind = p.suffix.lower()[1:]
        else:
            raw = p.read_text(encoding="utf-8")
            flang, body = strip_code_fences(raw)
            kind = detect_kind(body, str(p), flang) or "d2"
            src_text = body
    elif not sys.stdin.isatty() and mode != "viewer":
        raw = sys.stdin.read()
        flang, body = strip_code_fences(raw)
        kind = detect_kind(body, "", flang) or "d2"
        src_text = body
    elif mode == "viewer":
        # Viewer with no file: try clipboard D2/Mermaid, then current pane output, else last rendered diagram
        clip = read_clipboard()
        flang, body = strip_code_fences(clip)
        clip_kind = detect_kind(body, "", flang) if body else ""
        if clip_kind in ("d2", "mermaid") and ("\n" in body or "->" in body):
            kind = clip_kind
            src_text = body
            title = "Clipboard Diagram"
        else:
            pane_hit = extract_diagram_from_text(capture_pane_text(source_block)) if source_block else None
            if pane_hit:
                kind, src_text = pane_hit
                title = "Pane Diagram"
            else:
                last = load_last_meta()
                same_pane = not source_block or (last and last.get("block_id") == source_block)
                if same_pane and last and last.get("src_path") and Path(last["src_path"]).exists():
                    kind = last.get("kind", "d2")
                    src_path = Path(last["src_path"])
                    title = last.get("title") or "Diagram"
                    if kind in ("d2", "mermaid"):
                        src_text = src_path.read_text(encoding="utf-8")
                else:
                    return run_viewer("", None, None, title="Diagram", init_theme=theme_override, init_sketch=sketch)
    else:
        print("Usage: rex-diagram [--float] [--sketch] [--light|--dark] <file.d2|file.mmd|file.svg|file.png>", file=sys.stderr)
        return 1

    saved = save_last_meta(kind, src_text, src_path, title, block_id=source_block)

    if mode == "float":
        return open_in_rex_float(saved, title=title, theme=theme_override, sketch=sketch)

    if mode == "viewer":
        return run_viewer(kind, src_text, src_path, title=title, init_theme=theme_override, init_sketch=sketch)

    # Inline mode: compile & emit crisp Kitty Graphics right into terminal stdout
    theme = theme_override or detect_rex_theme()
    _, png_path = compile_to_png(kind, src_text, src_path, theme=theme, sketch=sketch)
    img_w, img_h = png_dimensions(png_path)
    cols, rows, xpx, ypx = get_term_geometry()
    fit_c, fit_r = compute_fit_cells(img_w, img_h, max(20, cols - 4), max(10, rows - 4), cols, rows, xpx, ypx)
    emit_kitty_png(png_path, fit_c, fit_r)
    sys.stdout.write("\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
