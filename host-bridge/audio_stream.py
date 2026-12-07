# -*- coding: utf-8 -*-
"""
Low-Latency Windows WASAPI Loopback -> 16kHz Mono S16_LE PCM -> UDP :8769 Audio Streamer.

Streams real-time PC audio (e.g. Antigravity native Voice Mode via Default Output or
Steam Streaming Speakers / virtual audio device) directly to the Vibe Coding Wand speaker
in 20ms (640-byte) UDP packets (<40ms end-to-end latency).

Per #127 / #128 contract:
- Host sends clean full-scale 16kHz mono S16_LE PCM (640 bytes/packet);
- Pen applies its own AtomicU8 speaker_volume perceptual curve (no double attenuation).
"""

from __future__ import annotations

import base64
import math
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

TARGET_SAMPLE_RATE = 16000
FRAME_SAMPLES = 320  # 20ms @ 16kHz (UDP :8769)
FRAME_BYTES = FRAME_SAMPLES * 2  # 640 bytes (S16_LE mono)
BT_FRAME_SAMPLES = 960  # 60ms @ 16kHz (Bluetooth RFCOMM pcm_chunk)
BT_FRAME_BYTES = BT_FRAME_SAMPLES * 2  # 1920 bytes (S16_LE mono)
DEFAULT_AUDIO_UDP_PORT = 8769


def chunk_pcm_for_bt_rfcomm(pcm_buf: bytearray) -> List[Dict[str, Any]]:
    """Drain complete 60ms (1920-byte) 16kHz mono S16_LE frames into BT RFCOMM pcm_chunk dicts."""
    frames: List[Dict[str, Any]] = []
    while len(pcm_buf) >= BT_FRAME_BYTES:
        raw = bytes(pcm_buf[:BT_FRAME_BYTES])
        del pcm_buf[:BT_FRAME_BYTES]
        frames.append(
            {
                "type": "pcm_chunk",
                "audio_b64": base64.b64encode(raw).decode("ascii"),
            }
        )
    return frames


