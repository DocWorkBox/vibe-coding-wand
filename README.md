<p align="center">
  <img src="./docs/images/cover.png" alt="Vibe Coding Wand 3D 样机封面" width="100%" />
</p>

# Vibe Coding Wand · 搜狗糖猫词典笔 S10 (`TR205`) 极客改造开源套件

> 将已停服的 **搜狗糖猫词典笔 S10 (`TR205` / `TMOS 1.5.1` / `RK3326 aarch64`)** **100% 零侵入原厂分区**地改造成 **Antigravity 无线 Vibe Coding 语音魔棒 + 120fps 光学笔鼠 + 桌宠「小反 Agy」HUD**；支持 2 秒一键切回原厂查词模式，并可在本地复活原厂已停服的「问百科（AI问答）」与「对话翻译」。  
> 现已同时支持 **Windows 10/11** 与 **macOS (Apple Silicon / Intel)**，并内置一键引导部署 Skill！

---

## 官方概念宣传片（19.5s 商业级 TVC）

<p align="center">
  <a href="https://github.com/DocWorkBox/vibe-coding-wand/releases/download/media-tvc-v3/VibeCodingWand_TR205_TVC_v3_full_1080p30.mp4">
    <img src="./docs/media/tvc_preview.gif" alt="Vibe Coding Wand 19.5s 商业级 TVC 预览" width="100%" />
  </a>
</p>

<p align="center">
  <a href="https://github.com/DocWorkBox/vibe-coding-wand/releases/download/media-tvc-v3/VibeCodingWand_TR205_TVC_v3_full_1080p30.mp4">▶ 点击观看 / 下载 1080p 30fps 有声完整版 TVC（19.5s · H.264 + AAC 立体声）</a> · <a href="https://github.com/DocWorkBox/vibe-coding-wand/releases/tag/media-tvc-v3">查看 Release 附件</a>
</p>

---

## 实机 3D 样机与功能界面一览

> 下图基于自研高精 **Blender Cycles TR205 硬件 3D 样机** 与实机 `170×320` QtQuick OLED HUD 像素级合成，真实还原无线语音写码、充电动效、光学笔鼠与 1:1 同步审批体验。

<p align="center">
  <img src="./docs/images/ui_showcase_core.png" alt="语音写码、120fps 光学笔鼠与 PC 端 1:1 审批样机展示" width="100%" />
</p>

<p align="center">
  <img src="./docs/images/ui_showcase_hud.png" alt="多模型实时额度、对话切换与 TR205 硬件微距" width="100%" />
</p>

---

## 核心特性与系统架构

<p align="center">
  <img src="./docs/images/feature_architecture.png" alt="Vibe Coding Wand 四层解耦架构图" width="100%" />
</p>

1. **零侵入双系统 + 真实 ADB 一键解锁（2 秒无损还原）**：
   - 不拆机、不短接 MaskROM、不改动 `/oem` 与根分区；通过词典笔 **「设置 → 关于本机 → 连续点击序列号 → 通用密码 `741258963`」** 即可打开 `Root ADB`（`PID_0001` → `PID_0011`），利用原厂 `/oem/bin/sg_launch.sh` 预留钩子 `/userdata/system/dicpen` 挂载启动 `/userdata/vibewand/`；
   - 随时运行 `flash_pen.ps1 -UninstallHook`（Windows）或 `bash ./scripts/flash_pen.sh --uninstall-hook`（macOS）即可恢复 100% 纯原厂。
2. **零 API Key 直连 Antigravity（~50ms 本地语音 + 1:1 同步审批）**：
   - **音量+** 按住写码：本地 `SenseVoiceSmall (int8)` 流式识别，安全注入焦点窗口；
   - **音量-** 两种模式：一键切换为「Agent 对话 + 语音回复」或控制 Antigravity 原生 **Voice Mode 连续实时语音**；
   - **PC 端真实审批 1:1 同步**：完全遵循 Antigravity 原生 **Turbo / Ask** 策略——不再由 Hook 擅自弹出虚假审批；Windows 下仅当 PC 端真实弹出 `Allow / Reject` 卡片时才 1:1 镜像到笔端，笔端点击即驱动 PC 端按钮，PC 端处理后笔端自动消隐；
   - **6 页循环滑屏 HUD + 充电态动效**：全览 / 桌宠小反 / 多模型额度 / 对话切换 / 统计 / 设置，插拔电源 `1 秒` 内亮绿充电；
   - **120fps 光学笔鼠**：压住笔尖激活 `OV7251` 光学追踪，支持双戳左键/拖拽、右键与触控屏滚轮。
3. **跨平台支持矩阵（Windows & macOS）**：

| 能力模块 | Windows 10 / 11 | macOS (Apple Silicon / Intel) |
| :--- | :--- | :--- |
| 笔端固件 (`vibewandd` / `penmoused` / `Main.qml`) | ✅ 完整支持 (`scripts/*.ps1`) | ✅ 完整支持 (`scripts/*.sh`) |
| 本地 `SenseVoice` 语音写码 & Agent 对话 | ✅ `Win32 SendInput` + `Per-Monitor DPI v2` | ✅ `pbcopy` + `osascript` (需辅助功能 / macOS 27+「设备控制和数据访问」权限) |
| 120fps 光学笔鼠 (`OV7251`) | ✅ `Win32 SendInput` 相对位移 | ✅ `CoreGraphics CGEvent` Retina 点位移 |
| 多分辨率 / 高分屏焦点保护 | ✅ `4K` / `2K` / `1080p` / 多屏负数坐标 | ✅ CoreGraphics 逻辑点自适应 |
| 无线连接通道 | ✅ Wi-Fi 局域网自动发现 + **Win32 经典蓝牙 SPP** | ✅ **Wi-Fi 局域网自动发现主力直连** |
| PC 端审批 1:1 镜像 & Voice Mode 音频推流 | ✅ Win32 UIA 1:1 同步 + WASAPI Loopback | ⚠️ 由 macOS Antigravity 原生界面处理 |
| Antigravity 侧边栏 3D 控制台 & Skill 引导 | ✅ 完整支持 | ✅ 完整支持 |

