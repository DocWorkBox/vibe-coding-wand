# 搜狗糖猫词典笔 S10 (`TR205` / `TMOS 1.5.1`) 停服云端协议逆向与本地复活报告

> [!IMPORTANT]
> 本报告基于对词典笔原厂只读提取产物（`/oem/bin/dicpen` 64位 ARM ELF、内嵌 Qt QRC/zlib 压缩 QML 页面、`/oem/etc/sogou/*`、`/oem/lib/libdicteemo.so`、`/oem/lib/libtranslate.so` 及 `/userdata/log/dic.log*` 历史日志）的静态指令级分析编写，旨在为自有硬件提供 100% 兼容的本地自建替代服务（`sogou_revival_server.py`）。

---

## 1. 原厂端云架构总览（离线能力 vs 停服云端能力）

通过对 `/oem/bin/dicpen`、`/oem/bin/sgxserver` 及动态库的符号与调用链分析，糖猫词典笔 S10 的功能按离线与在线严格划分为两层：

| 功能模块 | 运行位置 | 核心组件 / 接口 | 停服影响 |
| :--- | :--- | :--- | :--- |
| **扫描查词 / 整句翻译** | **100% 本机离线** | OCR 走 `/tmp/sgxserver.socket`；词库走 `/aidata/dictionary/`；离线机器翻译走 `/oem/lib/libtranslate.so` (`DicTranslator` + `/aidata/machine_translate/data/`) | **不受影响**（离线可用） |
| **中英查词发音 / 离线 TTS** | **100% 本机离线** | 单词录播走 `/audiodata/*.mp3`；离线中英合成走 `/tmp/sgxserver.socket.tts`（思思女声）与 `.tts_en`；`/oem/lib/libdicteemo.so` 提供本地音频前端处理 | **不受影响**（离线可用） |
| **Wi-Fi 联网可用性探测** | **云端 HTTP** | `WifiPortal::portalAuthRequest` 每秒轮询 `http://test01.iot.sogou.com/tr/wifi/test.do` | **已停服！导致 `globalManager.netAvailable` 恒为 `false`，直接锁死「问百科」与「对话翻译」入口** |
| **知音云鉴权与设备同步** | **云端 HTTP** | `ApiManager` 请求 `http://tr.teemo.cn/api/token/zhiyin`、`/free/common/time` 等 | **已停服！无法获取 Bearer Token** |
| **在线流式语音识别 (ASR)** | **云端 WSS** | `WebsocketAsr` 连接 `wss://api.zhiyin.sogou.com/wss/asr/v1/streaming_recognize`（问百科与对话翻译共用） | **已停服！无法语音转文字** |
| **AI问答（「问百科」）** | **云端 HTTP + HTTPS** | 问答走 `http://tr.teemo.cn/api/little/timo/qa`；回答朗读走 `https://api.zhiyin.sogou.com/apis/tts/v1/synthesize` | **已停服！** |
| **63 语种「对话翻译」** | **云端 HTTPS** | 翻译走 `https://api.zhiyin.sogou.com/apis/mt/v1/translate_text`；译文朗读走 `https://api.zhiyin.sogou.com/apis/tts/v1/synthesize` | **已停服！** |

---

## 2. 停服域名清单与端口映射

原厂 `/oem/bin/dicpen` 硬编码了以下 4 组线上域名（测试开关文件 `/oem/etc/sogou/test_env` 不存在时均走正式域名）：

1. **`test01.iot.sogou.com:80`（HTTP）**
   - 作用：Wi-Fi Captive Portal 与互联网连通性秒级探测（`src/wifi/src/wifiportal.cpp`）。
2. **`tr.teemo.cn:80`（HTTP，测试环境为 `test01.tr.teemo.cn`）**
   - 作用：糖猫设备激活、时间同步、多语种配置拉取、**知音云 Token 签发**、**AI问答（「问百科」）**。
3. **`api.zhiyin.sogou.com:443`（HTTPS / WSS）**
   - 作用：搜狗知音云 **WebSocket 流式语音识别（ASR）**、**对话翻译（MT）**、**多语种及百科语音合成（TTS）**（注：二进制内同时编译了 gRPC 类 `OnlineStreamingAsr`，但 `RecorderManager` 构造函数 `0x4dfbfc` 实际实例化并绑定的是基于 Qt `QWebSocket` 的 `WebsocketAsr`）。
4. **`dict.thanos.sogou:80`（HTTP，预发为 `dict.pre.thanos.sogou`）**
   - 作用：ASR 热词拉取 `/free/asr/hot/words`。

---

## 3. 请求头、签名算法与 TLS 证书校验机制