def resample_to_16k_mono_s16le(
    raw_bytes: bytes,
    src_rate: int,
    src_channels: int,
    is_float32: bool = False,
) -> bytes:
    """Vectorized numpy downmix to mono + linear resample to 16kHz S16_LE PCM."""
    if not raw_bytes or src_rate <= 0 or src_channels <= 0:
        return b""

    if is_float32:
        arr = np.frombuffer(raw_bytes, dtype=np.float32)
        if arr.size == 0:
            return b""
        if src_channels > 1:
            n = (arr.size // src_channels) * src_channels
            arr = arr[:n].reshape(-1, src_channels).mean(axis=1)
        mono = np.clip(arr, -1.0, 1.0)
    else:
        arr = np.frombuffer(raw_bytes, dtype="<i2").astype(np.float32) / 32768.0
        if arr.size == 0:
            return b""
        if src_channels > 1:
            n = (arr.size // src_channels) * src_channels
            arr = arr[:n].reshape(-1, src_channels).mean(axis=1)
        mono = arr

    if src_rate != TARGET_SAMPLE_RATE and mono.size > 1:
        out_len = max(1, int(round(mono.size * (TARGET_SAMPLE_RATE / float(src_rate)))))
        x_old = np.linspace(0.0, 1.0, mono.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
        mono = np.interp(x_new, x_old, mono).astype(np.float32)

    pcm16 = np.clip(np.round(mono * 32767.0), -32768.0, 32767.0).astype("<i2")
    return pcm16.tobytes()


def list_wasapi_loopback_devices() -> List[Dict[str, Any]]:
    """Enumerate all Windows WASAPI Loopback output devices via PyAudioWPatch."""
    try:
        import pyaudiowpatch as pyaudio
    except ImportError:
        return []

    devices: List[Dict[str, Any]] = []
    pa = None
    try:
        pa = pyaudio.PyAudio()
        default_loop_idx = -1
        try:
            default_loop = pa.get_default_wasapi_loopback()
            if isinstance(default_loop, dict):
                default_loop_idx = int(default_loop.get("index", -1))
        except Exception:
            default_loop_idx = -1

        for dev in pa.get_loopback_device_info_generator():
            idx = int(dev.get("index", -1))
            raw_name = str(dev.get("name", "")).strip()
            clean_name = raw_name.replace("[Loopback]", "").strip()
            devices.append(
                {
                    "index": idx,
                    "name": clean_name or raw_name,
                    "raw_name": raw_name,
                    "sample_rate": int(round(float(dev.get("defaultSampleRate", 48000)))),
                    "channels": int(dev.get("maxInputChannels", 2) or 2),
                    "is_default": idx == default_loop_idx,
                }
            )
    except Exception:
        return []
    finally:
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass
    return devices


class WandAudioStreamer:
    """Thread-safe WASAPI Loopback -> UDP :8769 or Bluetooth RFCOMM pcm_chunk 16kHz S16_LE streamer."""

    def __init__(
        self,
        udp_port: int = DEFAULT_AUDIO_UDP_PORT,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.udp_port = int(udp_port)
        self.on_log = on_log
        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self.active: bool = False
        self.transport_mode: str = "udp"  # "udp" | "bt_rfcomm"
        self.target_ip: str = ""
        self.device_name: str = ""
        self.packets_tx: int = 0
        self.last_error: str = ""
        self._cached_devices: List[Dict[str, Any]] = []
        self._devices_ts: float = 0.0

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def get_devices(self, refresh: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if refresh or not self._cached_devices or (now - self._devices_ts) > 20.0:
            self._cached_devices = list_wasapi_loopback_devices()
            self._devices_ts = now
        return list(self._cached_devices)

    def get_status(self, refresh_devices: bool = False) -> Dict[str, Any]:
        with self._lock:
            return {
                "active": self.active,
                "transport": self.transport_mode,
                "device": self.device_name,
                "target_ip": self.target_ip,
                "udp_port": self.udp_port,
                "packets_tx": self.packets_tx,
                "last_error": self.last_error,
                "devices": self.get_devices(refresh=refresh_devices),
            }

    def start(
        self,
        target_ip: str = "",
        device_name: str = "default",
        transport: str = "udp",
        bt_send_cb: Optional[Callable[[Dict[str, Any]], bool]] = None,
    ) -> Dict[str, Any]:
        mode = "bt_rfcomm" if str(transport or "udp").lower() == "bt_rfcomm" else "udp"
        ip = (target_ip or "").strip()
        if mode == "udp" and not ip:
            self.last_error = "no_target_pen_ip"
            return {"ok": False, "reason": "no_target_pen_ip", **self.get_status()}
        if mode == "bt_rfcomm" and bt_send_cb is None:
            self.last_error = "no_bt_send_callback"
            return {"ok": False, "reason": "no_bt_send_callback", **self.get_status()}

        with self._lock:
            if self.active:
                self.stop()

            self._stop_evt.clear()
            self.transport_mode = mode
            self.target_ip = ip if mode == "udp" else "bt_rfcomm"
            self.device_name = (device_name or "default").strip()
            self.packets_tx = 0
            self.last_error = ""

            started_evt = threading.Event()
            start_result: Dict[str, Any] = {"ok": False, "reason": "startup_timeout"}

            self._thread = threading.Thread(
                target=self._capture_loop,
                args=(ip, self.device_name, mode, bt_send_cb, started_evt, start_result),
                name="vibewand-audio-stream",
                daemon=True,
            )
            self._thread.start()

        started_evt.wait(timeout=3.0)
        return {**start_result, **self.get_status()}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self._stop_evt.set()
            thr = self._thread
            self._thread = None
            self.active = False

        if thr is not None and thr.is_alive():
            thr.join(timeout=1.5)
        self._log("Real-time WASAPI audio stream stopped")
        return {"ok": True, **self.get_status()}

    def _capture_loop(
        self,
        target_ip: str,
        requested_device: str,
        transport_mode: str,
        bt_send_cb: Optional[Callable[[Dict[str, Any]], bool]],
        started_evt: threading.Event,
        start_result: Dict[str, Any],
    ) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError as exc:
            self.last_error = f"PyAudioWPatch not installed: {exc}"
            start_result.update({"ok": False, "reason": self.last_error})
            started_evt.set()
            return

        pa = None
        stream = None
        udp_sock = None
        try:
            pa = pyaudio.PyAudio()
            chosen_dev = None
            req_l = (requested_device or "default").strip().lower()

            if req_l and req_l != "default":
                for dev in pa.get_loopback_device_info_generator():
                    nm = str(dev.get("name", "")).lower()
                    if req_l in nm:
                        chosen_dev = dev
                        break
            if chosen_dev is None:
                chosen_dev = pa.get_default_wasapi_loopback()

            if not isinstance(chosen_dev, dict):
                self.last_error = "no_wasapi_loopback_device"
                start_result.update({"ok": False, "reason": self.last_error})
                started_evt.set()
                return

            dev_idx = int(chosen_dev["index"])
            src_rate = int(round(float(chosen_dev.get("defaultSampleRate", 48000))))
            src_channels = max(1, int(chosen_dev.get("maxInputChannels", 2) or 2))
            actual_name = str(chosen_dev.get("name", "")).replace("[Loopback]", "").strip()
            self.device_name = actual_name or str(chosen_dev.get("name", ""))

            # ~20ms source chunk size for minimal capture latency
            frames_per_buffer = max(256, int(round(src_rate * 0.02)))
            if transport_mode == "udp":
                udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            pcm_buf = bytearray()

            def _audio_cb(in_data, _frame_count, _time_info, _status):
                if self._stop_evt.is_set():
                    return (None, pyaudio.paComplete)
                if in_data:
                    converted = resample_to_16k_mono_s16le(
                        in_data, src_rate=src_rate, src_channels=src_channels, is_float32=False
                    )
                    if converted:
                        pcm_buf.extend(converted)
                        if transport_mode == "bt_rfcomm" and bt_send_cb is not None:
                            for frame in chunk_pcm_for_bt_rfcomm(pcm_buf):
                                try:
                                    if bt_send_cb(frame):
                                        self.packets_tx += 1
                                except Exception:
                                    pass
                        elif udp_sock is not None:
                            while len(pcm_buf) >= FRAME_BYTES:
                                pkt = bytes(pcm_buf[:FRAME_BYTES])
                                del pcm_buf[:FRAME_BYTES]
                                try:
                                    udp_sock.sendto(pkt, (target_ip, self.udp_port))
                                    self.packets_tx += 1
                                except OSError:
                                    pass
                return (None, pyaudio.paContinue)

            stream = pa.open(
                format=pyaudio.paInt16,
                channels=src_channels,
                rate=src_rate,
                input=True,
                input_device_index=dev_idx,
                frames_per_buffer=frames_per_buffer,
                stream_callback=_audio_cb,
            )
            stream.start_stream()
            self.active = True
            start_result.update(
                {
                    "ok": True,
                    "transport": transport_mode,
                    "device": self.device_name,
                    "target_ip": self.target_ip,
                }
            )
            dest_label = (
                f"{target_ip}:{self.udp_port} (UDP 20ms)"
                if transport_mode == "udp"
                else "Bluetooth RFCOMM (pcm_chunk 60ms)"
            )
            self._log(
                f"Real-time WASAPI audio stream started: '{self.device_name}' ({src_rate}Hz {src_channels}ch) -> {dest_label}"
            )
            started_evt.set()

            while not self._stop_evt.is_set() and stream.is_active():
                self._stop_evt.wait(0.15)
        except Exception as exc:
            self.last_error = str(exc)
            start_result.update({"ok": False, "reason": self.last_error})
            started_evt.set()
        finally:
            self.active = False
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if udp_sock is not None:
                try:
                    udp_sock.close()
                except Exception:
                    pass
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass
