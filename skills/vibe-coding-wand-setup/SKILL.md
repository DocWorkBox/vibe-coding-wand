---
name: vibe-coding-wand-setup
description: >-
  Cross-platform (Windows 10/11 & macOS) step-by-step guided installer and
  setup runbook for turning a Sogou Teemo Dictionary Pen S10 (TR205 / TMOS 1.5.1
  / RK3326) into an Antigravity Vibe Coding Wand: includes verified TR205 ADB
  unlock steps with universal password 741258963, USB driver & Accessibility
  setup, non-destructive factory backup, flashing prebuilt or custom firmware,
  installing Host Bridge + Antigravity sidebar plugin, PC-synced 1:1 approval
  verification, multi-resolution HiDPI adaptation check, and Wi-Fi/Bluetooth E2E
  testing. Use whenever a user wants to flash, install, configure, troubleshoot,
  or restore a Vibe Coding Wand from this repository.
---

# Vibe Coding Wand · 跨平台（Windows / macOS）从零部署与联调指南

> [!IMPORTANT]
> 本 Skill 采用 **100% 零侵入部署流程**（仅写入 `/userdata/vibewand/` 与 `/userdata/system/dicpen`，绝不改动 `/oem` 或根分区），支持 **Windows 10/11** 与 **macOS (Apple Silicon / Intel)**。任何步骤开始前，务必先确认用户手持 **搜狗糖猫词典笔 S10 (`TR205` / `TMOS 1.5.1`)** 与带数据传输能力的 **USB-C 数据线**。

---

## 开始前先识别宿主机平台

请根据用户当前电脑系统选择对应命令分支：
- **Windows 10 / 11**：使用 `.\scripts\*.ps1`（拥有全套功能：Per-Monitor DPI v2 UIA 焦点保护、**PC 端真实审批卡片 1:1 同步**、Win32 经典蓝牙 SPP、WASAPI Voice Mode 实时推流）。
- **macOS (Apple Silicon / Intel)**：使用 `bash ./scripts/*.sh`（完整支持 `pbcopy/osascript` 语音写码/对话、CoreGraphics 笔鼠、局域网 Wi-Fi 零配置直连、离线 `SenseVoice` + `Edge-TTS`/离线思思、侧边栏 3D 插件；**需授予「辅助功能 / macOS 27+ 设备控制和数据访问」权限，无线主力推荐同一局域网 Wi-Fi**，PC UIA 审批镜像与 WASAPI Loopback 为 Windows 专属特性，macOS 端由 Antigravity 原生界面直接控制审批）。

---

## 阶段一：环境预检与引导开启词典笔 ADB 权限

1. 确认本机具备 Python `3.10–3.12` 与 Node.js `18+`（以及仓库根目录包含 `scripts/`、`prebuilt/aarch64-musl/` 与 `host-bridge/`）。
2. 如果用户**尚未开启词典笔 ADB**，请直接给出以下经过硬件实测的 **TR205 解锁步骤**（包含通用密码，详见 [ADB_UNLOCK_GUIDE.md](../../docs/ADB_UNLOCK_GUIDE.md)）：
   - 用支持数据传输的 USB-C 线**直连电脑主板 / Mac 本体 USB 口**（避免使用廉价 USB Hub，防止 Windows 报 `代码 10` 或枚举失败；**不要**关机按音量键）；
   - 词典笔开机进入原厂界面 → **「设置」 → 「关于本机」**；
   - **连续快速点击「序列号」** 多次，直到弹出 9 位纯数字密码框；
   - 输入 **`TR205` 全同型号通用工程密码**：**`741258963`**（九宫格竖向三列 `7-4-1`、`2-5-8`、`9-6-3`）；
   - 进入调试菜单后打开 **ADB / USB 调试**，此时设备 USB ID 会从 `VID_2207&PID_0001`（MTP）切换为 **`VID_2207&PID_0011`（ADB Root Shell）**。
3. 运行连接与架构探测脚本（自动安装官方 `platform-tools` 到 `tools/platform-tools/`）：
   - **Windows**：
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\scripts\check_adb.ps1
     ```
   - **macOS**：
     ```bash
     bash ./scripts/check_adb.sh
     ```
4. **通过标准**：输出 JSON 中 `"ok": true`、`"arch": "aarch64"`、`"sg_launch_hook_present": true`。
   - 若提示仍停留在 `PID_0001` 或驱动异常，参考 [troubleshooting.md](./references/troubleshooting.md) 处理，切勿在未通 ADB 时盲目继续。

---

## 阶段二：原厂分区与系统配置全量备份（必做保护）

在向词典笔写入任何文件前，必须先为用户的这支硬件提取原生备份（输出至本地 `backups/` 并生成 `SHA256SUMS.txt`）：

- **Windows**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\backup_factory.ps1
  ```
- **macOS**：
  ```bash
  bash ./scripts/backup_factory.sh
  ```

向用户确认备份完成且 `backups/SHA256SUMS.txt` 生成成功后再进入阶段三。

---

## 阶段三：刷入魔棒固件与 HUD 界面

1. 校验预编译静态 ARM64 二进制 SHA256 并原子推送到 `/userdata/vibewand/` 与 `/userdata/system/dicpen`：
   - **Windows**：
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\scripts\flash_pen.ps1
     ```
   - **macOS**：
     ```bash
     bash ./scripts/flash_pen.sh
     ```
   （若修改了 Rust 源码需要本机交叉编译，附加 `-FromSource` / `--from-source`。）
2. **验证标准**：脚本结尾输出必须同时看到非空的 `vibewandd=<PID>`、`qmlscene=<PID>`（以及 `penmoused=<PID>`），`/userdata/vibewand/logs/qmlscene.log` 中无 QML 报错，且词典笔已点亮全屏「Vibe Coding 魔棒」界面。
3. 退回纯原厂：Windows 运行 `.\scripts\flash_pen.ps1 -UninstallHook`，macOS 运行 `bash ./scripts/flash_pen.sh --uninstall-hook`（2 秒无损还原）。

---

## 阶段四：安装 Host Bridge 与 Antigravity 原生插件

1. 运行一键安装脚本（自动装 Python 依赖、拉取 `SenseVoiceSmall INT8` 离线语音模型——压缩包下载约 **1 GB**、解压后 INT8 权重 228 MB、初始化 `config.json`、生成桌面启动器、构建并用 `self_test.mjs` 校验插件后部署至 `~/.gemini/config/plugins/vibe-coding-wand/`）：
   - **Windows**：
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\scripts\install_pc.ps1
     ```
   - **macOS**：
     ```bash
     bash ./scripts/install_mac.sh
     ```
   > [!NOTE]
   > 若由 Antigravity Agent 在 macOS 上全程代劳安装：克隆私有仓库、`pip install`、下载 ~1 GB 模型、写入 `~/.gemini/config/plugins/`、`open` 跳转系统设置以及查询真实 `AXIsProcessTrusted` 授权状态均会触发沙盒拦截，请提示用户允许脱离沙盒执行对应命令。
2. **macOS 额外必需一步（TCC 权限继承规则）**：
   - 前往 **「系统设置 → 隐私与安全性 → 辅助功能 (Accessibility)」**（**macOS 27+ 已更名为「设备控制和数据访问 (Device Control and Data Access)」**），也可用不受系统改名影响的快捷命令一键跳转：
     ```bash
     open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
     ```
   - **只授权 1 个真正启动 Host Bridge 的上层宿主应用即可（Python 子进程会自动继承，不要一口气全加）**：
     - 从 Antigravity 侧边栏启动（推荐）：只需添加正在运行的 `/Applications/Antigravity.app`（注意若 `/Applications/` 下同时存在 `Antigravity 中文.app` 等变体，切勿选错）；
     - 从终端或双击 `START_VIBE_WAND.command` 启动：改为授权对应的终端应用（`Terminal.app` 或 `iTerm.app`）。
   - **macOS 27+ 重要说明**：从子进程触发 `AXIsProcessTrustedWithOptions` 往往**不会**自动把宿主 `.app` 写入权限列表；请直接点击页面左下角 **`+`** 手动选中 `/Applications/Antigravity.app` 并打开开关。
