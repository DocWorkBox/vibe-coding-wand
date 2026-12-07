# -*- coding: utf-8 -*-
"""
Windows Native Bluetooth Discovery & SSP Pairing Manager (pure ctypes BluetoothApis.dll + bthprops.cpl).

Provides zero-dependency Windows Bluetooth Classic device discovery and full SSP/Legacy authentication
using BluetoothRegisterForAuthenticationEx + BluetoothSendAuthenticationResponseEx +
BluetoothAuthenticateDeviceEx + BluetoothUnregisterAuthentication for Vibe Coding Wand (TR205).
"""

from __future__ import annotations

import ctypes
import re
import sys
from typing import Any, Dict, List, Tuple

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

BLUETOOTH_MAX_NAME_SIZE = 248
BTH_MAX_PIN_SIZE = 16

# BLUETOOTH_AUTHENTICATION_METHOD
BLUETOOTH_AUTHENTICATION_METHOD_LEGACY = 0x1
BLUETOOTH_AUTHENTICATION_METHOD_OOB = 0x2
BLUETOOTH_AUTHENTICATION_METHOD_NUMERIC_COMPARISON = 0x3
BLUETOOTH_AUTHENTICATION_METHOD_PASSKEY_NOTIFICATION = 0x4
BLUETOOTH_AUTHENTICATION_METHOD_PASSKEY = 0x5

# AUTHENTICATION_REQUIREMENTS
MITM_PROTECTION_NOT_REQUIRED = 0x0
MITM_PROTECTION_REQUIRED = 0x1
MITM_PROTECTION_NOT_REQUIRED_BONDING = 0x2
MITM_PROTECTION_REQUIRED_BONDING = 0x3
MITM_PROTECTION_NOT_REQUIRED_GENERAL_BONDING = 0x4
MITM_PROTECTION_REQUIRED_GENERAL_BONDING = 0x5

# Common Win32 Bluetooth error codes
ERROR_SUCCESS = 0
ERROR_ACCESS_DENIED = 5
ERROR_NOT_READY = 21
ERROR_INVALID_PARAMETER = 87
WAIT_TIMEOUT = 258
ERROR_NO_MORE_ITEMS = 259
ERROR_DEVICE_NOT_CONNECTED = 1167
ERROR_CANCELLED = 1223
ERROR_NOT_AUTHENTICATED = 1244

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:\-][0-9A-Fa-f]{2}){5}$")
WAND_NAME_HINTS = ("vibecodingwand", "vibewand", "tr205", "teemo", "sogou")

_WIN32_BT_ERR_ZH: Dict[int, str] = {
    ERROR_SUCCESS: "蓝牙配对成功",
    ERROR_NO_MORE_ITEMS: "设备已完成配对",
    ERROR_CANCELLED: "配对已取消",
    WAIT_TIMEOUT: "蓝牙配对超时（请确认词典笔蓝牙已开启且在电脑附近）",
    ERROR_DEVICE_NOT_CONNECTED: "未能连接到词典笔蓝牙设备",
    ERROR_NOT_AUTHENTICATED: "蓝牙认证被拒绝或未响应（请确认笔端配对代理已就绪）",
    ERROR_ACCESS_DENIED: "词典笔当前不允许配对（请确认已开启可发现/可配对模式）",
    ERROR_INVALID_PARAMETER: "蓝牙配对参数无效",
    ERROR_NOT_READY: "电脑蓝牙适配器未就绪",
}


class SYSTEMTIME(ctypes.Structure):
    _fields_ = [
        ("wYear", ctypes.c_ushort),
        ("wMonth", ctypes.c_ushort),
        ("wDayOfWeek", ctypes.c_ushort),
        ("wDay", ctypes.c_ushort),
        ("wHour", ctypes.c_ushort),
        ("wMinute", ctypes.c_ushort),
        ("wSecond", ctypes.c_ushort),
        ("wMilliseconds", ctypes.c_ushort),
    ]


class BLUETOOTH_ADDRESS(ctypes.Union):
    _fields_ = [
        ("ullLong", ctypes.c_uint64),
        ("rgBytes", ctypes.c_ubyte * 6),
    ]


class BLUETOOTH_DEVICE_SEARCH_PARAMS(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("fReturnAuthenticated", ctypes.c_int),
        ("fReturnRemembered", ctypes.c_int),
        ("fReturnUnknown", ctypes.c_int),
        ("fReturnConnected", ctypes.c_int),
        ("fIssueInquiry", ctypes.c_int),
        ("cTimeoutMultiplier", ctypes.c_ubyte),
        ("hRadio", ctypes.c_void_p),
    ]


class BLUETOOTH_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("Address", BLUETOOTH_ADDRESS),
        ("ulClassofDevice", ctypes.c_uint32),
        ("fConnected", ctypes.c_int),
        ("fRemembered", ctypes.c_int),
        ("fAuthenticated", ctypes.c_int),
        ("stLastSeen", SYSTEMTIME),
        ("stLastUsed", SYSTEMTIME),
        ("szName", ctypes.c_wchar * BLUETOOTH_MAX_NAME_SIZE),
    ]


class _AUTH_CB_VALUE_UNION(ctypes.Union):
    _fields_ = [
        ("Numeric_Value", ctypes.c_uint32),
        ("Passkey", ctypes.c_uint32),
    ]


class BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS(ctypes.Structure):
    _fields_ = [
        ("deviceInfo", BLUETOOTH_DEVICE_INFO),
        ("authenticationMethod", ctypes.c_int32),
        ("ioCapability", ctypes.c_int32),
        ("authenticationRequirements", ctypes.c_int32),
        ("value", _AUTH_CB_VALUE_UNION),
    ]


class BLUETOOTH_PIN_INFO(ctypes.Structure):
    _fields_ = [
        ("pin", ctypes.c_ubyte * BTH_MAX_PIN_SIZE),
        ("pinLength", ctypes.c_ubyte),
    ]


class BLUETOOTH_OOB_DATA_INFO(ctypes.Structure):
    _fields_ = [
        ("C", ctypes.c_ubyte * 16),
        ("R", ctypes.c_ubyte * 16),
    ]


class BLUETOOTH_NUMERIC_COMPARISON_INFO(ctypes.Structure):
    _fields_ = [
        ("NumericValue", ctypes.c_uint32),
    ]


class BLUETOOTH_PASSKEY_INFO(ctypes.Structure):
    _fields_ = [
        ("passkey", ctypes.c_uint32),
    ]


class _AUTH_RESPONSE_UNION(ctypes.Union):
    _fields_ = [
        ("pinInfo", BLUETOOTH_PIN_INFO),
        ("oobInfo", BLUETOOTH_OOB_DATA_INFO),
        ("numericCompInfo", BLUETOOTH_NUMERIC_COMPARISON_INFO),
        ("passkeyInfo", BLUETOOTH_PASSKEY_INFO),
    ]


class BLUETOOTH_AUTHENTICATE_RESPONSE(ctypes.Structure):
    _fields_ = [
        ("bthAddressRemote", BLUETOOTH_ADDRESS),
        ("authMethod", ctypes.c_int32),
        ("info", _AUTH_RESPONSE_UNION),
        ("negativeResponse", ctypes.c_ubyte),
    ]


if IS_WINDOWS:
    PFN_AUTHENTICATION_CALLBACK_EX = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS),
    )
else:
    PFN_AUTHENTICATION_CALLBACK_EX = ctypes.CFUNCTYPE(
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS),
    )


_bth_find_dll = None
_bth_auth_dll = None


def _get_bth_find_dll():
    global _bth_find_dll
    if not IS_WINDOWS:
        return None
    if _bth_find_dll is not None:
        return _bth_find_dll
    for dll_name in ("BluetoothApis.dll", "bthprops.cpl"):
        try:
            dll = ctypes.WinDLL(dll_name, use_last_error=True)
            if not hasattr(dll, "BluetoothFindFirstDevice"):
                continue
            dll.BluetoothFindFirstDevice.argtypes = [
                ctypes.POINTER(BLUETOOTH_DEVICE_SEARCH_PARAMS),
                ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
            ]
            dll.BluetoothFindFirstDevice.restype = ctypes.c_void_p

            dll.BluetoothFindNextDevice.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
            ]
            dll.BluetoothFindNextDevice.restype = ctypes.c_int

            dll.BluetoothFindDeviceClose.argtypes = [ctypes.c_void_p]
            dll.BluetoothFindDeviceClose.restype = ctypes.c_int

            _bth_find_dll = dll
            return dll
        except OSError:
            continue
    return None


