# Vibe Coding Wand 安装与联调常见排障

## 1. `adb devices` 看不到设备 / 仍是 MTP 模式 / Windows 报代码 10
- **USB ID 对照**：
  - `USB\VID_2207&PID_0001` = 原厂 MTP 模式（ADB 尚未开启）；
  - **`USB\VID_2207&PID_0011`** = 已开启 Root ADB 调试。
- **开启 TR205 ADB 准确方式**：进入词典笔 **「设置 → 关于本机」**，连续快速点击 **「序列号」** 多次，在弹出的 9 位数字框输入通用工程密码 **`741258963`**（九宫格竖着三列），打开 ADB 调试开关。**不要**尝试关机按音量键进刷机口（无效）。
- **USB 线与端口（代码 10 常见原因）**：换用确认带 D+/D- 的 USB-C 数据线，**直接插在电脑主板背面或 Mac 本体 USB 口**，避开劣质分线器 / USB Hub。
- **Windows 驱动感叹号**：设备管理器出现 `ADB Interface` 黄色感叹号时，通过 Windows 更新 → 可选更新 安装 Google WinUSB / Android ADB Interface 驱动。

## 2. 笔端弹出不该有的审批，或审批不与 PC 同步
- 自 PC 1:1 审批同步版本起，Plugin 默认不再挂载会擅自拦截命令的 `PreToolUse` 钩子：
  - 若你在 **Turbo 模式** 下依然看到笔端主动弹窗，请检查 `~/.gemini/config/plugins/vibe-coding-wand/hooks.json` 中是否残留 `"PreToolUse"` 字段（删除或重新运行 `install_pc.ps1` / `install_mac.sh` 覆盖即可），并重启 `host-bridge`；
  - Windows 上只有当 Antigravity 窗口内真实同时出现配对按钮（如 `Allow / Reject`、`Run / Cancel`）时，笔端才会同步弹出；在 PC 端提前点完后，笔端会在 `1.2 秒` 内自动消隐。

## 3. Host Bridge 提示「当前运行在隔离桌面」(`desktop_isolated: true`，Windows)
- 请勿在受限沙箱终端中直接拉起 `host-bridge`（否则 `SendInput` 与 UIA 无权触及真实桌面窗口）；
- 停掉该隔离进程后，在 Antigravity 侧边栏点击 **「🚀 启动 / 唤醒守护服务」**，或双击仓库根目录 `START_VIBE_WAND.bat`。

## 4. macOS 下语音识别出来了，但没有粘贴到输入框 / 光标不动
- **找准设置入口（macOS 27+ 已改名）**：在「系统设置 → 隐私与安全性」中，旧版叫 **「辅助功能 (Accessibility)」**，**macOS 27+ 已更名为「设备控制和数据访问 (Device Control and Data Access)」**。可用快捷命令直接跳转不受改名影响：
  ```bash
  open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
  ```
- **仅授权 1 个启动 Host Bridge 的上层宿主应用（TCC 权限继承）**：
  - 若固定从 Antigravity 侧边栏「🚀 启动 / 唤醒守护服务」，只需点击列表左下角 **`+`** 手动添加**当前正在运行的 `/Applications/Antigravity.app`** 并开启开关（其拉起的 Python 子进程会自动继承权限）；
  - 若本机同时安装有 `Antigravity.app` 与 `Antigravity 中文.app` 等变体，请核对实际运行的进程路径，选错会导致授权无效；
  - 若改为从终端/`START_VIBE_WAND.command` 手动启动，则需授权对应的终端应用。
- **macOS 27+ 不会自动弹窗登记列表**：子进程调用 `AXIsProcessTrustedWithOptions` 不会自动把宿主 `.app` 写入授权列表，必须手动点 **`+`** 添加。
- **Agent 沙盒假阴性提醒**：在受限沙盒终端里查询 `AXIsProcessTrusted()` 会静默返回 `False`（退出码仍为 0）；验真需脱离沙盒执行，且确认 `win_input.get_desktop_info()` 返回 `'macos-aqua'`。

## 5. Wi-Fi 连上了但连不到电脑 `host-bridge`
- 检查系统防火墙（Windows Defender 防火墙 / macOS 防火墙）是否放行 Python 监听 `TCP 8766` 与 `UDP 8767/8768/8769`；
- 确认电脑与词典笔在同一局域网子网（未开启 AP 隔离或双层 NAT 访客网络）；
- Windows 可使用 3D 面板点击 **「蓝牙搜索与一键连接」**（`VibeCodingWand-TR205`）作为无 Wi-Fi 兜底通道。

## 6. Antigravity 彻底重启后笔端额度/列表未即时刷新
- 新建任意对话首轮会由内置插件规则 `rules/AGENTS.md` 自动触发 `sync_agy_ls.py --if-changed`；
- 也可点一下左侧 `Vibe 魔棒` 插件面板自动同步新端口，或手动执行：
  `python -X utf8 -u ./host-bridge/sync_agy_ls.py --force`。