3. 提示用户在 **Antigravity 插件管理中重载并启用 `vibe-coding-wand`**，点击左侧栏 **「Vibe 魔棒」** 3D 控制台的 **「🚀 启动 / 唤醒守护服务」**（或双击根目录 Windows `START_VIBE_WAND.bat` / macOS `START_VIBE_WAND.command`）。

---

## 阶段五：自适应分辨率、DPI 缩放与上下文验真

- **Windows**：内置 `Per-Monitor DPI Awareness v2` + 按工具栏高度等比自适应锚点 + `WinSta0\Default` 桌面检查（兼容 `1080p` / `1440p` / `4K` / 多屏负数坐标）；
- **macOS**：CoreGraphics 使用与 Retina 无关的逻辑坐标系，并通过 `system_profiler` 校验显示器配置（详见 [MULTI_RESOLUTION_DPI.md](../../docs/MULTI_RESOLUTION_DPI.md)）。

运行端到端自检：
- **Windows**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\verify_e2e.ps1
  ```
- **macOS**：
  ```bash
  bash ./scripts/verify_e2e.sh
  ```

**必须确认以下 4 项达标**：
1. 物理分辨率（Windows）或显示器配置（macOS）读取正确；
2. `interactive_desktop: true`（Windows 不得跑在隔离桌面）；
3. `sync_agy_ls.py --if-changed` 退出码 `0` 且 `ls_stale: false`；
4. `bridge_online: true`、`connected: true`。

---

## 阶段六：无线配网与五大核心功能验真

1. **Wi-Fi 配网（Windows 与 macOS 共同主力通道）**：确保电脑与词典笔在同一局域网，在笔端左滑到 **「设置 → Wi-Fi」** 点选输入密码连接，或通过 USB 执行：
   ```bash
   adb shell 'sh /userdata/vibewand/wifi_setup.sh "<SSID>" "<密码>"'
   ```
2. **经典蓝牙配对（Windows 可用；macOS 可在系统蓝牙配对或优先使用 Wi-Fi）**：
   - Windows 可直接在 3D 插件面板点击 **「蓝牙搜索与一键连接」**（`VibeCodingWand-TR205`）；
   - macOS 在 **「系统设置 → 蓝牙」** 配对，日常使用推荐局域网 Wi-Fi 直连（自动发现毫秒连接）。
3. **五项必测验真**：
   - **语音写码**：在 Antigravity 窗口内按住笔端 **`音量+`** 说一句短语松手，确认快速识别上屏；
   - **焦点保护（多分辨率）**：点击对话区空白或图片后再按 **`音量+`**（Windows 上验证自动归位 `Ask anything` 输入框并发送，绝不误点图片或任务栏）；
   - **PC 端 1:1 同步审批（Windows）**：确认处于 **Turbo 模式** 时，执行普通/删除命令**绝不**再由笔端自作主张乱弹审批；而当 PC 端 Antigravity UI 真正弹出 `Allow / Reject` 卡片时，笔端同步弹出全屏审批，点击「批准/拒绝」即联动点击 PC 端对应按钮（PC 端提前点击后笔端同步消隐）；
   - **充电态动效**：插上 USB-C 线，`1–2 秒` 内顶栏电量图标亮绿、闪电呼吸动画与「正在充电 XX%」提示弹出；
   - **光学笔鼠**：压住笔尖在桌面移动，确认顶栏切为笔鼠激活态且光标平滑跟随。

---

## 阶段七：交付安装结果

全部验真完成后，向用户总结：
- 宿主机平台（Windows / macOS）、设备序列号与当前在线传输通道（Wi-Fi / BT）；
- 分辨率/桌面校验结果与 5 项联调状态；
- 附上按键速查 [hardware_keys.md](./references/hardware_keys.md) 及 2 秒退回原厂命令。