def _get_bth_auth_dll():
    global _bth_auth_dll
    if not IS_WINDOWS:
        return None
    if _bth_auth_dll is not None:
        return _bth_auth_dll
    for dll_name in ("bthprops.cpl", "BluetoothApis.dll"):
        try:
            dll = ctypes.WinDLL(dll_name, use_last_error=True)
            if not hasattr(dll, "BluetoothAuthenticateDeviceEx"):
                continue
            dll.BluetoothAuthenticateDeviceEx.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
                ctypes.c_void_p,
                ctypes.c_uint32,
            ]
            dll.BluetoothAuthenticateDeviceEx.restype = ctypes.c_uint32

            if hasattr(dll, "BluetoothRegisterForAuthenticationEx"):
                dll.BluetoothRegisterForAuthenticationEx.argtypes = [
                    ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
                    ctypes.POINTER(ctypes.c_void_p),
                    PFN_AUTHENTICATION_CALLBACK_EX,
                    ctypes.c_void_p,
                ]
                dll.BluetoothRegisterForAuthenticationEx.restype = ctypes.c_uint32

            if hasattr(dll, "BluetoothSendAuthenticationResponseEx"):
                dll.BluetoothSendAuthenticationResponseEx.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(BLUETOOTH_AUTHENTICATE_RESPONSE),
                ]
                dll.BluetoothSendAuthenticationResponseEx.restype = ctypes.c_uint32

            if hasattr(dll, "BluetoothUnregisterAuthentication"):
                dll.BluetoothUnregisterAuthentication.argtypes = [ctypes.c_void_p]
                dll.BluetoothUnregisterAuthentication.restype = ctypes.c_int

            _bth_auth_dll = dll
            return dll
        except OSError:
            continue
    return None


def normalize_mac(mac: str) -> str:
    raw = (mac or "").strip().upper().replace("-", ":")
    return raw if MAC_RE.match(raw) else ""


def bth_addr_to_mac_str(addr: BLUETOOTH_ADDRESS) -> str:
    """Convert Windows BLUETOOTH_ADDRESS (little-endian rgBytes[5..0]) to AA:BB:CC:DD:EE:FF."""
    b = addr.rgBytes
    return f"{b[5]:02X}:{b[4]:02X}:{b[3]:02X}:{b[2]:02X}:{b[1]:02X}:{b[0]:02X}"


def mac_str_to_bth_addr(mac: str) -> BLUETOOTH_ADDRESS:
    """Convert AA:BB:CC:DD:EE:FF to Windows BLUETOOTH_ADDRESS."""
    norm = normalize_mac(mac)
    addr = BLUETOOTH_ADDRESS()
    if not norm:
        addr.ullLong = 0
        return addr
    octets = [int(p, 16) for p in norm.split(":")]
    for idx in range(6):
        addr.rgBytes[5 - idx] = octets[idx]
    return addr


def _is_wand_device(name: str, mac: str, known_pen_mac: str) -> bool:
    if known_pen_mac and mac and mac.upper() == known_pen_mac.upper():
        return True
    low = (name or "").lower()
    return any(hint in low for hint in WAND_NAME_HINTS)


def format_win32_bt_error(code: int, pin_code: str = "") -> str:
    base = _WIN32_BT_ERR_ZH.get(int(code), f"Windows 蓝牙配对错误码 {int(code)}")
    if int(code) == ERROR_SUCCESS and pin_code:
        return f"蓝牙配对成功（PIN {pin_code} 已确认）"
    return base


