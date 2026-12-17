# Rex-Plugin

[简体中文](README.zh-CN.md) · [Plugin guide](docs/plugins.md) · [Setup & migration](docs/installation.md) · [Development](docs/development.md)

Find a terminal link or commit from [Rex for Mac](https://www.superlogical.com/rex/docs). Add quotas, machine metrics, diagrams, task badges and Vim-style pane controls individually.

## Quick start

Open Rex for Mac with its `rex` CLI on `PATH`. From the checkout, use Python 3.9+ and the standard library. Tested with Rex 1.0.1. Keep the checkout in place because local helpers link to it.

```sh
./install.sh --dry-run
./install.sh
~/.local/bin/rex-plugin doctor
```

If a destination already exists, installation stops. Review the preview first. `./install.sh --replace` backs up the conflicting files and replaces them, including `init.lua`. Your previous Lua configuration stays inactive until restored. [Read the migration notes](docs/installation.md) if you already have custom settings or an older installation.

**Try it**. Run `printf 'https://example.org/docs\n'` in a Rex pane and press **⇧⌘X**. Select the URL to open it, or press Esc.

## Choose plugins

The default selection is **Lens** on this Mac. A fresh default install creates no LaunchAgents, connects to no remote machines and leaves your shell, themes and Mac preferences alone.

| Plugin | Shortcut | What you get | Extra requirements |
| --- | --- | --- | --- |
| `lens` | ⇧⌘X | Open links, loopback previews, LogIDs and verified commits from recent output | Git for commits |
| `usage` | ⇧⌘U | Quotas and optional billing | Local Codex history or a supported CLI, launchd |
| `vitals` | ⇧⌘I | CPU, memory, disk, download and history | Komari on the Mac |
| `diagram` | ⌥⌘G | PNG, D2, SVG and Mermaid viewer, CLI and two agent skills | D2 and librsvg for D2, `mmdc` for advanced Mermaid |
| `badges` | Automatic | Task titles, tab status, activity history and optional [agent summaries](docs/installation.md#smart-titles) | launchd and OSC 7501 status events |
| `keymap` | ⌥⌘H/J/K/L | Pane focus, move, resize, merge and appearance shortcuts | None |

With `~/.local/bin` on `PATH`, manage the selection from any directory.

```sh
rex-plugin list
rex-plugin enable usage badges
rex-plugin disable badges
rex-plugin update                 # reapply this checkout after local changes
rex-plugin uninstall --dry-run
```

## Privacy and recovery

- `./install.sh --plugins lens,usage --providers codex` selects only those plugins and the local Codex source. No internal tools are required.
- `--profile personal` enables all plugins and bundled themes. The optional `--shell` also links a personal Zsh file whose `codex` alias disables the sandbox and approvals. Review it before use.
- Remote features require [explicit trust](docs/installation.md#remote-hosts). Trusted remote cards can show cross-host tasks and invoke Mac actions. Usage mirroring requires a second opt-in. Komari passwords stay in the Mac Keychain.
- Run `rex-plugin sync --uninstall` first for any managed remote installations, then `./uninstall.sh` locally. Uninstall restores backed-up files and stops if a managed file has changed. It keeps user caches.

See the [controls and configuration guide](docs/plugins.md), [troubleshooting](docs/troubleshooting.md) and [tests and extension guide](docs/development.md).