---

## 按键定义与人体工学手势图解

<p align="center">
  <img src="./docs/images/feature_hardware_keys.png" alt="TR205 实体按键与手势定义图解" width="100%" />
</p>

---

## 快速安装（Windows / macOS 均支持）

<p align="center">
  <img src="./docs/images/feature_quickstart.png" alt="5 步极速部署流程与双平台对比" width="100%" />
</p>

### 方式一：配合附加 Skill 让 Antigravity 全程引导安装（推荐）
1. 将本仓库中的 [skills/vibe-coding-wand-setup](./skills/vibe-coding-wand-setup) 复制到你的 Antigravity 全局技能目录 `~/.gemini/config/skills/`（Windows 与 macOS 路径相同，或放入工作区 `.agents/skills/`）；
2. 新建对话对 Antigravity 说：**「帮我按照 vibe-coding-wand-setup 把我的搜狗糖猫 S10 词典笔改造成 Vibe Coding 魔棒」**，Agent 会自动识别你的系统（Windows/macOS），带你输入通用工程密码 **`741258963`** 开启 ADB、提取原厂备份、刷入固件并完成联调。

### 方式二：手动 5 步终端一键部署

#### Windows PowerShell
```powershell
# 1. 输入通用密码 741258963 开启词典笔 ADB 并探测设备（详见 docs\ADB_UNLOCK_GUIDE.md）
powershell -ExecutionPolicy Bypass -File .\scripts\check_adb.ps1

# 2. 【必做】全量备份你的这支词典笔原厂分区与配置（生成 backups\SHA256SUMS.txt）
powershell -ExecutionPolicy Bypass -File .\scripts\backup_factory.ps1

# 3. 推送预编译 Rust 固件 + QtQuick HUD + 双系统启动钩子
powershell -ExecutionPolicy Bypass -File .\scripts\flash_pen.ps1

# 4. 安装 Host Bridge 依赖、下载 SenseVoice 模型、构建并部署 Antigravity 插件
powershell -ExecutionPolicy Bypass -File .\scripts\install_pc.ps1

# 5. 分辨率/DPI & 端到端状态验真
powershell -ExecutionPolicy Bypass -File .\scripts\verify_e2e.ps1
```

#### macOS Terminal (`zsh` / `bash`)
```bash
# 1. 输入通用密码 741258963 开启词典笔 ADB 并探测设备
bash ./scripts/check_adb.sh

# 2. 【必做】全量备份原厂分区与配置（生成 backups/SHA256SUMS.txt）
bash ./scripts/backup_factory.sh

# 3. 推送预编译固件与 HUD
bash ./scripts/flash_pen.sh

# 4. 安装 Host Bridge 依赖、下载 SenseVoice 模型、生成 START_VIBE_WAND.command 并部署插件
bash ./scripts/install_mac.sh

# 5. 一键跳转「辅助功能 / 设备控制和数据访问（macOS 27+）」，点左下角 + 仅添加当前宿主页（如 /Applications/Antigravity.app）后验真
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
bash ./scripts/verify_e2e.sh
```

---

## 目录结构

| 目录 / 文件 | 说明 |
| :--- | :--- |
| `skills/vibe-coding-wand-setup/` | 面向普通用户的跨平台 Antigravity 引导安装 Skill（含分步流程、按键表、排障手册） |
| `scripts/` | Windows (`*.ps1`) 与 macOS (`*.sh`) 探测/备份/刷写/安装/验真脚本 + `audit_oss_clean.py` |
| `prebuilt/aarch64-musl/` | 已编译校验的静态 ARM64 二进制 `vibewandd`、`penmoused` 及 `SHA256SUMS.txt` |
| `pen-daemon/` & `pen-mouse/` | 纯 Rust `std` 笔端守护进程与 `OV7251` 120fps 光学鼠标源码 |
| `pen-ui/` & `pen-scripts/` | `320×170` QtQuick 2.7 (`Main.qml` / `PetAvatar.qml`) 与无损双系统启动脚本 `dicpen` |
| `host-bridge/` | 跨平台守护服务（FastAPI + SenseVoice INT8 + Edge-TTS + Windows DPI v2 / UIA 1:1 审批同步 + macOS `pbcopy/osascript/CoreGraphics`） |
| `agy-hooks/` & `agy-plugin/` | 生命周期 Hooks、订阅额度追踪与 Antigravity SEP-1865 3D 侧边栏插件源码 |
| `sogou-revival/` | 搜狗停服协议逆向报告 [PROTOCOL_REPORT.md](./sogou-revival/PROTOCOL_REPORT.md) 与本地复活网关 |
| `docs/` | [ADB_UNLOCK_GUIDE.md](./docs/ADB_UNLOCK_GUIDE.md)、[RESTORE_GUIDE.md](./docs/RESTORE_GUIDE.md)、[MULTI_RESOLUTION_DPI.md](./docs/MULTI_RESOLUTION_DPI.md) |

---

## 开源许可
本项目源码采用 [MIT License](./LICENSE) 开源；附带的搜狗词典笔原厂交互与停服复活仅限个人自有设备学习与研究恢复。请勿提交个人设备产生的 `backups/` 镜像、`host-bridge/config.json` 或 API 密钥至公开仓库。
