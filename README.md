# Rex-Plugin

[简体中文](README.zh-CN.md) · [Plugin guide](docs/plugins.md) · [Setup & migration](docs/installation.md) · [Development](docs/development.md) · [Troubleshooting](docs/troubleshooting.md)

Turn [Rex for Mac](https://www.superlogical.com/rex/docs) into a multi-host agent cockpit: live tab status badges, starred/pinned tabs, cross-host pane search & jump, terminal link/commit Lens, quota & machine vitals cards, high-DPI Diagram previews, and Vim-style split controls — each plugin optional and independently managed.

## Feature Showcase

### Task Names, Live Status Badges & Starred Tabs

Prepends live OSC 7501 status emojis (`🔴` error, `🟠` blocked, `⏳` working, `✅` unread done) in front of every tab label across **This Mac and trusted remote hosts**, so long titles never clip them. Pairs with optional [Smart Titles](docs/installation.md#smart-titles) (Claude Code / Codex / Antigravity) and persistent **`⭐` star & pin** (`⇧⌘S`) that survives status transitions.

![Sidebar status badges, Smart Titles, and starred pinned tabs](docs/assets/sidebar-badges-stars.png)

### Cross-Host Tab & Pane Quick-Jump (`⇧⌘J`) and Lens (`⇧⌘X`)

- **Jump (`⇧⌘J`)** searches `⭐` starred tabs, hosts, sessions, tabs, and individual split panes across **This Mac and trusted remote hosts**, sorted by `⭐` → `🔴` → `🟠` → `⏳` → `✅` → local first, backed by real-time `panes-*.json` caches with parallel SSH fallback.
- **Lens (`⇧⌘X`)** scans recent terminal output (OSC 8 hyperlinks + plain URLs), loopback previews, verified Git commits, LogIDs, and custom lookup rules on demand.

![Cross-host Jump picker and Lens reference picker](docs/assets/jump-and-lens.png)

### Usage (`⇧⌘U`) & Vitals (`⇧⌘I`) Floating Cards

- **Usage (`⇧⌘U`)** tracks Codex and Antigravity quotas with reset countdowns, segmented color thresholds, optional billing totals, `launchd` background refresh, and a one-shot macOS notification at ≥85%.
- **Vitals (`⇧⌘I`)** monitors CPU, RAM, disk, download/upload rates, capacity, uptime, and CPU/RAM history from Komari, keeping passwords in the macOS Keychain.

![Usage quotas card and Vitals machine metrics card](docs/assets/usage-and-vitals.png)

### High-DPI Diagram Viewer & Agent Skill (`⌥⌘G`)

Renders D2, Mermaid (`flowchart`/`graph`), SVG, or PNG diagrams natively in Rex at Retina 2x resolution via Kitty Graphics Protocol, complete with CLI (`rex-diagram`) and agent skills for `~/.agents/skills/` and `~/.claude/skills/`.

![Diagram viewer rendering a D2 ELK architecture diagram](docs/assets/diagram-preview.png)

## All Shortcuts

### Tools & Pickers

| Shortcut | Action | Plugin | Description |
| --- | --- | --- | --- |
| `⇧⌘X` | `rex_lens` | `lens` | Open Lens to pick URLs, loopback previews, commits, and LogIDs from recent output |
| `⇧⌘U` | `usage_card` | `usage` | Toggle Usage & Billing floating card |
| `⇧⌘I` | `vitals_card` | `vitals` | Toggle Vitals machine metrics floating card |
| `⌥⌘G` | `diagram_viewer` | `diagram` | Toggle Diagram Retina floating viewer (clipboard or last diagram) |

### Sidebar, Stars & Cross-Host Jump

| Shortcut | Action | Plugin | Description |
| --- | --- | --- | --- |
| `⇧⌘S` | `star_tab` | `keymap` | Toggle `⭐` star on the current tab and pin starred tabs at the top of the session |
| `⇧⌘J` | `jump_pane` | `keymap` | Cross-host fuzzy picker to search `⭐`, hosts, sessions, tabs, and split panes and jump straight to the pane |
| `⇧⌘F` | `client.sidebar.filter.focus` | `keymap` | Focus the native sidebar Tab Filter search box |
| `⇧⌥⌘C` | `session.collapse_others` | `keymap` | Collapse all sessions except the active one |
| `⇧⌘L` | `client.appearance.switch_mode` | `keymap` | Toggle Light / Dark appearance |

### Vim-Style Pane & Tab Control

| Shortcut | Action | Plugin | Description |
| --- | --- | --- | --- |
| `⌥⌘H` / `J` / `K` / `L` | `pane.focus.*` | `keymap` | Focus pane Left / Down / Up / Right |
| `⇧⌥⌘H` / `J` / `K` / `L` | `pane.move.*` | `keymap` | Move pane Left / Down / Up / Right |
| `⌥⌘R` | `client.mode.enter` (`resize`) | `keymap` | Enter resize mode: `h/j/k/l` resize by 5%, `=` balance splits, `Enter` / `Esc` exit |
| `⇧⌘M` | `pane.move_to_tab` | `keymap` | Move focused pane into another tab |
| `⇧⌥⌘T` | `pane.move_to_new_tab` | `keymap` | Move focused pane into a new tab |

### In-Card & Viewer Controls

| Card / Viewer | Keys |
| --- | --- |
| **Usage** (`⇧⌘U`) | `Tab` period · `Space` agent details · `j`/`k` or arrows scroll · `r` refresh · `q` / `Esc` / `Enter` / `⇧⌘U` close |
| **Vitals** (`⇧⌘I`) | `j`/`k` or arrows select host · `Space` history · `Tab` 15/60m · `o` open Komari · `r` refresh · `q` / `Esc` / `⇧⌘I` close |
| **Diagram** (`⌥⌘G`) | `t` Light/Dark theme · `s` Clean/Sketch style (D2) · `o` open full-res SVG · `q` / `Esc` / `⌥⌘G` close |

> **Note on right-click menus**: Rex currently does not expose a plugin API to extend the sidebar context menu. `Star · Toggle Tab Star` is available via `⇧⌘S` and from the Command Palette (`⌘`). Rex's built-in **Activity** view (`👁` button in the sidebar header) groups tabs by priority/status (`blocked` / `error` / `done` / `working` / `idle`).

## Choose plugins

The default selection is **Lens** on this Mac. A fresh default install creates no LaunchAgents, connects to no remote machines, and leaves your shell, themes, and Mac preferences alone.

| Plugin | Primary Entry | What you get | Extra requirements |
| --- | --- | --- | --- |
| `lens` | `⇧⌘X` | Open links, loopback previews, LogIDs, and verified commits from recent output | Git for commits |
| `usage` | `⇧⌘U` | Quotas and optional billing | Local Codex history or a supported CLI, `launchd` |
| `vitals` | `⇧⌘I` | CPU, memory, disk, network rates, capacity, and history | Komari on the Mac |
| `diagram` | `⌥⌘G` | PNG, D2, SVG, and Mermaid viewer, CLI, and two agent skills | `d2` and `librsvg` for D2, `mmdc` for advanced Mermaid |
| `badges` | Automatic | Task titles, prepended status badges, activity history, `panes-*.json` inventory, and optional [Smart Titles](docs/installation.md#smart-titles) | `launchd` and OSC 7501 status events |
| `keymap` | `⇧⌘S`, `⇧⌘J`, `⇧⌘F`, `⌥⌘H/J/K/L` | Star/pin tab, cross-host pane jump, sidebar filter & collapse, Vim-style splits, and appearance toggle | None |

## Quick start

Open Rex for Mac with its `rex` CLI on `PATH`. From the checkout, use Python 3.9+ and the standard library (tested with Rex 1.0.1). Keep the checkout in place because local helpers link to it (or copy automatically under macOS TCC-protected folders).

```sh
./install.sh --dry-run
./install.sh
~/.local/bin/rex-plugin doctor
```

If a destination already exists, installation stops. Review the preview first. `./install.sh --replace` backs up the conflicting files and replaces them, including `init.lua`. Your previous Lua configuration stays inactive until restored. [Read the migration notes](docs/installation.md) if you already have custom settings or an older installation.

With `~/.local/bin` on `PATH`, manage plugins from any directory:

```sh
rex-plugin list
rex-plugin enable usage badges keymap
rex-plugin disable badges
rex-plugin update                 # reapply this checkout after local changes
rex-plugin doctor
rex-plugin uninstall --dry-run
```

## Privacy, multi-host & recovery

- `./install.sh --plugins lens,usage --providers codex` selects only those plugins and the local Codex source. No internal tools are required.
- `--profile personal` enables all six plugins and bundled themes. The optional `--shell` also links a personal Zsh file whose `codex` alias disables the sandbox and approvals. Review it before use.
- Remote features require [explicit trust](docs/installation.md#remote-hosts) via `--trust-host LABEL`. Usage mirroring requires a separate `--usage-host LABEL` opt-in. Komari passwords stay in the Mac Keychain.
- If a trusted remote Mac runs its own local `badges` watcher, pass `--skip-badge-host 'Remote Mac'` to avoid running a second watcher against it while keeping it in `trusted_hosts` / `usage_hosts` (pass `--skip-badge-host ''` to clear).
- Run `rex-plugin sync --uninstall` first for any managed remote installations, then `./uninstall.sh` locally. Uninstall restores backed-up files and stops if a managed file has changed. It keeps user caches.

See the [plugin guide](docs/plugins.md), [setup & migration](docs/installation.md), [troubleshooting](docs/troubleshooting.md), and [development guide](docs/development.md).