### 3.1 `tr.teemo.cn` 公共请求头与 `x-sig` 签名算法
在 `ApiManager::setCommonHeader` (`0x473b48`) 与 `RequestUrl::getSig` (`0x5ed994..0x5edc90`) 中：
- **URL 自动附加参数**：`timestamp=<当前毫秒时间戳>`
- **HTTP Headers**：
  - `x-sn`: 设备序列号（如 `6015060610134991`，来自 `/oem/bin/rk_sn read`）
  - `x-ssn`: `<key_index>,<Base64(AES_Encrypt(sn))>`
  - `x-local`: `zh-CN`
  - `x-token`: 用户登录 Token（未绑定账号时为空）
  - `x-sig`: **MD5 请求签名**，计算公式如下：
    1. 将所有查询参数存入 `std::map<std::string, std::string>`（按参数名 ASCII 字典序升序排列）；
    2. 对每个键和值执行 URL 编码（`UrlEncoder::encode`），拼接为 `k1=v1&k2=v2...`；
    3. 在末尾直接追加硬编码盐值 **`a54dc7304e69e236b9c63e9723214a76`**（位于 `.rodata` `0x5edc6c`）；
    4. 计算 UTF-8 字节流的 32 位小写十六进制 **MD5** 值。
- **统一响应信封**（`ApiManager::handleRecvData` `0x4736e0`）：
  - HTTP 状态码必须为 `200`，JSON 顶层检查 `code == 200`（`CMP w21, #200`）：
    ```json
    {
      "code": 200,
      "msg": "success",
      "data": {}
    }
    ```

### 3.2 `api.zhiyin.sogou.com` 知音云鉴权请求头
在 `ApiManager::requestZhiYinApi` (`0x476ef8`) 与 `WebsocketAsr::open` (`0x43ca48`) 中，所有 HTTPS 与 WSS 握手均携带以下 3 个 Header：
- `Appid: 1ZvDxLxbDyeZobzDn6QjxhZyToR`（硬编码常量）
- `Authorization: Bearer <token>`（`<token>` 由 `http://tr.teemo.cn/api/token/zhiyin` 签发并缓存至 `endTime`）
- `Uuid: <device_sn>`

### 3.3 TLS 证书校验分析与本地自签 CA 信任方案
1. 静态扫描 `/oem/bin/dicpen` 全量 `.rodata` 与资源段确认：**二进制内嵌 PEM 证书数量为 `0`（无 Certificate Pinning 公钥固定）**。
2. `HttpRequest::perform` (`libcurl`) 与 Qt5 `QWebSocket` (`libQt5Network.so` -> OpenSSL) 均使用系统默认信任库：
   - CA Bundle 文件：`/etc/ssl/certs/ca-certificates.crt`
   - OpenSSL Hash 目录：`/etc/ssl/certs/<subject_hash>.0`（及兼容旧版 `<subject_hash_old>.0`）
3. **本地透明信任方案**：
   - 使用 `generate_certs.py` 生成本地专用开发根证书 `VibeWand Local Revival Root CA`（`certs/revival_root_ca.pem`）及包含上述全部域名与宿主机局域网 IP SAN 的服务端证书（`certs/server_cert.pem`，有效期 825 天）；
   - 将根证书追加至词典笔 `/etc/ssl/certs/ca-certificates.crt` 并同步放置 `/etc/ssl/certs/<hash>.0`，即可让 `libcurl` 与 `QWebSocket` 100% 通过标准 TLS 校验。

---

## 4. 核心业务接口协议详述

### 4.1 联网状态解锁：`GET http://test01.iot.sogou.com/tr/wifi/test.do`
- **逆向关键点**（`WifiPortal::portalAuthRequest` `0x536d90..0x537050`）：
  - 若请求失败（如域名停服），打日志 `portal auth get result 3 -> Internet unavailable`，置 `globalManager.netAvailable = false`；
  - 若返回 `HTTP 200` 但 `Location` 头不匹配预期，会被判定为酒店/校园网认证劫持（`redirect 200` -> 弹出 `showWeb` 登录窗）；
  - **当返回 `HTTP 204 No Content`（`200..299` 且 `!= 200`）时**，指令在 `0x536e54` 直接落入 `Internet available` 分支并调用 `WifiPortal::isInternetAvailble(true)`，1 秒内点亮词典笔联网状态并触发 `InitManager::netAvailableProc()`！

