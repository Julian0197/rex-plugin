# Troubleshooting

Run `~/.local/bin/rex-plugin list` and `~/.local/bin/rex-plugin doctor` first. From the repository, `python3 scripts/rex_plugin.py doctor` also works before installation. The checks use local files, launchd and the Rex keymap. They do not log in to providers or test access to a remote host.

| Symptom | What to check |
| --- | --- |
| CLI missing | Check `command -v python3` and `command -v rex`. Use `PYTHON_BIN` and `REX_BIN` for custom paths. Include `~/.local/bin` in your PATH. |
| Existing destination | Run `./install.sh --dry-run` with the intended options. Preserve custom Lua separately if needed. Use `--replace` only after reviewing every path. |
| Modified since install | Save your edited file elsewhere. Restore the exact generated file or link from the installation version and retry. `--replace` is for previously unmanaged paths. The private manifest keeps the preinstall content, not a copy of each generated version. |
| Interrupted transaction | Preserve `~/.local/state/rex-plugin/pending.json`. Its `files` map records pre-change paths relative to HOME, file bytes in base64 with mode, link targets or null for absent paths. Compare against `manifest.json` and current files before restoring. The installer refuses to overwrite this backup. |
| Missing action or Lua diagnostics | Check `rex keymap --json` for `diagnostics`, action and key. Use `rex-plugin update` after editing the Lua template. A failed activation attempts to restore the previous configuration. |
| LaunchAgent failed | Check `launchctl print "gui/$(id -u)/local.rex.status-badges"` or the `local.rex.usage-cache` job. Inspect `~/Library/Logs/rex-status-badges.log` and `rex-usage-cache.log`. |
| Lens has no results | Focus the intended pane first. Lens reads the recent tail, which can differ from a scrolled viewport. Local file paths are ignored; a bare MR number without a URL or embedded link is insufficient. |
| Remote plugin unavailable | Check the exact trusted label and SSH endpoint with `rex hosts --json`, then test `rex-plugin sync --host 'Remote' --dry-run`. Verify Python and Rex work in a noninteractive SSH shell. |
| Usage empty | Check `doctor`, provider selection and whether a local session has recorded quota events. On a remote machine check the separate Usage permission and receiver version. `r` refreshes local sources. |
| Vitals shows Cached | Verify the observation age, Komari endpoint and Keychain entry on the Mac. Older snapshots expire after 24 hours. No report can also indicate a probe or network issue. |
| Diagram has no input | Copy a supported diagram on macOS or render a file first on the remote host. Try a PNG to check the viewer independently of D2, librsvg or Mermaid. |

For the complete controls and optional configuration files see the [plugin guide](plugins.md).

## Return to a shell after exiting Agy or Codex

Open a regular Rex terminal in the project directory. At the shell prompt,
run `agy` or `codex`. When the agent quits, the same shell can accept the
next command. If the agent asks you to press Ctrl+C again, follow its prompt.

This command creates a session with an interactive shell.

```sh
rex new "Project" -c "$PWD"
```

Open **Project** in Rex and run the agent there. With a direct command such
as `rex new "Project" --keep-open -- agy`, the terminal runs only the agent.
After it exits, `--keep-open` preserves its output. A pane marked **Exited**
cannot accept input. Open a shell in another tab of the same session to continue.

## Slow Zsh startup

Oh My Zsh initializes completions itself. Add completion directories to
`fpath` before sourcing Oh My Zsh and run `compinit` manually only in the
fallback without Oh My Zsh. If you copied an earlier template, compare
your `~/.zshrc` with [the current example](../config/zshrc.example).
The installer leaves your `~/.zshrc` unchanged.
