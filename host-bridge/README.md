# Vibe Coding Wand — Windows Host Bridge (`host-bridge`)

Windows 11 电脑端无线桥接守护服务、本地极速离线语音识别引擎、连续多轮智能体语音对话、微距摄像头光学笔鼠接收器与本地 Web 控制台。

## 端口与协议矩阵

| 通道 | 监听地址 | 协议 | 说明 |
| --- | --- | --- | --- |
| **HTTP 控制面 & Hooks 接口** | `127.0.0.1:8765` | HTTP / WS | 本地浏览器控制台 (`GET /`, `WS /ws/console`) 与 `agy-integration` 接口 (`/api/status`, `/api/state`, `/api/approval`) |
| **笔端主控 NDJSON 网关** | `0.0.0.0:8766` | TCP (16MB 行缓冲) | 同时承接 USB `adb reverse tcp:8766 tcp:8766`、家庭路由器 Wi-Fi 局域网与移动热点连接 |
| **局域网零配置自动发现** | `0.0.0.0:8767` | UDP 广播响应 | 收到 `{"magic":"VIBEWAND_DISCOVER"}` 立即回复 `{"magic":"VIBEWAND_HOST","port":8766}` |
| **极速光学笔鼠接收器** | `0.0.0.0:8768` | UDP (+ TCP/BT 透传兼容) | 接收 `penmoused` 光流帧 `{"t":"m","active":true,"dx":...,"dy":...,"lb":...,"rb":...,"click":...,"wheel":...}`，零延迟调用 `user32.SendInput` |
| **蓝牙经典串口 SPP** | Channel `1` | `AF_BLUETOOTH` / `BTPROTO_RFCOMM` | 配置词典笔蓝牙 MAC 后，无 Wi-Fi/USB 时自动重连走完全一致的 NDJSON 消息 |

## 快速启动

```bat
start_wand_host.bat
```

或手动运行：

```powershell
python -X utf8 -u main.py --with-sogou-revival --open-browser
```

## 自测脚本

```powershell
python -X utf8 -u self_test.py
```