### 4.2 知音云令牌签发：`GET|POST http://tr.teemo.cn/api/token/zhiyin`
- **解析函数**：`ApiManager::requestZhiYinToken` (`0x475db8`)
- **响应格式**：
  ```json
  {
    "code": 200,
    "msg": "success",
    "data": {
      "beginTime": 1765000000000,
      "endTime": 1765086400000,
      "token": "vibewand-local-zhiyin-token-v1"
    }
  }
  ```

### 4.3 在线流式语音识别：`WSS wss://api.zhiyin.sogou.com/wss/asr/v1/streaming_recognize`
- **客户端实现**：`WebsocketAsr` (`0x43bff8..0x43ea50`)，由 `RecorderManager` 驱动，同时服务于「问百科」(`AsrVpaMode`, `single_utterance: true`) 和「对话翻译」(`AsrTransMode`, 长按音量上/下键对讲，`single_utterance: false`)。
- **帧交互状态机**：
  1. **连接建立 (`onConnected`)**：客户端发送 WebSocket Ping，随后调用 `sendConfig()` 发送第 1 帧 **Text JSON**：
     ```json
     {
       "config": {
         "encoding": "LINEAR16",
         "sample_rate_hertz": 16000,
         "profanity_filter": true,
         "language_code": "zh-cmn-Hans-CN",
         "speech_contexts": [{"phrases": ["..."]}]
       },
       "single_utterance": true,
       "interim_results": true
     }
     ```
  2. **音频流上行 (`writeAudioData`)**：客户端持续发送 **Binary WebSocket Frames**，载荷为裸 `16000Hz, 16-bit signed little-endian, 单声道 PCM (S16_LE)` 字节流。
  3. **客户端主动结束 (`WebsocketAsr::close` `0x43c630`)**：在对话翻译松开按键时，客户端发送一帧 **Text JSON** `"{}"` 表示音频发送完毕（注意：客户端此时不立即断开底层连接，而是等待服务端返回最终识别结果并触发断开）。
  4. **服务端识别结果下行 (`onTextReceived` `0x43e1e0`)**：
     - 中间结果 / 最终结果帧：
       ```json
       {
         "results": [
           {
             "alternatives": [{"transcript": "为什么天空是蓝色的"}],
             "is_final": true
           }
         ]
       }
       ```
     - 单句语音结束事件帧（客户端在 `AskWikiPage` 点击说话模式下依赖服务端 VAD 检测静音后主动下发此帧）：
       ```json
       {
         "speech_event_type": "END_OF_SINGLE_UTTERANCE"
       }
       ```
     - 客户端收到 `END_OF_SINGLE_UTTERANCE`（或服务端主动关闭 WebSocket）后触发 `onDisconnected()` -> 发射 `asrStoped()` 信号，驱动 QML 进入问答请求或翻译请求阶段。

### 4.4 AI问答（「问百科」）：`GET|POST http://tr.teemo.cn/api/little/timo/qa`
- **解析与渲染链**：`ApiManager::requestTeemoQA` (`0x47bb38`) -> `WikiManager` -> `AskWikiPage.qml` / `QuestionComponent.qml` / `AnswerComponent.qml`。
- **请求参数**：`query_text=<用户提问文本>`（支持 Query 参数或 POST 表单/JSON）。
- **关键响应契约**（极易踩坑点）：
  - `ApiManager::requestTeemoQA` 在 `0x47bd3c` 对 `data["answer"]` 调用了 `QJsonValue::toObject()`！因此 **`data.answer` 必须是一个 JSON 对象（绝不能是纯字符串）**，且内部必须包含 `"answer_text"` 字段供 `QuestionComponent.qml` 调用 `wikiManager.synthesizeText(answer.answer_text)` 朗读！
  - `AnswerComponent.qml` 支持三种 `intention` 卡片样式：
    1. **`ENCYCLOPEDIA`（百科圆角卡片，底部带 `- 搜狗百科` 角标）**：
       ```json
       {
         "code": 200,
         "msg": "success",
         "data": {
           "query_text": "为什么天空是蓝色的",
           "intention": "ENCYCLOPEDIA",
           "answer": {
             "answer_text": "太阳光进入大气层后，波长较短的蓝光更容易被空气分子散射，所以晴朗的天空看起来是蓝色的。"
           }
         }
       }
       ```
    2. **`WEATHER`（天气温度专属排版卡片）**：
       ```json
       {
         "code": 200,
         "msg": "success",
         "data": {
           "query_text": "今天天气怎么样",
           "intention": "WEATHER",
           "answer": {
             "current_temperature": "22",
             "corresponding_date": "今天",
             "weather_description": "晴间多云",
             "min_temperature": "17",
             "max_temperature": "25",
             "air_quality_index_grade": "优",
             "answer_text": "今天晴间多云，气温17到25摄氏度，当前22摄氏度，空气质量优。"
           }
         }
       }
       ```
    3. **`CHAT`（日常闲聊分割线排版）**：结构同 `ENCYCLOPEDIA`，`"intention": "CHAT"`。

