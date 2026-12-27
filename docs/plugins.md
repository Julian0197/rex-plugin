# Plugin guide

[Setup and trust settings](installation.md) · [Quick start](../README.md)

## 1. Task Names and Multi-Host Tab Status Badges
Keeps Rex's native **Host / Workspace** sidebar layout untouched while displaying a live status Emoji in front of every Tab label (so long titles never clip it) across **This Mac and the selected trusted hosts**:

| State | Badge | Behavior |
| --- | --- | --- |
| Working | `⏳` | Shown while an agent/program reports OSC 7501 `working` |
| Unread Done | `✅` | Shown when finished; clears once the tab is marked seen |
| Blocked | `🟠` | Waiting for permission / confirmation / input |
| Error | `🔴` | Program reported an error |
| Idle / Seen | *(none)* | Keep the manual or task name, otherwise restore the dynamic title |

Managed by `rex-status-badges-supervisor.py` under `local.rex.status-badges` LaunchAgent (discovers trusted remote hosts and auto-reconnects independently on SSH blips).

### Automatic task names

- By default, unnamed tiled panes follow the Codex or Claude Code terminal title when its process matches the status owner. An unnamed tab follows its first named pane. Agents without a supported title keep their existing names.
- [Optional smart titles](installation.md#smart-titles) let the current agent summarize the ongoing task. A single task gives the tab its full name. When at least one summary is present, multiple automatic tasks contribute short topics in layout order. For example, `修复登录超时` and `支付接口回归测试` can appear as `⏳ 登录 · 支付`. Duplicate topics collapse, and a count such as `+2` represents remaining topics. Switching focus has no effect. Manual panes and floating cards never contribute a smart topic.
- The watcher checks summaries at startup and on status changes, pane creation or name reset. The next status event can be at the end of the turn. Within one conversation the first summary applies immediately on detection, then the latest change waits for the five-minute interval to pass. A new conversation has its own interval. An agent may skip the helper, for example if shell tools are unavailable. Without a valid summary the watcher falls back to the process-checked terminal title. Session names, icons, badge priorities and read receipts are unchanged.
- Rename a pane or tab to take control of its name. Tabs still receive their status badge. Clear the name to resume automatic naming. Rex reports new shell panes as `shell`, so a preexisting manual label of exactly `shell` is indistinguishable from the default on first install.
- A `SessionStart` hook gives the agent a local command to run only for a new task or significant goal change. This uses the current conversation and may cost one shell tool call. No separate inference service, terminal capture or transcript reader is involved. The helper verifies that the reporting agent is an ancestor of the command. Each pane has one empty file inside `~/.cache/rex-tools/titles-v1/` on the agent host. Its filename contains the short title, topic, process identity, time and a hashed conversation key. The watcher uses Rex `list_dir` to read only that pane's marker through its existing connection. Markers expire after 24 hours and stale directories are pruned at the next agent start.
- Treat titles as visible to everyone with access to the terminal. The Mac keeps managed labels, their originals and summary metadata in `~/.config/rex/.status-badges-labels-*` for restart and uninstall. A mismatched label is treated as a user edit. Completed tasks can keep their last label after the marker expires.

Run `rex do --all tests/task-names.lua` from the repository root to test the watcher with simulated events and in-memory labels. The test leaves live sessions unchanged.

## 2. Minimalist Usage & Billing Card
Centered, theme-native floating card triggered via **`Shift + Cmd + U`** (single-key toggle):

- **Quotas (`used %` + Reset `↻ MM/DD HH:MM`)**
  - **Codex**: reads latest local `~/.codex/sessions/*/*/*/*.jsonl` `rate_limits`
  - **Antigravity (`agy`)**: queries `agy usage --json` (Gemini & Claude/GPT 5h + 7d)
- **Fast-boot & Power-saving**
  - The card first displays available data from `~/.cache/rex-usage-card.json`
  - Background `local.rex.usage-cache` LaunchAgent refreshes every 3 minutes and auto-skips when Rex isn't running or Mac is idle > 10 minutes
  - Segmented bars show consumed quota. Green means more than 20% remains, amber `▲` means over 10% and at most 20% remains, red `!` means 10% or less remains. Stale readings are dimmed.
  - One-shot macOS notification when any window crosses `≥ 85%` used
  - Fixed Today / Last 7 days totals. `Tab` selects the period, `Space` expands agent details, `j/k` or arrows scroll, `r` refreshes, `q` / `Esc` / `Enter` / `Shift+Cmd+U` close. Narrow cards collapse details first. `stale` marks previously successful values whose own refresh failed or expired.

## 3. Vim-Style Split Keymap
- `Shift + Cmd + L` — Toggle Light / Dark appearance
- `Option + Cmd + h / j / k / l` — Focus pane Left / Down / Up / Right
- `Shift + Option + Cmd + h / j / k / l` — Move pane Left / Down / Up / Right
- `Option + Cmd + R` — Enter `resize` mode (`h/j/k/l` resize by 5%, `=` balance splits, `Enter` / `Esc` exit)
- `Shift + Cmd + M` — Move pane into another tab
- `Shift + Option + Cmd + T` — Move pane to a new tab
- `Shift + Cmd + F` — Focus sidebar Tab Filter
- `Shift + Option + Cmd + C` — Collapse other sessions
- `Shift + Cmd + S` — Toggle `⭐` star on the current tab and pin starred tabs at the top of the session
- `Shift + Cmd + J` — Cross-host fuzzy picker to search `⭐`, hosts, sessions, tabs, and split panes and jump straight to the selected pane
- `Shift + Cmd + U` — Toggle Usage & Billing floating card
- `Option + Cmd + G` — Toggle Diagram floating viewer (clipboard D2/Mermaid or last rendered diagram)

## 4. Portable Mac UI Preferences, Themes & Shell
Rex for Mac natively stores GUI settings in macOS binary UserDefaults (`com.superlogical.rex`). This repo exports all portable preferences into clean, diffable JSON + theme files:

- `config/mac-settings.json` — Typography (`ComicShannsMono Nerd Font` 18pt, `Hannotate SC` / `PingFang SC` fallback, line height, cursor), left sidebar (`vertical`, width 275, text 15pt), panes (100% inactive opacity + active edge highlight), window transparency/blur, quick switcher, etc.
- `config/custom-themes.json` — 8 custom Rex palettes (`Kaku Light Soft Graphite`, `Catppuccin Mocha`, etc.)
- `config/themes/*.ghostty` — Ghostty/Rex theme files
- `config/shell.zsh` — optional personal Zsh settings. The `codex` alias disables sandboxing and approvals. Only `--profile personal --shell` installs this link.
- `config/starship.toml` — minimalist single-line Starship prompt (2-level repo truncation, hides `nodejs` and `lua` noise). Install manually with `cp config/starship.toml ~/.config/starship.toml`.
- `config/zshrc.example` — portable Oh-My-Zsh starter template (`zsh-completions`, `zsh-autosuggestions`, `fast-syntax-highlighting`, optional `nvm`/`pnpm`/`bun`/`pyenv`, and Rex `shell.zsh` integration). Clone the three custom plugins first:
  ```sh
  git clone https://github.com/zsh-users/zsh-completions ${ZSH_CUSTOM:-~/.oh-my-zsh/custom}/plugins/zsh-completions
  git clone https://github.com/zsh-users/zsh-autosuggestions ${ZSH_CUSTOM:-~/.oh-my-zsh/custom}/plugins/zsh-autosuggestions
  git clone https://github.com/zdharma-continuum/fast-syntax-highlighting ${ZSH_CUSTOM:-~/.oh-my-zsh/custom}/plugins/fast-syntax-highlighting
  ```
- `scripts/sync-mac-settings.py` — Two-way sync (`--export` / `--apply`) without touching machine-specific host lists or notification history

## 5. Lens (`Shift + Cmd + X`)

Open Rex's native filterable picker on the focused terminal. Lens reads recent output on demand on the source host. It scans roughly the last screen of output, which can differ from a scrolled-up viewport. Lens recognizes both plain HTTP(S) URLs and terminal hyperlinks (OSC 8), including merge requests displayed as titles, and ignores local file paths. The picker shows the linked destination's host and path. Press Enter to open it on the Mac. Loopback links open via local preview forwarding. Verified commits open `git show`. A LogID copies to the clipboard unless a lookup URL is configured. Optional source-host `~/.config/rex/lens-rules.json` (personal file, excluded from sync):

```json
[
  {"name":"LogID", "url":"https://logs.example/search?id={value}"},
  {"name":"Ticket", "pattern":"TKT-([0-9]+)", "url":"https://example.org/t/{value}"}
]
```

## 6. Vitals (`Shift + Cmd + I`)

Compare CPU, memory and disk with segmented bars and percentages. Usage below 80% is green, 80% to below 90% is amber `▲`, and 90% or higher is red `!`. The download column shows each host's incoming network rate when at least 36 content columns fit. Narrower cards show both rates for the selected host. The detail area also shows capacity, upload rate and uptime. Stale nodes show the age of the last report in place of bars. Use `j/k` or arrows to select a machine, `Space` for CPU and memory history, `Tab` for 15/60 minutes, `o` for Komari. Stale or missing reports do not establish machine downtime. Historical peaks represent stored samples. Vitals defaults to five-second refreshes while open, `r` refreshes, `q` / `Esc` closes.

Configure `~/.config/rex/komari.json` on the Mac only (mode 0600). Set `url` to an HTTPS Komari base URL or omit it to read the existing `local.komari.tunnel.plist` loopback mapping. For authenticated deployments specify `keychain_service` and optionally `account` (default `admin`) for an existing generic password. No password belongs in the file. The client uses the read RPCs, authenticating when required. The Mac stores the latest snapshot. If it is less than 24 hours old, Vitals displays it with dimmed bars and a `Cached` timestamp while fetching live readings. A first launch without a snapshot waits for Komari. Only an open card polls the API. A remote card receives the display fields at launch so it can draw before the temporary Rex Unix socket connects. Node IDs and credentials stay on the Mac. The socket carries keys, terminal dimensions and rendered text. The Mac must have a working Rex connection and noninteractive SSH to the configured remote hosts. Use the Mac keyboard shortcuts, not a standalone Linux invocation, for cross-host actions.

## 7. High-DPI Diagram Renderer (`Option + Cmd + G`)

Render D2, Mermaid (`flowchart` / `graph`), SVG, or PNG diagrams natively in Rex at Retina 2x resolution via **Kitty Graphics Protocol** (`d2 --layout=elk` → `rsvg-convert --zoom=2`), replacing misaligned ASCII/Unicode box art:

- **CLI (`~/.local/bin/rex-diagram`)**
  - `rex-diagram --float --title "Auth Flow" flow.d2` — Pop open a centered floating Retina preview pane (auto-replaces any open Diagram layer)
  - `rex-diagram flow.d2` or `cat flow.mmd | rex-diagram` — Render inline inside the terminal scrollback
- **Shortcut (`Option + Cmd + G`)** — Toggle the floating viewer on clipboard D2/Mermaid code or the last rendered diagram
- **Viewer keys** — `t` toggle Light (`#FFFCF0`) / Dark (`#15141b`) theme, `s` toggle Clean / Sketch style (D2), `o` open full-resolution SVG in macOS viewer/browser, `q` / `Esc` / `Option + Cmd + G` close
- **Agent Skill (`plugins/diagram/SKILL.md`)** — Symlinked into `~/.agents/skills/rex-diagram/` and `~/.claude/skills/rex-diagram/` so coding agents automatically render diagrams via `rex-diagram`
- **Dependencies (macOS)** — `brew install d2 librsvg`. Use trusted diagram sources. Inputs and rendered output can be cached under `~/.cache/rex-diagram/` on the rendering host.
- **Remote Linux hosts** — `Option + Cmd + G` scans the focused pane output or reopens the last diagram rendered in that pane. The Mac clipboard stays local. Start with `rex-diagram --float image.png`. For D2 or basic Mermaid flowcharts install `d2` and `rsvg-convert` on the host. Other Mermaid types require `mmdc`. Sync also installs the CLI link and both skills. Renderers must be installed separately.

`rex-diagram --prune-cache` removes generated files older than 30 days and keeps up to 100 MiB of newer outputs. It preserves `last.*` and unrelated files. Run it on the rendering host when no viewer is using those files.
