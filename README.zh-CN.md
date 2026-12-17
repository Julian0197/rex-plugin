# Rex-Plugin

[English](README.md) · [插件使用手册](docs/plugins.md) · [安装和迁移](docs/installation.md) · [开发指南](docs/development.md)

在 Rex 里直接打开终端中的链接、预览本机或远端服务以及查看 Git 提交。用量、机器监控、绘图、状态徽标和分屏键位均可单独启用。

## 快速上手

打开 Rex for Mac，确认 `rex` 在 PATH 中。在仓库根目录执行下面的命令。需要 Python 3.9 或更新版本，只用标准库，已在 Rex 1.0.1 验证。本机脚本通过软链接运行，请保留仓库目录。

```sh
./install.sh --dry-run
./install.sh
~/.local/bin/rex-plugin doctor
```

**如果提示有同名文件，请先看预演列出的路径。** 确认可以暂时替换后再执行 `./install.sh --replace`。安装器会先备份文件。已有 `init.lua` 的自定义逻辑在恢复前不会运行。旧版用户请先看[迁移说明](docs/installation.md)。

第一次安装默认只启用本机 Lens，不启动后台服务，不连接远端，不改 Shell、字体、主题或 Mac 偏好。

1. 在 Rex 当前窗格执行 `printf 'https://example.org/docs\n'`，按 **⇧⌘X**。选择链接回车打开，Esc 取消。

## 按需启用

| 插件 | 入口 | 能力和依赖 |
| --- | --- | --- |
| `lens` | ⇧⌘X | 最近一屏的链接、标题链接、本地预览、Git 提交和日志 ID |
| `usage` | ⇧⌘U | 额度和账单。可只读本机 Codex 记录，使用 launchd 刷新 |
| `vitals` | ⇧⌘I | Komari 监控和历史趋势，凭据保存在 Mac 钥匙串 |
| `diagram` | ⌥⌘G | PNG 查看、绘图 CLI 和两份 Agent 技能。D2 渲染需要 `d2` 和 `librsvg`，复杂 Mermaid 需要 `mmdc` |
| `badges` | 自动 | 任务命名、标签徽标、状态历史。可选用 [Claude Code / Codex 自动总结 Pane 和 Tab](docs/installation.md#smart-titles)。依赖 launchd 和 OSC 7501 |
| `keymap` | ⌥⌘H/J/K/L | Vim 风格的分屏移动、交换、调整大小、合并和外观切换 |

把 `~/.local/bin` 放入 PATH 后可直接使用下列命令。

```sh
rex-plugin list
rex-plugin enable usage badges
rex-plugin disable badges
rex-plugin update          # 重新应用当前仓库版本，不拉取代码
rex-plugin doctor
```

只需要 Codex 时可执行 `./install.sh --plugins lens,usage --providers codex`。个人预设 `--profile personal` 启用全部插件和仓库主题。**额外指定 `--shell` 会链接个人 Zsh 配置，其中 `codex` 别名关闭沙箱和审批。** 安装器不会主动修改 `.zshrc`。

## 远端与恢复

`--trust-host` 接受 Rex 主机标签。只有受信任的机器才能参与新版多机功能。远端卡片能看到其他主机的任务、摘要和监控数据，也能触发 Mac 打开网页和复制操作。`--usage-host` 单独授权额度与账单汇总同步。请先阅读[远端配置与权限](docs/installation.md#remote-hosts)。

如需恢复远端，先执行 `rex-plugin sync --uninstall`，再在本机执行 `./uninstall.sh`。安装器会恢复之前备份的文件和链接，发现安装后被改动的受管文件会停止，保留修改。缓存和独立配置保留。更多问题参见[排查指南](docs/troubleshooting.md)。
