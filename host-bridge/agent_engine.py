# -*- coding: utf-8 -*-
"""
Zero-API-Key Direct Antigravity Voice Agent & Local Hardware Skill Engine.

Capabilities:
1. Ultra-fast (<30ms) Local Hardware & Antigravity Skills (`try_local_skill`):
   - Switch TTS voice ("切换音色为晓伊/思思/晓晓/云希/云健/晓北")
   - Query live Antigravity subscription quota & active model ("现在还剩多少额度")
   - Query wand hardware status ("现在电量多少", "连接方式", "待审批")
   - Explicit "新建会话..." command via Antigravity Local ConversationService
2. Direct Antigravity ConversationService Submission (`send_to_new_antigravity_conversation`):
   - Submits spoken queries directly into Antigravity via official documented
     `product.v1.ConversationService/CreateConversation` without requiring any external API Key!
   - Never parrots user speech back and never asks the user to enter an API Key.
"""

from __future__ import annotations

import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import httpx

from config import ROOT_DIR, ConfigManager, read_quota_file

SCRATCH_ROOT = ROOT_DIR.parent


class AgentChatEngine:
    def __init__(self, config: ConfigManager, max_history_turns: int = 12) -> None:
        self.config = config
        self.max_history_messages = max_history_turns * 2
        self.history: Deque[Dict[str, str]] = deque(maxlen=self.max_history_messages)
        cur_vol = int(self.config.get("speaker_volume", 80) or 80)
        self._last_nonzero_volume: int = cur_vol if cur_vol > 0 else 80

    def clear_history(self) -> int:
        cnt = len(self.history)
        self.history.clear()
        return cnt

    def _record_turn(self, user_text: str, assistant_text: str) -> None:
        if user_text:
            self.history.append({"role": "user", "content": user_text})
        if assistant_text:
            self.history.append({"role": "assistant", "content": assistant_text})

    def _collect_ls_credentials(self) -> List[tuple[str, str, str]]:
        """Collect candidate (ls_address, csrf_token, project_id) tuples in freshest-first order."""
        candidates: List[tuple[str, str, str]] = []
        seen = set()

        def _add(addr: Any, tok: Any, proj: Any) -> None:
            a = str(addr or "").strip()
            t = str(tok or "").strip()
            p = str(proj or "").strip()
            if a and t and (a, t) not in seen:
                seen.add((a, t))
                candidates.append((a, t, p))

        q_sess = read_quota_file().get("agy_session")
        if isinstance(q_sess, dict):
            _add(q_sess.get("ls_address"), q_sess.get("csrf_token"), q_sess.get("project_id"))
        _add(
            self.config.get("antigravity_ls_address"),
            self.config.get("antigravity_csrf_token"),
            self.config.get("antigravity_project_id"),
        )
        _add(
            os.environ.get("ANTIGRAVITY_LS_ADDRESS"),
            os.environ.get("ANTIGRAVITY_CSRF_TOKEN"),
            os.environ.get("ANTIGRAVITY_PROJECT_ID"),
        )
        return candidates

    async def _call_conversation_service(
        self, method: str, payload: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Invoke Antigravity Local ConversationService over Connect HTTP+JSON."""
        creds = self._collect_ls_credentials()
        if not creds:
            return None

        async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
            for ls_addr, csrf, proj_id in creds:
                scheme = "" if ls_addr.startswith("http") else "http://"
                url = f"{scheme}{ls_addr}/product.v1.ConversationService/{method}"
                headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                }
                req_body = dict(payload)
                if (
                    method == "CreateConversation"
                    and "projectId" not in req_body
                    and proj_id
                    and proj_id != "outside-of-project"
                ):
                    req_body["projectId"] = proj_id
                try:
                    resp = await client.post(url, headers=headers, json=req_body)
                    if resp.status_code == 200:
                        return resp.json()
                except Exception:
                    continue
        return None

    async def send_to_new_antigravity_conversation(self, query: str) -> Dict[str, Any]:
        """
        Zero-API-key direct submission into Antigravity via official
        `product.v1.ConversationService/CreateConversation`.
        """
        cleaned = (query or "").strip()
        if not cleaned:
            return {"ok": False, "reason": "empty_query"}

        req_body: Dict[str, Any] = {
            "title": f"魔棒语音：{cleaned[:18]}",
            "model": "flash",
            "tags": ["vibewand", "voice"],
            "prompt": [{"text": cleaned}],
        }
        proj_id = (
            str(self.config.get("antigravity_project_id") or "").strip()
            or os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        )
        if proj_id and proj_id != "outside-of-project":
            req_body["projectId"] = proj_id

        res = await self._call_conversation_service("CreateConversation", req_body)
        if res and isinstance(res.get("conversation"), dict):
            cid = str(res["conversation"].get("id") or "")
            return {
                "ok": True,
                "conversation_id": cid,
                "title": req_body["title"],
                "source": "antigravity_conversation_service",
            }
        return {
            "ok": False,
            "reason": "conversation_service_unavailable",
            "source": "antigravity_conversation_service",
        }

    @staticmethod
    def _parse_cn_number_0_100(text: str) -> Optional[int]:
        """Parse Arabic digits (0..100) or common Chinese numerals ('五十', '八十', '一百', '零') from text."""
        m = re.search(r"(\d{1,3})", text)
        if m:
            return max(0, min(100, int(m.group(1))))
        if "一百" in text or "最大" in text or "拉满" in text:
            return 100
        if "零" in text or "最低" in text:
            return 0
        cn_digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
        m_cn = re.search(r"([一二两三四五六七八九])?十([一二两三四五六七八九])?", text)
        if m_cn:
            tens = cn_digits.get(m_cn.group(1), 1) if m_cn.group(1) else 1
            ones = cn_digits.get(m_cn.group(2), 0) if m_cn.group(2) else 0
            return max(0, min(100, tens * 10 + ones))
        return None

    async def try_local_skill(
        self, query: str, bridge_snapshot: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Fast-path (<30ms) deterministic local hardware & Antigravity state skills:
        - Adjust speaker volume (0..100%, mute/unmute, louder/quieter)
        - Switch TTS voice
        - Query real Antigravity quota / active model
        - Query wand battery / transport / pending approvals
        - Explicit '新建会话...' command
        """
        q = (query or "").strip()
        if not q:
            return None

        # 0. Speaker Volume Voice Control ("音量调到50% / 声音调小一点 / 调大一点 / 静音 / 取消静音")
        if re.search(r"(取消静音|解除静音|恢复声音|恢复音量|打开声音)", q):
            restored = max(10, min(100, self._last_nonzero_volume or 80))
            self.config.update({"speaker_volume": restored})
            reply = f"已取消静音，当前音量百分之{restored}。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_volume_control",
                "volume_changed": restored,
            }

        if re.search(r"^(静音|关闭声音|闭嘴)$", q) or re.search(r"(开启静音|设成静音|设为静音|调成静音|帮我静音|魔棒静音)", q):
            cur = int(self.config.get("speaker_volume", 80) or 0)
            if cur > 0:
                self._last_nonzero_volume = cur
            self.config.update({"speaker_volume": 0})
            reply = "已静音。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_volume_control",
                "volume_changed": 0,
            }

        if re.search(r"(音量|声音)", q) and re.search(r"(调到|设为|设成|调成|调至|改成|设置为|\d|十|百|最大|最小|拉满)", q):
            parsed_vol = self._parse_cn_number_0_100(q)
            if parsed_vol is not None:
                if parsed_vol > 0:
                    self._last_nonzero_volume = parsed_vol
                self.config.update({"speaker_volume": parsed_vol})
                reply = "已静音。" if parsed_vol == 0 else f"音量已调到百分之{parsed_vol}。"
                self._record_turn(q, reply)
                return {
                    "ok": True,
                    "reply": reply,
                    "source": "local_volume_control",
                    "volume_changed": parsed_vol,
                }

        if re.search(r"(声音|音量).*(大|高|响|加)|^(调大一点|大声点|大声一点|响一点)$", q):
            cur = int(self.config.get("speaker_volume", 80) or 0)
            new_vol = min(100, (cur if cur > 0 else 40) + 15)
            self._last_nonzero_volume = new_vol
            self.config.update({"speaker_volume": new_vol})
            reply = f"音量已调大到百分之{new_vol}。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_volume_control",
                "volume_changed": new_vol,
            }

        if re.search(r"(声音|音量).*(小|低|轻|减)|^(调小一点|小声点|小声一点|轻一点)$", q):
            cur = int(self.config.get("speaker_volume", 80) or 0)
            new_vol = max(0, cur - 15)
            if new_vol > 0:
                self._last_nonzero_volume = new_vol
            self.config.update({"speaker_volume": new_vol})
            reply = "音量已降至静音。" if new_vol == 0 else f"音量已调小到百分之{new_vol}。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_volume_control",
                "volume_changed": new_vol,
            }

        # 1. Switch TTS Voice ("切换音色为晓伊/云希/思思/晓晓/云健/晓北")
        if re.search(
            r"(切换|换成|换个|改成|使用|用).*(音色|声音|语音|思思|晓伊|晓晓|云希|云健|晓北|东北话)",
            q,
        ) or re.search(r"^(思思|晓伊|晓晓|云希|云健|晓北)音色$", q):
            voice_map = [
                (("思思", "离线", "原厂", "本地"), "pen_offline", "sogou_sisi", "词典笔原生离线思思"),
                (("晓伊", "小伊", "桌宠", "小反", "少女", "元气"), "host_edgetts", "zh-CN-XiaoyiNeural", "桌宠元气少女晓伊"),
                (("晓晓", "温柔"), "host_edgetts", "zh-CN-XiaoxiaoNeural", "自然温柔女声晓晓"),
                (("云希", "极客", "少年"), "host_edgetts", "zh-CN-YunxiNeural", "清朗极客男声云希"),
                (("云健", "播音", "沉稳"), "host_edgetts", "zh-CN-YunjianNeural", "沉稳播音男声云健"),
                (("晓北", "东北"), "host_edgetts", "zh-CN-liaoning-XiaobeiNeural", "快乐东北话晓北"),
            ]
            for keywords, t_mode, v_id, v_name in voice_map:
                if any(kw in q for kw in keywords):
                    patch: Dict[str, Any] = {"tts_mode": t_mode}
                    if t_mode == "host_edgetts":
                        patch["edge_tts_voice"] = v_id
                    self.config.update(patch)
                    reply = f"已切换为{v_name}音色。"
                    self._record_turn(q, reply)
                    return {
                        "ok": True,
                        "reply": reply,
                        "source": f"local_voice_switch:{v_id}",
                    }

        state = bridge_snapshot.get("state", {})
        quota_file = read_quota_file()
        agy_sess = quota_file.get("agy_session") if isinstance(quota_file.get("agy_session"), dict) else {}

        # 2. Query real Antigravity quota / model
        if re.search(r"(额度|配额|余量|剩多少|什么模型|哪个模型)", q, re.IGNORECASE):
            real_quotas = bridge_snapshot.get("real_quotas") or []
            pct = state.get("quota_pct") or quota_file.get("quota_pct") or self.config.get("quota_calibrated_pct", 85)
            model = state.get("model") or agy_sess.get("last_model") or "Antigravity 默认模型"
            q_label = state.get("quota_label") or ""
            if real_quotas:
                parts = [f"当前模型 {model}，实时{q_label or f'余量 {pct}%'}"]
                seen_groups = set()
                extras = []
                for item in real_quotas:
                    lbl = str(item.get("label") or item.get("model") or "")
                    grp = lbl.split("(")[0].strip()
                    if not grp or grp in seen_groups or grp.lower() in model.lower():
                        continue
                    seen_groups.add(grp)
                    extras.append(f"{grp} {item.get('pct')}%")
                    if len(extras) >= 2:
                        break
                if extras:
                    parts.append("其他模型组：" + "、".join(extras))
                reply = "；".join(parts) + "。"
                self._record_turn(q, reply)
                return {
                    "ok": True,
                    "reply": reply,
                    "source": "antigravity_live_quota",
                }
            reply = f"当前模型 {model}，剩余额度约 {pct}%。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_quota_inspector",
            }

        # 3. Explicit "新建会话..." command via ConversationService
        if re.search(r"(新建|创建|开一个|开个).*(会话|对话)", q, re.IGNORECASE):
            m = re.search(r"(?:会话|对话)[，,:：\s]*(.+)$", q)
            task_desc = (
                m.group(1).strip()
                if (m and len(m.group(1).strip()) > 2)
                else "请检查当前工作区状态并汇报。"
            )
            created = await self.send_to_new_antigravity_conversation(task_desc)
            if created.get("ok"):
                cid = created.get("conversation_id", "")[:8]
                reply = f"已在 Antigravity 新建会话 {cid}。"
                self._record_turn(q, reply)
                return {
                    "ok": True,
                    "reply": reply,
                    "source": "conversation_service_create",
                }
            return {
                "ok": False,
                "reply": "未能连接到 Antigravity，请在魔棒侧边栏重启桌面桥接。",
                "source": "conversation_service_error",
            }

        # 4. Wand hardware status (battery / transport / pending approvals)
        if re.search(r"(电量|连接方式|怎么连的|待审批|魔棒状态)", q):
            transport = bridge_snapshot.get("transport") or "离线"
            battery = bridge_snapshot.get("battery", 100)
            pending_cnt = len(bridge_snapshot.get("pending_approvals", []))
            status_str = state.get("status", "idle")
            reply = f"魔棒通过 {transport.upper()} 连接，电量 {battery}%，当前状态 {status_str}，待审批 {pending_cnt} 项。"
            self._record_turn(q, reply)
            return {
                "ok": True,
                "reply": reply,
                "source": "local_wand_status",
            }

        return None

    async def ask(self, query: str, bridge_snapshot: Dict[str, Any]) -> Dict[str, Any]:
        """
        Check local skills first; if not a local hardware/status command,
        submit directly to Antigravity ConversationService (never parroting or asking for API Keys).
        """
        t0 = time.perf_counter()
        cleaned = (query or "").strip()
        if not cleaned:
            return {
                "ok": False,
                "reply": "",
                "source": "empty",
                "latency_ms": 0.0,
            }

        local_hit = await self.try_local_skill(cleaned, bridge_snapshot)
        if local_hit:
            local_hit["turns_in_memory"] = len(self.history) // 2
            local_hit["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            return local_hit

        conv = await self.send_to_new_antigravity_conversation(cleaned)
        conv["turns_in_memory"] = len(self.history) // 2
        conv["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return conv
