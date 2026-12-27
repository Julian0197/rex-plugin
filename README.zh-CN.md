# Rex-Plugin

[English](README.md) · [插件使用手册](docs/plugins.md) · [安装和迁移](docs/installation.md) · [开发指南](docs/development.md) · [排查指南](docs/troubleshooting.md)

把 [Rex for Mac](https://www.superlogical.com/rex/docs) 变成多主机 Agent 工作台：实时状态徽标、星标置顶收藏、跨主机搜索直达 Pane、终端链接/提交 Lens、额度与机器监控浮层、高 DPI 图表预览以及 Vim 风格分屏键位。所有插件均可按需单独启用。

## 功能与截图

### 任务命名、实时状态徽标与星标置顶

在 **This Mac 与受信任的远端主机** 的每个 Tab 标题最前面实时显示 OSC 7501 状态 emoji（`🔴` 报错、`🟠` 待确认/审批、`⏳` 运行中、`✅` 未读完成），长标题也不会截断状态。可配合可选的 [Smart Titles](docs/installation.md#smart-titles)（支持 Claude Code / Codex / Antigravity），以及持久保留在状态 emoji 之后的 **`⭐` 星标置顶**（`⇧⌘S`）。

![侧边栏状态徽标、Smart Titles 与星标置顶 Tab](docs/assets/sidebar-badges-stars.png)

### 跨主机 Tab/Pane 快切（`⇧⌘J`）与 Lens（`⇧⌘X`）

- **Jump（`⇧⌘J`）**：一次列出 **This Mac 与受信任远端主机** 的所有 Tab 和分屏 Pane，按 **`⭐` 星标 → `🔴` → `🟠` → `⏳` → `✅` → 本机优先** 排序。支持搜索 `⭐`、主机、Session、Tab、Pane 并回车直达对应 Pane；由 `panes-*.json` 实时缓存加速，缓存缺失或过期时自动并行 SSH 回退。
- **Lens（`⇧⌘X`）**：按需扫描最近一屏终端输出里的普通 URL、OSC 8 标题链接、本地预览、已验证 Git 提交、LogID 及自定义规则。

![跨主机 Jump 选择器与 Lens 引用选择器](docs/assets/jump-and-lens.png)

### Usage（`⇧⌘U`）与 Vitals（`⇧⌘I`）浮层卡片

- **Usage（`⇧⌘U`）**：查看 Codex 与 Antigravity 额度百分比、重置时间、分段告警阈值与可选账单汇总；通过 `launchd` 后台刷新，单窗口用量 ≥85% 时发一次 macOS 通知。
- **Vitals（`⇧⌘I`）**：对接 Komari 查看多机 CPU、内存、磁盘、上下行速率、容量、运行时长与 CPU/内存历史曲线；密码保存在 macOS 钥匙串。

![Usage 额度卡片与 Vitals 机器监控卡片](docs/assets/usage-and-vitals.png)

### 高 DPI 图表预览与 Agent Skill（`⌥⌘G`）

通过 Kitty Graphics Protocol 在 Rex 内以 Retina 2x 清晰度渲染 D2、Mermaid（`flowchart`/`graph`）、SVG 与 PNG 图表，附带 `rex-diagram` CLI 以及 `~/.agents/skills/`、`~/.claude/skills/` 两份 Agent 技能。

![Diagram 浮层渲染 D2 ELK 架构图](docs/assets/diagram-preview.png)

## 快捷键总览

### 工具与浮层

| 快捷键 | 动作 | 所属插件 | 说明 |
| --- | --- | --- | --- |
| `⇧⌘X` | `rex_lens` | `lens` | 打开 Lens，筛选并打开链接、本地预览、Git 提交或复制 LogID |
| `⇧⌘U` | `usage_card` | `usage` | 开关 Usage 额度与账单浮层卡片 |
| `⇧⌘I` | `vitals_card` | `vitals` | 开关 Vitals 机器监控浮层卡片 |
| `⌥⌘G` | `diagram_viewer` | `diagram` | 开关 Diagram 高清图表浮层（剪贴板或上次渲染的图表） |

### 侧边栏、星标收藏与跨主机跳转

| 快捷键 | 动作 | 所属插件 | 说明 |
| --- | --- | --- | --- |
| `⇧⌘S` | `star_tab` | `keymap` | 给当前 Tab 切换 `⭐` 星标，并自动置顶到当前 Session 星标区 |
| `⇧⌘J` | `jump_pane` | `keymap` | 跨主机模糊搜索 `⭐`、主机、Session、Tab、Pane 并直达目标 Pane |
| `⇧⌘F` | `client.sidebar.filter.focus` | `keymap` | 聚焦左侧边栏原生 Tab 过滤搜索框 |
| `⇧⌥⌘C` | `session.collapse_others` | `keymap` | 折叠除当前外的其它 Session |
| `⇧⌘L` | `client.appearance.switch_mode` | `keymap` | 切换浅色 / 深色外观 |

### Vim 风格分屏与 Tab 操作

| 快捷键 | 动作 | 所属插件 | 说明 |
| --- | --- | --- | --- |
| `⌥⌘H` / `J` / `K` / `L` | `pane.focus.*` | `keymap` | 聚焦左 / 下 / 上 / 右侧分屏 |
| `⇧⌥⌘H` / `J` / `K` / `L` | `pane.move.*` | `keymap` | 移动分屏到左 / 下 / 上 / 右 |
| `⌥⌘R` | `client.mode.enter`（`resize`） | `keymap` | 进入调整大小模式：`h/j/k/l` 调整 5%、`=` 均分、`Enter`/`Esc` 退出 |
| `⇧⌘M` | `pane.move_to_tab` | `keymap` | 将当前分屏移入其他 Tab |
| `⇧⌥⌘T` | `pane.move_to_new_tab` | `keymap` | 将当前分屏移到新建 Tab |

### 浮层卡片内快捷键

| 浮层 | 按键 |
| --- | --- |
| **Usage**（`⇧⌘U`） | `Tab` 切换周期 · `Space` 展开 Agent 详情 · `j`/`k` 或方向键滚动 · `r` 刷新 · `q` / `Esc` / `Enter` / `⇧⌘U` 关闭 |
| **Vitals**（`⇧⌘I`） | `j`/`k` 或方向键选主机 · `Space` 历史趋势 · `Tab` 切换 15/60 分钟 · `o` 打开 Komari · `r` 刷新 · `q` / `Esc` / `⇧⌘I` 关闭 |
| **Diagram**（`⌥⌘G`） | `t` 切换浅/深主题 · `s` 切换 Clean/Sketch 风格（D2） · `o` 打开完整 SVG · `q` / `Esc` / `⌥⌘G` 关闭 |

> **关于右键菜单**：Rex 目前未提供扩展侧边栏右键菜单的插件 API。星标收藏除 `⇧⌘S` 外，也可通过顶部 `⌘` Command Palette 搜索 `Star` 触发。顶部栏的 **眼睛图标（Activity 视图）** 原生支持按优先级/状态（`blocked` / `error` / `done` / `working` / `idle`）分组显示。

## 按需启用

首次默认安装仅启用本机 **Lens**，不启动后台服务，不连接远端，不改 Shell、字体、主题或 Mac 偏好。

| 插件 | 主要入口 | 能力和依赖 |
| --- | --- | --- |
| `lens` | `⇧⌘X` | 最近一屏的链接、标题链接、本地预览、Git 提交和日志 ID |
| `usage` | `⇧⌘U` | 额度和账单。可只读本机 Codex 记录，使用 `launchd` 刷新 |
| `vitals` | `⇧⌘I` | Komari 监控和历史趋势，凭据保存在 Mac 钥匙串 |
| `diagram` | `⌥⌘G` | PNG 查看、绘图 CLI 和两份 Agent 技能。D2 渲染需要 `d2` 和 `librsvg`，复杂 Mermaid 需要 `mmdc` |
| `badges` | 自动 | 任务命名、前置状态徽标、状态历史、`panes-*.json` 快照，以及可选 [Smart Titles](docs/installation.md#smart-titles)。依赖 `launchd` 和 OSC 7501 |
| `keymap` | `⇧⌘S`、`⇧⌘J`、`⇧⌘F`、`⌥⌘H/J/K/L` | 星标置顶、跨主机 Pane 快切、侧边栏过滤/折叠、Vim 分屏操作和外观切换 |

## 快速上手

打开 Rex for Mac，确认 `rex` 在 `PATH` 中。在仓库根目录执行（需要 Python 3.9+，仅依赖标准库，已在 Rex 1.0.1 验证）。本机脚本通过软链接运行（位于 macOS TCC 受保护目录时会自动复制），请保留仓库目录。

```sh
./install.sh --dry-run
./install.sh
~/.local/bin/rex-plugin doctor
```

如果提示有同名文件，请先查看预演列出的路径；确认可以备份并替换后再执行 `./install.sh --replace`。旧版用户请先看[迁移说明](docs/installation.md)。把 `~/.local/bin` 加入 `PATH` 后可随时管理：

```sh
rex-plugin list
rex-plugin enable usage badges keymap
rex-plugin disable badges
rex-plugin update          # 重新应用当前仓库版本，不拉取代码
rex-plugin doctor
rex-plugin uninstall --dry-run
```

## 隐私、多机与恢复

- 只需要 Codex 时可执行 `./install.sh --plugins lens,usage --providers codex`。
- `--profile personal` 启用全部 6 个插件和仓库主题。**额外指定 `--shell` 会链接个人 Zsh 配置，其中 `codex` 别名关闭沙箱和审批。** 安装器不会主动修改 `.zshrc`。
- 远端能力需通过 `--trust-host LABEL` 显式授权；额度汇总镜像需单独使用 `--usage-host LABEL` 授权。请先阅读[远端配置与权限](docs/installation.md#remote-hosts)。
- 如果某台受信任的远端 Mac 运行了它自己的本地 `badges` watcher，可加 `--skip-badge-host 'Remote Mac'` 避免双 watcher 冲突，同时保留 `trusted_hosts` / `usage_hosts`（传 `--skip-badge-host ''` 可清空）。
- 卸载远端请先执行 `rex-plugin sync --uninstall`，再在本机执行 `./uninstall.sh`。卸载会恢复备份文件并在发现受管文件被改动时中止，缓存和独立配置会保留。

更多细节参见[插件使用手册](docs/plugins.md)、[安装和迁移](docs/installation.md)、[排查指南](docs/troubleshooting.md)和[开发指南](docs/development.md)。
