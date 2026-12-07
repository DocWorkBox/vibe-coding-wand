# `penmoused` — 120fps Optical Stylus Mouse Engine (`pen-mouse`)

Turns the Sogou S10 (`TR205`, Rockchip RK3326 `aarch64`) OCR macro scanner head, dual side macro LEDs, and microswitch into a high-precision **120Hz Global-Shutter Optical Stylus Mouse** (`0` third-party Cargo dependencies, 100% static `aarch64-unknown-linux-musl` binary).

## Verified Hardware Parameters (Probed Read-Only on Real `TR205`)

| Component | Device / Sysfs Node | Probed Hardware Spec |
|---|---|---|
| **Macro Image Sensor** | `/dev/v4l-subdev2` (`m00_b_ov7251 2-0060`) | **OmniVision OV7251** Global-Shutter Monochrome `640×480` @ **119.11 fps** (`48 MHz` pixel clock, ~`1.03 ms` crisp exposure) |
| **ISP Capture Node** | `/dev/video0` (`rkisp1_mainpath`) | `V4L2_CAP_VIDEO_CAPTURE_MPLANE` (`type=9`, 1 plane), `'NV12'` (`128×96` luma + UV = `18,432` B/frame), fallback `/dev/video1` (`rkisp1_selfpath`, `'GREY'`/`'NV12'`) |
| **Pen-Tip Optical Window Crop** | `VIDIOC_S_SELECTION` (`V4L2_SEL_TGT_CROP`) | `left=196, top=200, width=256, height=192` on `640×480` sensor (2× ISP hardware downscale to `128×96`) |
| **Sensor Mounting Orientation** | Calibrated vs `dicpen` (`rotation: 90`) | Rotated **90° CW** (`swap_xy = true, invert_x = true, invert_y = false`, live hot-reloadable in `/userdata/vibewand/mouse_config.json`) |
| **Pen-Tip Fill Light (LED)** | `/sys/class/leds/camera-led/brightness` | Software-controlled (`0..255`, `trigger=[none]`), auto-lit (`210`) on `KEY_CAMERA` press and shut off (`0`) immediately on release & `SIGINT`/`SIGTERM` |
| **Hardware Inputs** | `/dev/input/event3`, `event0`, `event2`, `event1` | `event3`: Pen-Tip `KEY_CAMERA (212)`; `event0`: `KEY_POWER (116)`; `event2`: `KEY_VOLUMEUP (115)` / `KEY_VOLUMEDOWN (114)`; `event1`: `cst3xx` Multi-Touch Protocol B (`ABS_MT_POSITION_X=53`, `ABS_MT_POSITION_Y=54`) |

## Ergonomic Gestures & Button Mapping

1. **Move Cursor**: Hold pen-tip microswitch (`KEY_CAMERA = 212`) against desk surface and slide -> streams real-time 120Hz `(dx, dy)` relative motion.
2. **Left Mouse Button (Dual Coexisting Modes)**:
   - **Double-Tap Pen Tip** (`< 320ms` interval):
     - Quick release (`<= 250ms`) -> Left Click (`click: "left"`).
     - Hold second tap `> 250ms` and slide -> Left Button Drag (`lb: 1`), release pen tip -> Left Button Up (`lb: -1`).
   - **Stylus Side `Vol+ (115)`** while pen tip is pressed -> `lb: 1` on press, `lb: -1` on release (zero-jitter precision click & box-selection drag).
3. **Right Mouse Button (Dual Coexisting Modes)**:
   - **Short press `Power (116)`** while in mouse mode (or within `800ms` after lifting pen tip) -> Right Click (`click: "right"`).
   - **Short press Side `Vol- (114)`** while in mouse mode -> Right Click (`click: "right"`).
4. **Touchscreen Scroll Wheel**: Slide finger on `event1` touchscreen while pen tip is pressed -> Mouse Wheel (`wheel`).

## Wire Protocol (`UDP :8768` + Local `:18768` USB/BT Relay)

- Sends compact JSON directly to `host-bridge` UDP `:8768` (syncing verified Wi-Fi IP from `/tmp/vibewand_host.ip` or UDP `:8767` `VIBEWAND_DISCOVER` / `/userdata/vibewand/config.json`) AND synchronously forwards to `127.0.0.1:18768` so `vibewandd` relays seamlessly over USB (`adb reverse`) and Bluetooth RFCOMM Channel 1:

```json
{"t":"m","active":true,"dx":4,"dy":-2,"lb":0,"rb":0,"click":"","wheel":0}
```

## Build & Verify Commands

```powershell
# Run host unit tests (optical flow pyramid/diamond SAD, gesture state machine, MT touch, wire JSON)
cargo test

# Cross-compile static aarch64 binary for RK3326 Linux
cargo build --release --target aarch64-unknown-linux-musl

# Hardware probe on pen (1s V4L2 + camera-led + FPS + SQUAL test)
# /userdata/vibewand/penmoused --probe
```