def build_auth_response(
    params: BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS,
    default_pin: str = "0000",
) -> Tuple[BLUETOOTH_AUTHENTICATE_RESPONSE, Dict[str, Any]]:
    """
    Construct a Windows BLUETOOTH_AUTHENTICATE_RESPONSE matching the incoming
    BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS (SSP NumericComparison / Passkey / Legacy PIN).
    """
    resp = BLUETOOTH_AUTHENTICATE_RESPONSE()
    resp.bthAddressRemote.ullLong = params.deviceInfo.Address.ullLong
    method_code = int(params.authenticationMethod)
    resp.authMethod = method_code
    resp.negativeResponse = 0  # Accept pairing

    method_name = "unknown"
    pin_code = ""

    if method_code == BLUETOOTH_AUTHENTICATION_METHOD_NUMERIC_COMPARISON:
        num = int(params.value.Numeric_Value)
        resp.info.numericCompInfo.NumericValue = num
        method_name = "numeric_comparison"
        pin_code = f"{num:06d}"
    elif method_code == BLUETOOTH_AUTHENTICATION_METHOD_LEGACY:
        pin_bytes = (default_pin or "0000").encode("ascii", errors="ignore")[:BTH_MAX_PIN_SIZE]
        for idx, bval in enumerate(pin_bytes):
            resp.info.pinInfo.pin[idx] = bval
        resp.info.pinInfo.pinLength = len(pin_bytes)
        method_name = "legacy_pin"
        pin_code = pin_bytes.decode("ascii", errors="ignore")
    elif method_code == BLUETOOTH_AUTHENTICATION_METHOD_PASSKEY:
        resp.info.passkeyInfo.passkey = 0
        method_name = "passkey"
        pin_code = "000000"
    elif method_code == BLUETOOTH_AUTHENTICATION_METHOD_PASSKEY_NOTIFICATION:
        pk = int(params.value.Passkey)
        resp.info.passkeyInfo.passkey = pk
        method_name = "passkey_notification"
        pin_code = f"{pk:06d}"
    elif method_code == BLUETOOTH_AUTHENTICATION_METHOD_OOB:
        method_name = "oob"

    meta = {
        "method": method_name,
        "method_code": method_code,
        "pin_code": pin_code,
        "mac": bth_addr_to_mac_str(params.deviceInfo.Address),
    }
    return resp, meta


def scan_bluetooth_devices(
    known_pen_mac: str = "",
    timeout_multiplier: int = 3,
    issue_inquiry: bool = True,
) -> List[Dict[str, Any]]:
    """
    Enumerate paired, remembered, connected, and nearby Bluetooth devices using BluetoothApis.dll.
    Pins the Vibe Coding Wand (matching known_pen_mac or 'VibeCodingWand-TR205') to the top.
    """
    norm_known = normalize_mac(known_pen_mac)
    devices_by_mac: Dict[str, Dict[str, Any]] = {}

    dll = _get_bth_find_dll()
    if dll is not None:
        params = BLUETOOTH_DEVICE_SEARCH_PARAMS()
        params.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_SEARCH_PARAMS)
        params.fReturnAuthenticated = 1
        params.fReturnRemembered = 1
        params.fReturnUnknown = 1
        params.fReturnConnected = 1
        params.fIssueInquiry = 1 if issue_inquiry else 0
        params.cTimeoutMultiplier = max(1, min(10, int(timeout_multiplier)))
        params.hRadio = None

        dev_info = BLUETOOTH_DEVICE_INFO()
        dev_info.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_INFO)

        h_find = dll.BluetoothFindFirstDevice(ctypes.byref(params), ctypes.byref(dev_info))
        if h_find:
            try:
                while True:
                    mac = bth_addr_to_mac_str(dev_info.Address)
                    name = (dev_info.szName or "").strip() or mac
                    if mac and mac != "00:00:00:00:00:00":
                        is_wand = _is_wand_device(name, mac, norm_known)
                        devices_by_mac[mac] = {
                            "name": name,
                            "mac": mac,
                            "paired": bool(dev_info.fAuthenticated),
                            "remembered": bool(dev_info.fRemembered),
                            "connected": bool(dev_info.fConnected),
                            "class_of_device": int(dev_info.ulClassofDevice),
                            "is_wand": is_wand,
                            "known_from_pen": bool(norm_known and mac == norm_known),
                        }
                    dev_info = BLUETOOTH_DEVICE_INFO()
                    dev_info.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_INFO)
                    if not dll.BluetoothFindNextDevice(h_find, ctypes.byref(dev_info)):
                        break
            finally:
                dll.BluetoothFindDeviceClose(h_find)

    if norm_known and norm_known not in devices_by_mac:
        devices_by_mac[norm_known] = {
            "name": "VibeCodingWand-TR205",
            "mac": norm_known,
            "paired": False,
            "remembered": False,
            "connected": False,
            "class_of_device": 0,
            "is_wand": True,
            "known_from_pen": True,
        }

    result = list(devices_by_mac.values())
    result.sort(
        key=lambda d: (
            0 if d.get("known_from_pen") else 1,
            0 if d.get("is_wand") else 1,
            0 if d.get("connected") else 1,
            0 if d.get("paired") else 1,
            str(d.get("name") or "").lower(),
        )
    )
    return result


