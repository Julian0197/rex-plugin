---
name: rex-diagram
description: Render high-DPI architecture, flow, sequence, and state diagrams natively inside Rex terminal using D2 / Mermaid -> Retina 2x PNG -> Kitty Graphics Protocol. Use whenever explaining a system architecture, request/auth flow, state machine, or data pipeline inside Rex instead of printing ASCII/Unicode box art that breaks on CJK alignment or line wrapping.
---

# Rex Diagram Renderer (`rex-diagram`)

When working inside **Rex** (`REX_SESSION` or `REX_BLOCK` is set, or the user asks for a diagram/flowchart in terminal), prefer rendering a crisp Retina diagram with `rex-diagram` instead of hand-drawn ASCII/Unicode art.

## Quick Usage

### 1. Pop a Floating Retina Preview Pane (Recommended for AI replies)
Use `--float` so the diagram opens in a clean, centered Rex floating pane without cluttering chat scrollback (replaces any previous `Diagram` floating pane automatically):

```bash
rex-diagram --float --title "Auth Flow" <<'EOF'
direction: down

client: "Web / CLI Client" { style.border-radius: 8 }
gw: "API Gateway\n/oauth/token" { style.border-radius: 8 }
api: "Backend Service" { style.border-radius: 8 }

client -> gw: "POST + Bearer <access_token>"
gw -> api: "Header: X-Auth-JWT (cached 30m)"
EOF
```

### 2. Render Inline in Terminal Output
When running inside a normal shell or script where inline output is desired:

```bash
rex-diagram flow.d2
cat flow.mmd | rex-diagram
```

### 3. Supported Inputs
- **D2** (`.d2`, recommended): fast native layout (`--layout=elk`), crisp CJK/English typography, clean rounded containers, supports `--sketch` (hand-drawn mode).
- **Mermaid** (`.mmd` / `.mermaid`): `flowchart` / `graph` auto-converts to D2 (or uses `mmdc` if installed).
- **SVG / PNG** (`.svg` / `.png`): direct Retina rasterization & Kitty Graphics display.

## D2 Authoring Guidelines for Rex
- Keep labels concise; use `\n` for 2-line labels inside nodes or edge labels.
- Prefer `direction: down` or `direction: right` depending on whether the flow is tall or wide.
- Group related steps into containers (`a: "A. 阶段一" { ... }`).
- Do **not** set deprecated `vars.d2-config.theme-id` — `rex-diagram` automatically adapts to Rex's Light (`#FFFCF0`) and Dark (`#15141b`) themes (and the user can press `t` in the viewer to toggle themes live).
- Avoid hardcoding bright light background fills if you want seamless Light/Dark toggling (`t` key), or only use subtle border strokes (`style.border-radius: 8`).

## Viewer Controls (`Option + Cmd + G` toggles viewer)
- `t` — Toggle Light (`#FFFCF0`) / Dark (`#15141b`) theme
- `s` — Toggle Clean / Sketch (hand-drawn) style (D2)
- `o` — Open full-resolution vector SVG in macOS default viewer / browser
- `q` / `Esc` / `Option + Cmd + G` — Close floating viewer
