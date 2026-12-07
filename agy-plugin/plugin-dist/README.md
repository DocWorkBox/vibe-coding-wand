# Vibe 魔棒 (Vibe Coding Wand) — Antigravity 原生插件

将**搜狗糖猫词典笔 S10 (`TR205`)** 打造为与 Antigravity 深度联动的 **Vibe Coding 语音魔棒 + 压感光学笔鼠 + 触控安全审批器**。

## 包含组件

1. **原生双入口 MCP App 控制台 (`wand_console` -> `vibe-coding-wand_wand_console`)**
   - **左侧全局边栏 (`global`)**：点击左侧栏 **「Vibe 魔棒」** 即可全屏打开全景控制台。
   - **右侧辅助分栏 (`aux_pane`)**：点击右侧分栏 `+` 菜单选择 **「Vibe 魔棒」**，或在对话中调用 `open_wand_console`，即可在编码同时侧栏查看桌宠 **「小反 Agy」** 实时状态、切换 TTS 音色（思思离线 `<50ms` / 桌宠元气少女·晓伊 / 晓晓 / 云希 / 晓北）、监控 SenseVoice 极速离线 ASR 耗时、校准订阅剩余额度以及直接批准/拦截危险命令。
2. **生命周期审批与额度追踪 Hooks (`hooks.json`)**
   - 内置挂载 `PreInvocation`、`PreToolUse (*)`、`PostToolUse (*)` 与 `Stop` 事件。
   - 魔棒离线时 `<150ms` 无感放行回退原生界面；魔棒在线时遇到高危/越狱命令自动在词典笔触控屏与插件面板同步弹出审批卡片，任务完成时自动提取摘要语音播报。