### 4.5 对话翻译：`POST https://api.zhiyin.sogou.com/apis/mt/v1/translate_text`
- **解析函数**：`ApiManager::requestTranslateText` (`0x477d90`) -> `DialogueTransManager::handleTranslateText` (`0x44cef0`)。
- **请求 JSON**：
  ```json
  {
    "config": {
      "source_language_code": "zh-cmn-Hans-CN",
      "target_language_code": "en-US"
    },
    "text": "你好，很高兴认识你"
  }
  ```
- **响应 JSON**（HTTP 200，无 `code/data` 外层包装）：
  ```json
  {
    "translated_text": "Hello, nice to meet you!"
  }
  ```
  收到译文后，`DialogueTransManager` 自动在后台线程池调用 `startSynthesizeText` 合成译文语音并播放。

### 4.6 在线语音合成：`POST https://api.zhiyin.sogou.com/apis/tts/v1/synthesize`
- **解析函数**：`ApiManager::requestSynthesizeText` (`0x478318..0x478a10`)，同时被 `WikiManager`（保存为 `/tmp/wiki_tmp.mp3`）与 `DialogueTransManager`（保存为 `/userdata/tmp/trans_files/yyyyMMddhhmmss.mp3`）调用。
- **请求 JSON**：
  ```json
  {
    "config": {
      "audio_config": {
        "audio_encoding": "MP3",
        "pitch": 1.0,
        "volume": 1.0,
        "speaking_rate": 1.0
      },
      "voice_config": {
        "language_code": "zh-cmn-Hans-CN",
        "speaker": "female"
      }
    },
    "input": {
      "text": "你好！"
    }
  }
  ```
- **关键响应格式**：
  - 在 `0x478830..0x478870` 中，客户端对响应体调用 `QJsonDocument::fromJson(rspBytes)`：若解析为 JSON 对象（例如报错 `{"status": 401}`），则判定为失败；**只有当响应体无法被解析为 JSON（即直接返回裸二进制 MP3 音频流 `Content-Type: audio/mpeg`）时，函数返回 `0`（成功）并将 `rspBytes` 原样落盘为 `.mp3` 播放**！

---

## 5. 本地复活网关架构与一键部署指南

```mermaid
flowchart LR
    Pen["糖猫词典笔 S10 (/oem/bin/dicpen)"]
    Hosts["/etc/hosts + Revival Root CA"]
    GW["sogou_revival_server.py (HTTP :80/:8780 + HTTPS/WSS :443/:8783)"]
    ASR["SenseVoiceSmall (int8) / faster-whisper"]
    LLM["Gemini / OpenAI / 本地百科+计算+诗词引擎"]
    TTS["Edge-TTS 多语种神经语音 / Windows SAPI+FFmpeg 离线兜底"]

    Pen --> Hosts --> GW
    GW --> ASR
    GW --> LLM
    GW --> TTS
```

### 5.1 启动电脑端复活服务
- **随 `host-bridge` 自动伴随启动**（推荐）：
  `start_wand_host.bat` 已默认携带 `--with-sogou-revival`，会自动拉起 `sogou_revival_server.py` 并共享 `host-bridge/config.json` 中的 API Key 与音色配置。
- **独立启动**：
  ```powershell
  python -X utf8 -u sogou-revival/sogou_revival_server.py
  ```
  默认同时监听 `8780` / `80` (HTTP) 与 `8783` / `443` (HTTPS/WSS)。

### 5.2 词典笔端路由与证书激活（供验证与部署使用）
`pen_revival_ctl.py` 提供了幂等备份、写入与一键无损还原能力（首次执行自动备份原厂文件至 `/userdata/vibewand/factory_net_bak/`）：

- **方式 A：局域网 Wi-Fi 纯无线复活（推荐，拔掉 USB 线亦可随处使用）**
  ```powershell
  python -X utf8 -u sogou-revival/pen_revival_ctl.py --enable-lan
  ```
- **方式 B：USB `adb reverse` 隧道复活（不依赖局域网 80/443 端口）**
  ```powershell
  python -X utf8 -u sogou-revival/pen_revival_ctl.py --enable-usb
  ```
- **查看状态 / 一键恢复原厂净配置**：
  ```powershell
  python -X utf8 -u sogou-revival/pen_revival_ctl.py --status
  python -X utf8 -u sogou-revival/pen_revival_ctl.py --disable
  ```