def authenticate_bt_device(mac: str, default_pin: str = "0000") -> Dict[str, Any]:
    """
    Pair a Bluetooth device via BluetoothRegisterForAuthenticationEx +
    BluetoothSendAuthenticationResponseEx + BluetoothAuthenticateDeviceEx.
    Automatically confirms SSP NumericComparison / Passkey / Legacy PIN and cleans up handle.
    """
    norm = normalize_mac(mac)
    if not norm:
        return {
            "ok": False,
            "paired": False,
            "already_paired": False,
            "mac": "",
            "method": "",
            "pin_code": "",
            "win32_error": -1,
            "code": -1,
            "message": "蓝牙 MAC 地址格式无效",
            "error": "invalid_mac",
        }

    dll = _get_bth_auth_dll()
    if dll is None:
        mac_hint = (
            "macOS 请在「系统设置 → 蓝牙」中直接配对 VibeCodingWand-TR205，"
            "或优先使用同一局域网 Wi-Fi 自动发现直连"
            if IS_MACOS
            else "当前系统不支持 Windows 蓝牙配对 API"
        )
        return {
            "ok": False,
            "paired": False,
            "already_paired": False,
            "mac": norm,
            "method": "",
            "pin_code": "",
            "win32_error": -1,
            "code": -1,
            "message": mac_hint,
            "error": "bluetooth_api_unavailable",
        }

    dev_info = BLUETOOTH_DEVICE_INFO()
    dev_info.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_INFO)
    dev_info.Address = mac_str_to_bth_addr(norm)

    cb_state: Dict[str, Any] = {
        "callback_invoked": False,
        "method": "",
        "pin_code": "",
        "send_response_code": None,
        "register_code": None,
    }

    def _on_auth_callback(_pv_param, p_params) -> int:
        try:
            if not p_params:
                return 0
            params = p_params.contents
            resp, meta = build_auth_response(params, default_pin=default_pin)
            cb_state["callback_invoked"] = True
            cb_state["method"] = meta["method"]
            cb_state["pin_code"] = meta["pin_code"]
            if hasattr(dll, "BluetoothSendAuthenticationResponseEx"):
                send_ret = int(
                    dll.BluetoothSendAuthenticationResponseEx(None, ctypes.byref(resp))
                )
                cb_state["send_response_code"] = send_ret
                return 1 if send_ret == ERROR_SUCCESS else 1
        except Exception:
            return 0
        return 1

    cb_trampoline = PFN_AUTHENTICATION_CALLBACK_EX(_on_auth_callback)
    h_reg = ctypes.c_void_p(None)
    registered = False

    try:
        if hasattr(dll, "BluetoothRegisterForAuthenticationEx"):
            reg_ret = int(
                dll.BluetoothRegisterForAuthenticationEx(
                    ctypes.byref(dev_info),
                    ctypes.byref(h_reg),
                    cb_trampoline,
                    None,
                )
            )
            cb_state["register_code"] = reg_ret
            registered = reg_ret == ERROR_SUCCESS and bool(h_reg.value)

        ret = int(
            dll.BluetoothAuthenticateDeviceEx(
                None,
                None,
                ctypes.byref(dev_info),
                None,
                MITM_PROTECTION_NOT_REQUIRED,
            )
        )
    except Exception as exc:
        return {
            "ok": False,
            "paired": False,
            "already_paired": False,
            "mac": norm,
            "method": cb_state["method"],
            "pin_code": cb_state["pin_code"],
            "callback_invoked": cb_state["callback_invoked"],
            "win32_error": -1,
            "code": -1,
            "message": f"蓝牙配对调用异常：{exc}",
            "error": str(exc),
        }
    finally:
        if registered and h_reg.value and hasattr(dll, "BluetoothUnregisterAuthentication"):
            try:
                dll.BluetoothUnregisterAuthentication(h_reg)
            except Exception:
                pass

    paired = ret in (ERROR_SUCCESS, ERROR_NO_MORE_ITEMS)
    already_paired = ret == ERROR_NO_MORE_ITEMS
    method = cb_state["method"] or ("already_paired" if already_paired else "ssp")
    msg = format_win32_bt_error(ret, cb_state["pin_code"])
    return {
        "ok": paired,
        "paired": paired,
        "already_paired": already_paired,
        "mac": norm,
        "method": method,
        "pin_code": cb_state["pin_code"],
        "callback_invoked": cb_state["callback_invoked"],
        "register_code": cb_state["register_code"],
        "send_response_code": cb_state["send_response_code"],
        "win32_error": ret,
        "code": ret,
        "message": msg,
        "error": "" if paired else msg,
    }
