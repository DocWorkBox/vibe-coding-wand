# 多分辨率、高分屏 (HiDPI) 与跨平台输入/审批架构说明

不同用户的显示环境涵盖 `1366×768`、`1920×1080`、`2560×1440`、`3840×2160`（4K）、带鱼屏、`100%–200%` Windows DPI 缩放、Apple Retina 显示屏以及多屏扩展桌面。`host-bridge/win_input.py` 针对 Windows 与 macOS 分别采用以下架构确保精确可控：

---

## 一、Windows 10 / 11：Per-Monitor DPI v2 + UIA 自适应锚点

1. **Per-Monitor DPI Awareness v2 统一物理坐标系**
   - `host-bridge` 加载 `win_input.py` 时即刻调用 `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)`（逐级兼容 `shcore.SetProcessDpiAwareness(2)` / `SetProcessDPIAware()`）；
   - 确保 `GetSystemMetrics`、`GetWindowRect`、`GetCursorPos` 与 `SetCursorPos` 全部以 **1:1 物理像素** 运行，与 PowerShell `UIAutomationClient.BoundingRectangle` 坐标零偏差对齐，不会在 4K 屏下点偏到任务栏。
2. **按比例缩放的 UIA 动态锚点（兼容多屏负数坐标）**
   - 每次归位实时查询 `Antigravity.exe` 窗口 `$winRect` 与聊天工具栏按钮高度 `$refBtnH`；
   - 按 `$uiScale = clamp($refBtnH / 30.0, 0.75, 2.5)` 动态计算工具栏上方 `26 * $uiScale` 像素输入区位置，并在 `$winRect` 内做上下左右安全边界限幅。
3. **前台焦点保护（Chromium `contenteditable` + 非编辑控件拦截）**
   - 编辑器/终端/输入框内原位直输不打扰；若焦点误停在截图或按钮上，UIA 自动归位 `Ask anything` 输入框后回车，无输入框则主动抑制回车（`auto_enter_suppressed`）。
4. **`WinSta0\Default` 交互桌面守护与 PC 端 1:1 审批同步**
   - MCP 插件通过 Explorer COM (`Shell.Application`) / `pythonw.exe` 在真实用户桌面拉起 `host-bridge`；
   - 运行时仅由 PC 端 Antigravity 自身的 Turbo/Ask 策略决定是否需要审批：`host-bridge` 轮询 UIA 检测真实成对审批卡片（`Allow / Run / Accept` + `Reject / Deny / Cancel`），1:1 镜像到笔端屏幕，点击笔端按钮即驱动 UIA `InvokePattern`（或边界校验后的 DPI v2 点击）操作 PC 端对应按钮；若用户先在 PC 端处理完毕，笔端弹窗自动消隐。

---

## 二、macOS (Apple Silicon / Intel)：Retina 逻辑坐标系 + Accessibility

1. **原生无缩放畸变的坐标模型**
   - macOS CoreGraphics (`CGEventCreateMouseEvent` / `CGEventGetLocation` / `CGEventPost`) 原生工作在 **Retina 逻辑点（Points）** 上，无论 1x 外接屏、2x Retina 内建屏还是双屏拼接，相对位移都由 WindowServer 统一映射，不会出现 Win32 的 DPI 缩放撕裂。
2. **零额外依赖的剪贴板与快捷键输入**
   - 识别完成后通过 `pbpaste` 无损备份剪贴板 → `pbcopy` 写入 UTF-8 文本 → `osascript` 发送 `System Events` `Cmd+V` 与可选 `Return` → 恢复原剪贴板。
3. **macOS 权限与功能边界说明**
   - 需在 **「系统设置 → 隐私与安全性 → 辅助功能」**（**macOS 27+ 已更名为「设备控制和数据访问」**，快捷跳转：`open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"`）点击左下角 **`+`** 手动添加**当前启动 Host Bridge 的 1 个宿主应用**（如从 Antigravity 侧边栏启动则仅加正在运行的 `/Applications/Antigravity.app`，Python 子进程自动继承 TCC 权限；注意避开同名变体如 `Antigravity 中文.app`）；
   - 无线连接以 **同一局域网 Wi-Fi（UDP 8767 自动发现 + TCP 8766 + UDP 8768 笔鼠）** 为主力；
   - PC 端 UIA 审批卡片 1:1 镜像与 WASAPI Voice Mode 实时音频回环为 Windows 专属增强，在 macOS 下 Antigravity 审批由原生桌面界面直接完成，笔端专注语音写码、Agent 对话、光学笔鼠与状态同步，**不存在虚假抢弹审批**。
