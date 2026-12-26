from __future__ import annotations

import os
import hashlib
import io
import json
import re
import logging
import signal
import sys
import threading
import time
from datetime import datetime
from typing import Any

import requests
import socketio

import config
import ui
from utils_bot import UtilsManager
from engine import TxQuantEngine, XocDiaEngine, render_lottery_card, ai_advise_bet, ai_is_enabled, ai_record_outcome, calc_ai_bet, parse_md5_raw_session, resolve_ai_bounds, verify_md5_pair
from lc79_client import LC79Client, build_qr_png, fetch_history, normalize_table, parse_amount
from storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("lc79.bot")
logging.getLogger("engineio").setLevel(logging.WARNING)
logging.getLogger("socketio").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)


class TelegramAPI:
    def __init__(self, token: str):
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"
        self.session = requests.Session()
        self._strip_styles = False

    def _call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        files: dict[str, Any] | None = None,
        timeout: int = 25,
    ) -> dict[str, Any] | None:
        url = f"{self.base}/{method}"
        data = dict(payload or {})
        if self._strip_styles and "reply_markup" in data:
            rm = data["reply_markup"]
            if isinstance(rm, str):
                try:
                    data["reply_markup"] = json.dumps(ui.strip_button_styles(json.loads(rm)))
                except Exception:
                    pass
            elif isinstance(rm, dict):
                data["reply_markup"] = ui.strip_button_styles(rm)

        for attempt in range(2):
            try:
                if files:
                    form = {}
                    for k, v in data.items():
                        form[k] = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
                    rewound = {}
                    for fk, fv in files.items():
                        if isinstance(fv, tuple) and len(fv) >= 2 and hasattr(fv[1], "seek"):
                            fv[1].seek(0)
                        rewound[fk] = fv
                    resp = self.session.post(url, data=form, files=rewound, timeout=timeout)
                else:
                    resp = self.session.post(url, json=data, timeout=timeout)
                body = resp.json()
            except Exception as exc:
                log.warning("TG %s network err: %s", method, str(exc)[:100])
                return None

            if body.get("ok"):
                return body.get("result")

            desc = str(body.get("description") or "")
            code = int(body.get("error_code") or 0)
            if code == 400 and "message is not modified" in desc.lower():
                return {}
            if code == 429:
                wait = min(8, int((body.get("parameters") or {}).get("retry_after", 2)))
                time.sleep(wait)
                continue
            if code == 400 and ("style" in desc.lower() or "unexpected field" in desc.lower()) and attempt == 0:
                log.warning("Telegram API không hỗ trợ style; tự động gỡ style.")
                self._strip_styles = True
                if "reply_markup" in data:
                    rm = data["reply_markup"]
                    if isinstance(rm, str):
                        data["reply_markup"] = json.dumps(ui.strip_button_styles(json.loads(rm)))
                    elif isinstance(rm, dict):
                        data["reply_markup"] = ui.strip_button_styles(rm)
                continue
            log.warning("TG %s failed (%s): %s", method, code, desc[:160])
            return None
        return None

    def get_updates(self, offset: int, timeout: int = 30) -> list[dict[str, Any]]:
        res = self._call(
            "getUpdates",
            {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]},
            timeout=timeout + 10,
        )
        return res if isinstance(res, list) else []

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        *,
        disable_preview: bool = True,
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": disable_preview},
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._call("sendMessage", payload)
        return int(res["message_id"]) if isinstance(res, dict) and "message_id" in res else None

    def edit_message(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._call("editMessageText", payload)
        return res is not None

    def send_photo(
        self,
        chat_id: int,
        photo_bytes: bytes,
        caption: str,
        reply_markup: dict[str, Any] | None = None,
        filename: str = "qr_lc79.png",
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "caption": caption,
            "parse_mode": "HTML",
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        files = {"photo": (filename, io.BytesIO(photo_bytes), "image/png")}
        res = self._call("sendPhoto", payload, files=files, timeout=30)
        return int(res["message_id"]) if isinstance(res, dict) and "message_id" in res else None

    def send_photo_id(
        self,
        chat_id: int,
        file_id: str,
        caption: str = "",
        reply_markup: dict[str, Any] | None = None,
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": file_id,
            "parse_mode": "HTML",
        }
        if caption:
            payload["caption"] = caption
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._call("sendPhoto", payload, timeout=20)
        return int(res["message_id"]) if isinstance(res, dict) and "message_id" in res else None

    def send_media_group(
        self,
        chat_id: int,
        media_items: list[dict[str, Any]],
    ) -> bool:
        if not media_items:
            return False
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "media": media_items,
        }
        res = self._call("sendMediaGroup", payload, timeout=30)
        return res is not None

    def send_video(
        self,
        chat_id: int,
        video_path: str,
        caption: str = "",
        reply_markup: dict[str, Any] | None = None,
    ) -> int | None:
        cache = getattr(self, "_video_file_ids", None)
        if cache is None:
            cache = {}
            self._video_file_ids = cache
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "parse_mode": "HTML",
            "supports_streaming": True,
        }
        if caption:
            payload["caption"] = caption
        if reply_markup:
            payload["reply_markup"] = reply_markup

        file_id = cache.get(video_path)
        if file_id:
            payload["video"] = file_id
            res = self._call("sendVideo", payload, timeout=25)
            if isinstance(res, dict) and "message_id" in res:
                return int(res["message_id"])
            cache.pop(video_path, None)

        if not os.path.exists(video_path):
            return None
        try:
            with open(video_path, "rb") as fh:
                raw = fh.read()
        except Exception:
            return None
        files = {"video": (os.path.basename(video_path), io.BytesIO(raw), "video/mp4")}
        res = self._call("sendVideo", payload, files=files, timeout=60)
        if isinstance(res, dict):
            vid_obj = res.get("video") or res.get("document") or {}
            fid = vid_obj.get("file_id")
            if fid:
                cache[video_path] = str(fid)
            if "message_id" in res:
                return int(res["message_id"])
        return None

    def send_animation(
        self,
        chat_id: int,
        anim_path: str,
        caption: str = "",
        reply_markup: dict[str, Any] | None = None,
    ) -> int | None:
        cache = getattr(self, "_anim_file_ids", None)
        if cache is None:
            cache = {}
            self._anim_file_ids = cache
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "parse_mode": "HTML",
        }
        if caption:
            payload["caption"] = caption
        if reply_markup:
            payload["reply_markup"] = reply_markup

        file_id = cache.get(anim_path)
        if file_id:
            payload["animation"] = file_id
            res = self._call("sendAnimation", payload, timeout=20)
            if isinstance(res, dict) and "message_id" in res:
                return int(res["message_id"])
            cache.pop(anim_path, None)

        if not os.path.exists(anim_path):
            return None
        try:
            with open(anim_path, "rb") as fh:
                raw = fh.read()
        except Exception:
            return None
        mime = "video/mp4" if anim_path.lower().endswith(".mp4") else "image/gif"
        files = {"animation": (os.path.basename(anim_path), io.BytesIO(raw), mime)}
        res = self._call("sendAnimation", payload, files=files, timeout=30)
        if isinstance(res, dict):
            anim_obj = res.get("animation") or res.get("document") or {}
            fid = anim_obj.get("file_id")
            if fid:
                cache[anim_path] = str(fid)
            if "message_id" in res:
                return int(res["message_id"])
        return None

    def send_document(
        self,
        chat_id: int,
        data: bytes,
        filename: str,
        caption: str = "",
    ) -> int | None:
        try:
            r = self.session.post(
                f"{self.base}/sendDocument",
                data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"document": (filename, data, "application/zip" if filename.endswith(".zip") else ("text/plain; charset=utf-8" if filename.endswith(".txt") else "text/csv"))},
                timeout=20.0,
            )
            res = r.json()
            if res.get("ok"):
                return int(res["result"]["message_id"])
        except Exception as exc:
            log.warning("send_document err: %s", str(exc)[:120])
        return None

    def download_file(self, file_id: str, max_bytes: int = 20 * 1024 * 1024) -> bytes | None:
        info = self._call("getFile", {"file_id": file_id}, timeout=20)
        if not isinstance(info, dict) or not info.get("file_path"):
            return None
        file_path = str(info["file_path"])
        url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
        try:
            r = self.session.get(url, timeout=60)
            r.raise_for_status()
            if len(r.content) > max_bytes:
                return None
            return r.content
        except Exception as exc:
            log.warning("download_file err: %s", exc)
            return None

    def answer_callback(self, cb_id: str, text: str = "", show_alert: bool = False) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:190], "show_alert": show_alert})

    def delete_message(self, chat_id: int, message_id: int) -> None:
        self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def get_me(self) -> dict[str, Any] | None:
        res = self._call("getMe", {})
        return res if isinstance(res, dict) else None

    def set_commands(self) -> None:
        user_cmds = [
            {"command": "start", "description": "Dashboard chính"},
            {"command": "login", "description": "Đăng nhập LC79"},
            {"command": "md5", "description": "Card bàn Tài Xỉu MD5"},
            {"command": "tx", "description": "Card bàn Tài Xỉu thường"},
            {"command": "xd", "description": "Card bàn Xóc Đĩa (Chẵn/Lẻ)"},
            {"command": "nap", "description": "Tạo mã QR nạp tiền"},
            {"command": "rut", "description": "Rút ngân hàng (kể cả số lẻ)"},
            {"command": "stats", "description": "Thống kê thắng/thua"},
            {"command": "stop", "description": "Dừng Auto các bàn"},
            {"command": "tienich", "description": "Tiện ích Auto Code LC79"},
            {"command": "xs", "description": "Dự đoán xổ số 3 miền"},
            {"command": "feedback", "description": "Gửi feedback kèm ảnh"},
        ]
        self._call("setMyCommands", {"commands": user_cmds})
        admin_cmds = user_cmds + [
            {"command": "admin", "description": "Bảng điều khiển Admin"},
            {"command": "logtele", "description": "Quản lý nguồn Telegram"},
            {"command": "checkin", "description": "Chạy check-in thủ công"},
            {"command": "broadcast", "description": "Thông báo tất cả User"},
            {"command": "backup", "description": "Sao lưu hệ thống"},
            {"command": "restore", "description": "Khôi phục hệ thống"},
            {"command": "webclone", "description": "Sao chép giao diện Web -> ZIP"},
        ]
        for aid in sorted(config.ADMIN_TELEGRAM_IDS):
            self._call(
                "setMyCommands",
                {"commands": admin_cmds, "scope": {"type": "chat", "chat_id": int(aid)}},
            )


def _vn_today() -> str:
    return datetime.now(config.VN_TZ).strftime("%Y-%m-%d")


def _new_table_state(table_key: str, saved: dict[str, Any] | None = None) -> dict[str, Any]:
    s = saved or {}
    is_xd = config.TABLES[table_key]["kind"] == "xd"
    return {
        "table": table_key,
        "engine": XocDiaEngine() if is_xd else TxQuantEngine(),
        "auto": False,
        "running": False,
        "ws_connected": False,
        "gen": 0,
        "base_bet": int(s.get("base_bet") or config.DEFAULT_BASE_BET),
        "play_mode": config.normalize_play_mode(s.get("play_mode")),
        "ai_min_bet": int(s.get("ai_min_bet") or (2000 if is_xd else 0)),
        "ai_max_bet": int(s.get("ai_max_bet") or 0),
        "lot_enabled": True,
        "lot_quad_enabled": True,
        "lot_ratio": int(s.get("lot_ratio") or 20),
        "round_idx": 0,
        "last_bet": 0,
        "recent_bets": [],
        "stop_loss": int(s.get("stop_loss") or 0),
        "stop_win": int(s.get("stop_win") or 0),
        "daily_limit": 0,
        "auto_withdraw": bool(s.get("auto_withdraw", False)),
        "day": _vn_today(),
        "day_bet": 0,
        "balance": 0,
        "initial_balance": 0,
        "total_win": 0,
        "total_lose": 0,
        "win_streak": 0,
        "lose_streak": 0,
        "session_id": None,
        "last_open_sid": None,
        "pending": None,
        "card": None,
        "card_msg_id": None,
        "card_sid": None,
        "card_last_edit": 0.0,
        "card_last_hash": "",
        "last_md5_seen": {},
    }


def _render_digest(text: str, kb: dict[str, Any]) -> str:
    raw = text + json.dumps(kb, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class LC79BotApp:
    def __init__(self, token: str):
        self.tg = TelegramAPI(token)
        self.storage = Storage()
        self.lock = threading.RLock()
        self.deposit_lock = threading.RLock()
        self.users: dict[int, dict[str, Any]] = {}
        self.sockets: dict[tuple[int, str], socketio.Client] = {}
        self.deposit_cache: dict[tuple[int, int], dict[str, Any]] = {}
        self.last_qr_msg: dict[int, int] = {}
        self.deposit_watch_gen: dict[int, int] = {}
        self.withdraw_watch_gen: dict[int, int] = {}
        self._spam_hits: dict[int, list[tuple[float, str]]] = {}
        self._spam_banned_until: dict[int, float] = {}
        self._gif_assets_dir = os.path.dirname(os.path.abspath(__file__))
        self._welcome_video_path = os.path.join(self._gif_assets_dir, "welcome.mp4")
        self._lc79_anim_path = os.path.join(self._gif_assets_dir, "lc79_anim.mp4")
        self._welcome_lock = threading.Lock()
        self.started_at = time.time()
        self.peer_bot: Any = None
        self.utils = UtilsManager(notify_fn=self.tg.send_message, edit_fn=self.tg.edit_message, delete_fn=self.tg.delete_message)
        self.running = True

    def _allowed(self, tg_id: int) -> bool:
        return True

    def _is_admin(self, tg_id: int) -> bool:
        return tg_id in config.ADMIN_TELEGRAM_IDS

    def collect_self_stats(self) -> dict[str, Any]:
        with self.lock:
            ctxs = list(self.users.values())
        known = len(ctxs)
        try:
            known = max(known, len(self.storage.list_welcome_users()))
        except Exception:
            pass
        logged_in = auto_active = wins = losses = total_bal = total_pnl = 0
        for c in ctxs:
            if c.get("client"):
                logged_in += 1
                bal = int(c.get("balance") or 0)
                init_bal = int(c.get("initial_balance") or 0)
                total_bal += bal
                if init_bal:
                    total_pnl += (bal - init_bal)
            tbls = c.get("tables") or {}
            if any(st.get("auto") for st in tbls.values()):
                auto_active += 1
            for st in tbls.values():
                wins += int(st.get("total_win") or 0)
                losses += int(st.get("total_lose") or 0)
        return {
            "enabled": True,
            "username": config.LC79_BOT_USERNAME,
            "known_users": known,
            "logged_in": logged_in,
            "auto_active": auto_active,
            "wins": wins,
            "losses": losses,
            "balance": total_bal,
            "pnl": total_pnl,
        }

    def collect_user_rows(self) -> list[dict[str, Any]]:
        rows = []
        with self.lock:
            ctxs = list(self.users.values())
        for c in ctxs:
            tbls = c.get("tables") or {}
            wins = sum(int(st.get("total_win") or 0) for st in tbls.values())
            losses = sum(int(st.get("total_lose") or 0) for st in tbls.values())
            bal = int(c.get("balance") or 0)
            init_bal = int(c.get("initial_balance") or 0)
            rows.append({
                "bot": "LC79",
                "tg_id": c.get("tg_id"),
                "tg_name": c.get("tg_name") or c.get("nickname") or "",
                "tg_username": c.get("tg_username") or "",
                "logged_in": bool(c.get("client")),
                "auto": any(st.get("auto") for st in tbls.values()),
                "wins": wins,
                "losses": losses,
                "balance": bal,
                "pnl": (bal - init_bal) if init_bal else 0,
            })
        return rows

    def stop_all_auto(self) -> int:
        cnt = 0
        with self.lock:
            ctxs = list(self.users.values())
        for c in ctxs:
            for st in (c.get("tables") or {}).values():
                if st.get("auto"):
                    st["auto"] = False
                    cnt += 1
        return cnt

    def collect_admin_stats(self) -> dict[str, Any]:
        sw_stats = self.peer_bot.collect_self_stats() if self.peer_bot else {"enabled": False}
        return {
            "uptime_sec": int(time.time() - self.started_at),
            "lc79": self.collect_self_stats(),
            "sunwin": sw_stats,
        }

    def collect_all_user_rows(self) -> list[dict[str, Any]]:
        rows = self.collect_user_rows()
        if self.peer_bot:
            rows.extend(self.peer_bot.collect_user_rows())
        rows.sort(key=lambda r: (not r.get("auto"), not r.get("logged_in"), -(r.get("wins") or 0)))
        return rows


    def _capture_tg_profile(self, ctx: dict[str, Any], from_user: dict[str, Any] | None) -> None:
        if not from_user:
            return
        first = str(from_user.get("first_name") or "").strip()
        last = str(from_user.get("last_name") or "").strip()
        full_name = f"{first} {last}".strip()
        uname = str(from_user.get("username") or "").strip()
        if full_name:
            ctx["tg_name"] = full_name
        if uname:
            ctx["tg_username"] = uname
        tid_i = int(ctx.get("tg_id") or 0)
        ctx["is_vip"] = True
        ctx["is_admin"] = self._is_admin(tid_i)

    def _send_lc79_intro_bundle(self, tg_id: int, *, repeat: bool = False) -> None:
        if os.path.exists(self._lc79_anim_path):
            cap_anim = (
                "⭐️ <b>SPIDERMAN AUTO CƯỢC LC79</b>\n⚡️ <i>UY TÍN - NHANH GỌN - KIẾM LÃI</i>"
                if not repeat
                else "⭐️ <b>SPIDERMAN AUTO CƯỢC LC79</b>\n⚡️ <i>Chào anh em quay lại — chúc phiên mới xanh rực!</i>"
            )
            self.tg.send_animation(tg_id, self._lc79_anim_path, cap_anim)
        if os.path.exists(self._welcome_video_path):
            cap_vid = (
                "⭐️ <b>SPIDERMAN AUTO CƯỢC LC79</b>\n<i>Chào mừng anh em — bấm /start để mở bảng điều khiển.</i>"
                if not repeat
                else "⭐️ <b>SPIDERMAN AUTO CƯỢC LC79</b>\n<i>Phiên mới sẵn sàng — bật auto ngay!</i>"
            )
            self.tg.send_video(tg_id, self._welcome_video_path, cap_vid)

    def _maybe_send_welcome_video(self, tg_id: int) -> None:
        if not os.path.exists(self._lc79_anim_path) and not os.path.exists(self._welcome_video_path):
            return
        now = time.time()
        with self._welcome_lock:
            last_sent = self.storage.get_welcome_last_sent(tg_id)
            if last_sent > 0 and (now - last_sent) < config.WELCOME_REPEAT_INTERVAL:
                return
            self.storage.set_welcome_last_sent(tg_id, now)
        threading.Thread(
            target=self._send_lc79_intro_bundle,
            kwargs={"tg_id": tg_id, "repeat": False},
            daemon=True,
        ).start()

    def _welcome_repeat_loop(self) -> None:
        while self.running:
            try:
                if os.path.exists(self._lc79_anim_path) or os.path.exists(self._welcome_video_path):
                    now = time.time()
                    for uid, last_sent in self.storage.list_welcome_users():
                        if not self._allowed(uid):
                            continue
                        if last_sent > 0 and (now - last_sent) >= config.WELCOME_REPEAT_INTERVAL:
                            with self._welcome_lock:
                                cur_last = self.storage.get_welcome_last_sent(uid)
                                if (now - cur_last) >= config.WELCOME_REPEAT_INTERVAL:
                                    self.storage.set_welcome_last_sent(uid, now)
                                else:
                                    continue
                            self._send_lc79_intro_bundle(uid, repeat=True)
            except Exception:
                pass
            time.sleep(60)

    def _check_spam(self, tg_id: int, action_key: str = "") -> tuple[bool, int]:
        now = time.time()
        window_sec = 8.0
        max_events = 10
        dup_window_sec = 2.5
        dup_max = 4
        ban_sec = 60

        with self.lock:
            until = float(self._spam_banned_until.get(tg_id) or 0.0)
            if now < until:
                return False, 0
            if until and now >= until:
                self._spam_banned_until.pop(tg_id, None)
                self._spam_hits.pop(tg_id, None)

            hits = [h for h in self._spam_hits.get(tg_id, []) if now - h[0] <= window_sec]
            hits.append((now, str(action_key or "")))
            self._spam_hits[tg_id] = hits

            dup_hits = sum(1 for ts, k in hits if action_key and k == str(action_key) and (now - ts) <= dup_window_sec)
            if len(hits) > max_events or dup_hits >= dup_max:
                self._spam_banned_until[tg_id] = now + ban_sec
                self._spam_hits.pop(tg_id, None)
                return False, ban_sec
            return True, 0

    def _get_user(self, tg_id: int) -> dict[str, Any]:
        with self.lock:
            if tg_id in self.users:
                return self.users[tg_id]
            saved_user = self.storage.load_user(tg_id)
            client: LC79Client | None = None
            if saved_user and saved_user.get("jwt"):
                client = LC79Client(
                    username=saved_user["username"],
                    nickname=saved_user["nickname"],
                    access_token=saved_user["access_token"],
                    jwt=saved_user["jwt"],
                    password_md5=saved_user.get("password_md5") or "",
                )
                client.on_auth_rotated = lambda u, n, a, j, tid=tg_id: self._on_auth_rotated(tid, u, n, a, j)
            tables = {
                tk: _new_table_state(tk, self.storage.load_table_settings(tg_id, tk))
                for tk in ("md5", "tx", "xd")
            }
            bal = int((saved_user or {}).get("last_balance") or 0)
            init_bal = int((saved_user or {}).get("initial_balance") or bal)
            for st in tables.values():
                st["balance"] = bal
                st["initial_balance"] = init_bal
            ctx = {
                "tg_id": tg_id,
                "username": (saved_user or {}).get("username", ""),
                "nickname": (saved_user or {}).get("nickname", ""),
                "balance": bal,
                "initial_balance": init_bal,
                "client": client,
                "tables": tables,
                "reserved_bets": 0,
                "input_state": None,
                "last_bal_sync": 0.0,
            }
            self.users[tg_id] = ctx
            return ctx

    def _on_auth_rotated(self, tg_id: int, username: str, nickname: str, access: str, jwt: str) -> None:
        with self.lock:
            ctx = self.users.get(tg_id)
            bal = int(ctx["balance"]) if ctx else 0
            if ctx:
                ctx["nickname"] = nickname
        self.storage.save_user_auth(
            tg_id, username=username, nickname=nickname, access_token=access, jwt=jwt, balance=bal
        )

    def _apply_balance(self, ctx: dict[str, Any], new_bal: int) -> bool:
        with self.lock:
            old_bal = int(ctx["balance"])
            val = int(new_bal)
            ctx["balance"] = val
            ctx["last_bal_sync"] = time.time()
            if not ctx.get("initial_balance"):
                ctx["initial_balance"] = val
            for st in ctx["tables"].values():
                st["balance"] = val
                st["initial_balance"] = int(ctx["initial_balance"])
        self.storage.update_balance(ctx["tg_id"], val)
        return val != old_bal

    def _sync_balance(self, ctx: dict[str, Any], force: bool = False, min_age: float = 8.0) -> int | None:
        client: LC79Client | None = ctx.get("client")
        if not client:
            return None
        now = time.time()
        if not force and (now - ctx.get("last_bal_sync", 0.0) < min_age):
            return int(ctx["balance"])
        bal = client.get_balance()
        if bal is not None:
            with self.lock:
                has_unacked = any(
                    bool((st.get("pending") or {}).get("sent"))
                    and not bool((st.get("pending") or {}).get("placed"))
                    and not bool((st.get("pending") or {}).get("done"))
                    for st in (ctx.get("tables") or {}).values()
                )
                if not has_unacked:
                    ctx["reserved_bets"] = 0
            self._apply_balance(ctx, int(bal))
        return bal

    def _auto_withdraw_full_on_tp(self, tg_id: int, table_key: str) -> None:
        with self.lock:
            ctx = self.users.get(tg_id)
            if not ctx:
                return
            client = ctx.get("client")
            st = ctx["tables"][table_key]
            if not client or not st.get("auto_withdraw", False) or int(st.get("stop_win") or 0) < 200_000:
                return
        try:
            bal = self._sync_balance(ctx, force=True)
            if bal is None:
                bal = int(ctx.get("balance") or 0)
            banks = client.get_linked_banks()
            if not banks:
                self.tg.send_message(tg_id, "⚠️ <b>Auto rút TP</b> tạm bỏ qua: tài khoản chưa có ngân hàng liên kết.")
                return
            if int(bal) < 200_000:
                self.tg.send_message(
                    tg_id,
                    f"ℹ️ <b>Auto rút TP</b> tạm bỏ qua: số dư hiện tại <code>{ui.fmt(int(bal))}đ</code> dưới mức rút tối thiểu 200.000đ.",
                )
                return
            res = client.withdraw(int(bal), bank_index=banks[0]["index"])
            if res.get("current_money") is not None:
                self._apply_balance(ctx, int(res["current_money"]))
            else:
                self._sync_balance(ctx, force=True)
            sent_wd_id = self.tg.send_message(
                tg_id,
                f"💸 <b>ĐÃ GỬI LỆNH AUTO RÚT FULL (CHẠM TP)</b>\n"
                f"• Số tiền: <b><code>{ui.fmt(res['amount'])}đ</code></b>\n"
                f"• Ngân hàng: <b>{ui.esc(res['bank'])}</b> (••••{ui.esc(res['account_tail'])})\n"
                f"• Trạng thái: <i>{ui.esc(res['message'])} (tự kiểm tra mỗi 15s)</i>",
            )
            self._start_withdraw_watcher(tg_id, res, sent_wd_id)
        except Exception as exc:
            self.tg.send_message(tg_id, f"⚠️ <b>Auto rút TP thất bại:</b> {ui.esc(str(exc)[:180])}")

    def _risk_block(self, ctx: dict[str, Any], st: dict[str, Any], amount: int) -> str | None:
        today = _vn_today()
        if st["day"] != today:
            st["day"], st["day_bet"] = today, 0
        pnl = int(ctx["balance"]) - int(ctx["initial_balance"] or ctx["balance"])
        if st["stop_loss"] and pnl <= -int(st["stop_loss"]):
            return f"Chạm dừng lỗ ({ui.signed(pnl)})"
        if st["stop_win"] and pnl >= int(st["stop_win"]):
            return f"Chạm chốt lãi ({ui.signed(pnl)})"
        available = int(ctx["balance"]) - int(ctx.get("reserved_bets") or 0)
        if amount > available:
            return f"Số dư không đủ ({ui.fmt(available)}đ)"
        return None

    def _push_live_card(
        self,
        tg_id: int,
        table_key: str,
        *,
        force_new: bool = False,
        force_edit: bool = False,
        keep_old: bool = False,
    ) -> None:
        with self.lock:
            ctx = self.users.get(tg_id)
            if not ctx:
                return
            st = ctx["tables"][table_key]
            card = st.get("card") or {
                "sid": st.get("session_id") or "—",
                "phase": "BETTING",
                "pred": None,
                "p_side": 0.5,
                "status_note": "Đang chờ phiên mới...",
            }
            now = time.time()
            msg_id = st.get("card_msg_id")
            cur_sid = str(card.get("sid") or st.get("session_id") or "")
            same_sid = bool(msg_id and cur_sid and str(st.get("card_sid") or "") == cur_sid)
            if not force_new and not force_edit and msg_id and (now - st.get("card_last_edit", 0.0) < config.CARD_EDIT_MIN_INTERVAL):
                return
            text, kb = ui.render_live_card(table_key, st, card)
            digest = _render_digest(text, kb)
            if not force_new and msg_id and digest == st.get("card_last_hash"):
                return
            if force_new and same_sid:
                force_new = False

        if force_new or not msg_id:
            if msg_id and not keep_old:
                self.tg.delete_message(tg_id, int(msg_id))
            new_id = self.tg.send_message(tg_id, text, kb)
            if new_id:
                with self.lock:
                    st["card_msg_id"] = new_id
                    st["card_sid"] = cur_sid
                    st["card_last_edit"] = time.time()
                    st["card_last_hash"] = digest
            return

        ok = self.tg.edit_message(tg_id, int(msg_id), text, kb)
        if ok:
            with self.lock:
                st["card_last_edit"] = time.time()
                st["card_last_hash"] = digest
        else:
            new_id = self.tg.send_message(tg_id, text, kb)
            if new_id:
                with self.lock:
                    st["card_msg_id"] = new_id
                    st["card_last_edit"] = time.time()
                    st["card_last_hash"] = digest

    def _ensure_table_running(self, tg_id: int, table_key: str) -> tuple[bool, str]:
        ctx = self._get_user(tg_id)
        client: LC79Client | None = ctx.get("client")
        if not client:
            return False, "Bạn chưa đăng nhập LC79"
        st = ctx["tables"][table_key]
        if st.get("running"):
            return True, "Bàn đang chạy"

        if config.TABLES[table_key]["kind"] == "xd":
            records = client.get_xocdia_history(40)
        else:
            records = fetch_history(table_key, config.MAX_HISTORY)
        if records:
            with self.lock:
                st["engine"].ingest(records)

        with self.lock:
            st["running"] = True
            st["gen"] += 1
            gen = st["gen"]

        threading.Thread(target=self._ws_worker, args=(tg_id, table_key, gen), daemon=True).start()
        threading.Thread(target=self._sync_worker, args=(tg_id, table_key, gen), daemon=True).start()
        return True, f"Đã kết nối {config.TABLES[table_key]['short']}"

    def _stop_table_socket(self, tg_id: int, table_key: str) -> None:
        with self.lock:
            ctx = self.users.get(tg_id)
            if ctx:
                st = ctx["tables"][table_key]
                self._release_reservation(ctx, st.get("pending"))
                st["auto"] = False
                st["running"] = False
                st["ws_connected"] = False
                st["gen"] += 1
            sock = self.sockets.pop((tg_id, table_key), None)
        if sock:
            try:
                sock.disconnect()
            except Exception:
                pass

    def _release_reservation(self, ctx: dict[str, Any], pend: dict[str, Any] | None) -> None:
        if not pend or not pend.get("reserved"):
            return
        ctx["reserved_bets"] = max(0, int(ctx.get("reserved_bets") or 0) - int(pend.get("bet") or 0))
        pend["reserved"] = False

    def _open_round(self, tg_id: int, table_key: str, sid: Any, md5_before: str = "") -> None:
        if sid is None:
            return
        ctx = self._get_user(tg_id)
        self._sync_balance(ctx, force=False, min_age=8.0)

        with self.lock:
            st = ctx["tables"][table_key]
            sid_str = str(sid)
            if md5_before:
                st["last_md5_seen"][sid_str] = md5_before
                if len(st["last_md5_seen"]) > 100:
                    st["last_md5_seen"].pop(next(iter(st["last_md5_seen"])), None)
            if str(st.get("last_open_sid")) == sid_str:
                if md5_before and st.get("card"):
                    st["card"]["md5_before"] = md5_before
                return
            st["session_id"] = sid
            st["last_open_sid"] = sid

            if config.TABLES[table_key]["kind"] == "xd":
                info = st["engine"].predict()
            else:
                info = st["engine"].predict(st["play_mode"])
            pred = info["side"]
            p_side = float(info.get("p") or 0.51)

            pend = {
                "sid": sid,
                "table": table_key,
                "pred": pred,
                "p_side": p_side,
                "pred_info": info,
                "bridge": info.get("bridge", "—"),
                "md5_before": md5_before or st["last_md5_seen"].get(sid_str, ""),
                "sent": False,
                "placed": False,
                "bet": 0,
                "legs": [],
                "reserved": False,
                "balance_before": int(ctx["balance"]),
                "done": False,
            }
            st["pending"] = pend
            st["card"] = {
                "sid": sid,
                "phase": "BETTING",
                "pred": pred,
                "p_side": p_side,
                "md5_before": pend["md5_before"],
                "md5_raw": "",
                "md5_after": "",
                "md5_match": None,
                "placed": False,
                "bet": 0,
                "status_note": "",
            }

        with self.lock:
            st["card_msg_id"] = None
            st["card_sid"] = None
            st["card_last_hash"] = ""

    def _try_place_bet(self, tg_id: int, table_key: str, sio: socketio.Client) -> None:
        cfg = config.TABLES[table_key]
        ai_req: dict[str, Any] | None = None
        with self.lock:
            ctx = self.users.get(tg_id)
            if not ctx:
                return
            st = ctx["tables"][table_key]
            pend = st.get("pending")
            if not st["auto"] or not pend or pend["pred"] is None or pend["sent"] or pend["done"]:
                return
            if pend.get("ai_busy"):
                return

            main_amt = calc_ai_bet(
                balance=int(ctx["balance"]),
                base_bet=int(st.get("base_bet") or config.DEFAULT_BASE_BET),
                p_side=float(pend.get("p_side") or 0.5),
                win_streak=int(st.get("win_streak") or 0),
                lose_streak=int(st.get("lose_streak") or 0),
                play_mode=st.get("play_mode") or config.DEFAULT_PLAY_MODE,
                ai_min_bet=int(st.get("ai_min_bet") or 0),
                ai_max_bet=int(st.get("ai_max_bet") or 0),
                round_idx=int(st.get("round_idx") or 0),
                last_bet=int(st.get("last_bet") or 0),
                recent_bets=list(st.get("recent_bets") or []),
                pnl=int(ctx["balance"]) - int(ctx["initial_balance"] or ctx["balance"]),
                stop_win=int(st.get("stop_win") or 0),
                stop_loss=int(st.get("stop_loss") or 0),
                is_xocdia=(cfg["kind"] == "xd"),
            )
            pm_now = config.normalize_play_mode(st.get("play_mode"))
            if ai_is_enabled() and not pend.get("ai_done"):
                is_xd_tbl = cfg["kind"] == "xd"
                bal_now = int(ctx["balance"])
                ai_base = max(2000 if is_xd_tbl else 1000, int(round(bal_now * 0.035 / 1000.0)) * 1000) if bal_now > 0 else (2000 if is_xd_tbl else 5000)
                ai_lo, ai_hi = resolve_ai_bounds(bal_now, ai_base, 0, 0, is_xocdia=is_xd_tbl)
                pend["ai_busy"] = True
                ai_req = {
                    "table_key": table_key,
                    "sid": pend.get("sid"),
                    "recent_road": st["engine"].recent_road(20),
                    "quant_side": str(pend["pred"]),
                    "quant_p": float(pend.get("p_side") or 0.5),
                    "balance": bal_now,
                    "low": ai_lo,
                    "high": ai_hi,
                    "fallback_amount": main_amt,
                    "win_streak": int(st.get("win_streak") or 0),
                    "lose_streak": int(st.get("lose_streak") or 0),
                    "pnl": bal_now - int(ctx["initial_balance"] or bal_now),
                    "stop_win": int(st.get("stop_win") or 0),
                    "stop_loss": int(st.get("stop_loss") or 0),
                    "prev_bet": int(st.get("last_bet") or 0),
                }

        adv = None
        if ai_req is not None:
            try:
                adv = ai_advise_bet(**ai_req)
            except Exception:
                adv = None

        with self.lock:
            ctx = self.users.get(tg_id)
            if not ctx:
                return
            st = ctx["tables"][table_key]
            pend = st.get("pending")
            if ai_req is not None and pend:
                pend["ai_busy"] = False
                pend["ai_done"] = True
            if not st["auto"] or not pend or pend["pred"] is None or pend["sent"] or pend["done"]:
                return
            if adv:
                pend["pred"] = adv["side"]
                if pm_now == "ai" and (adv["amount"] != int(st.get("last_bet") or 0) or ai_req["high"] <= ai_req["low"]):
                    main_amt = adv["amount"]
                if st.get("card"):
                    st["card"]["pred"] = adv["side"]
                    if adv.get("reason"):
                        st["card"]["status_note"] = f"AI: {adv['reason']}"
            if cfg["kind"] == "xd":
                legs = st["engine"].build_bet_plan(
                    main_side=pend["pred"],
                    main_amount=main_amt,
                    p_side=float(pend.get("p_side") or 0.5),
                    balance=int(ctx["balance"]),
                    lot_enabled=True,
                    lot_quad_enabled=True,
                    lot_ratio=int(st.get("lot_ratio") or 20),
                    round_idx=int(st.get("round_idx") or 0),
                    pred_info=pend.get("pred_info"),
                )
            else:
                legs = [{"type": pend["pred"], "amount": main_amt, "role": "main"}]
            total_amt = sum(int(x["amount"]) for x in legs)
            block = self._risk_block(ctx, st, total_amt)
            notify_low_bal = False
            if st.get("low_bal_locked") or (block and block.startswith("Số dư không đủ")):
                # Once low balance hits during an auto session, stay prediction-only even if money arrives later!
                # User must turn Auto OFF and back ON to resume betting.
                st["low_bal_locked"] = True
                if st.get("card"):
                    st["card"]["status_note"] = "⚠️ Số dư không đủ — tắt rồi bật lại Auto để cược"
                if not st.get("low_bal_warned"):
                    st["low_bal_warned"] = True
                    notify_low_bal = True
                notify_block = ""
                pred = None
                legs_to_send = []
            elif block:
                st["auto"] = False
                if st.get("card"):
                    st["card"]["status_note"] = f"Tự dừng: {block}"
                notify_block = block
                pred = None
                legs_to_send = []
            else:
                st["low_bal_warned"] = False
                notify_block = ""
                pend["sent"] = True
                pend["bet"] = total_amt
                pend["legs"] = legs
                pend["reserved"] = True
                ctx["reserved_bets"] = int(ctx.get("reserved_bets") or 0) + total_amt
                st["round_idx"] = int(st.get("round_idx") or 0) + 1
                st["last_bet"] = main_amt
                rb = list(st.get("recent_bets") or [])
                rb.append(main_amt)
                st["recent_bets"] = rb[-6:]
                pred = pend["pred"]
                legs_to_send = list(legs)
                if st.get("card"):
                    st["card"]["bet"] = total_amt
                    st["card"]["legs"] = legs
                    st["card"]["status_note"] = "Đang gửi lệnh..."

        if notify_low_bal:
            self._push_live_card(tg_id, table_key, force_edit=True)
            self.tg.send_message(
                tg_id,
                f"⚠️ <b>{cfg['short']}</b>: Số dư không đủ — bot tạm <b>không vào tiền</b> và vẫn tiếp tục <b>dự đoán</b>.\n<i>Khi nạp thêm tiền, hãy <b>tắt rồi bật lại Auto</b> để bắt đầu cược lại.</i>",
            )
            return

        if notify_block:
            self._push_live_card(tg_id, table_key, force_edit=True)
            if notify_block.startswith("Chạm chốt lãi"):
                self.tg.send_message(
                    tg_id,
                    f"🏆 <b>CHỐT LÃI · {cfg['short']}</b>\n<i>{ui.esc(notify_block)}</i>",
                )
            elif notify_block.startswith("Chạm dừng lỗ"):
                self.tg.send_message(
                    tg_id,
                    f"🛡 <b>CHỐT LỖ · {cfg['short']}</b>\n<i>{ui.esc(notify_block)}</i>",
                )
            else:
                self.tg.send_message(tg_id, f"🛑 <b>Dừng {cfg['short']}</b>: {ui.esc(notify_block)}")
            if (
                notify_block.startswith("Chạm chốt lãi")
                and st.get("auto_withdraw", False)
                and int(st.get("stop_win") or 0) >= 200_000
                and ctx.get("client")
            ):
                threading.Thread(
                    target=self._auto_withdraw_full_on_tp,
                    args=(tg_id, table_key),
                    daemon=True,
                ).start()
            return

        if pred and legs_to_send:
            def _ack(*args: Any) -> None:
                data = args[0] if args else None
                rejected = isinstance(data, dict) and (
                    bool(data.get("error"))
                    or data.get("success") is False
                    or data.get("status") in (False, 0, "error", "fail", "failed")
                )
                with self.lock:
                    if pend.get("done"):
                        return
                    if rejected:
                        self._release_reservation(ctx, pend)
                        if st.get("card"):
                            st["card"]["placed"] = False
                            st["card"]["status_note"] = "Server từ chối lệnh"
                    else:
                        if not pend["placed"]:
                            pend["placed"] = True
                            st["day_bet"] += pend["bet"]
                        if st.get("card"):
                            st["card"]["placed"] = True
                            st["card"]["status_note"] = ""
                self._push_live_card(tg_id, table_key, force_edit=True, keep_old=True)
                if not rejected:
                    def _reload_after_bet() -> None:
                        time.sleep(0.4)
                        self._sync_balance(ctx, force=True)
                        self._push_live_card(tg_id, table_key, force_edit=True, keep_old=True)
                    threading.Thread(target=_reload_after_bet, daemon=True).start()

            try:
                for leg in legs_to_send:
                    sio.emit(
                        "bet",
                        {"type": leg["type"], "amount": int(leg["amount"])},
                        namespace=cfg["namespace"],
                        callback=_ack if leg.get("role") == "main" else None,
                    )
            except Exception as exc:
                with self.lock:
                    self._release_reservation(ctx, pend)
                    pend["placed"] = False
                    if st.get("card"):
                        st["card"]["placed"] = False
                        st["card"]["status_note"] = f"Lỗi gửi: {str(exc)[:30]}"
                self._push_live_card(tg_id, table_key, force_edit=True, keep_old=True)

    def _settle_round(self, tg_id: int, table_key: str, res_data: dict[str, Any], pend: dict[str, Any] | None) -> None:
        is_xd = config.TABLES[table_key]["kind"] == "xd"
        actual_raw = str(res_data.get("resultTruyenThong") or "").strip()
        if is_xd:
            actual = actual_raw.lower()
            if actual not in (config.XD_CHAN, config.XD_LE):
                return
            dice = list(res_data.get("dices") or [])
            total_pt = None
            result_vi = str(res_data.get("resultVi") or "").strip().lower()
            md5_raw = ""
            valid_sides = (config.XD_CHAN, config.XD_LE)
        else:
            actual = actual_raw
            if actual not in (config.TAI, config.XIU):
                return
            dice = res_data.get("dices") or []
            try:
                dice = [int(x) for x in dice]
            except Exception:
                dice = []
            total_pt = sum(dice) if len(dice) == 3 else None
            result_vi = ""
            md5_raw = str(res_data.get("md5Raw") or "").strip()
            valid_sides = (config.TAI, config.XIU)

        with self.lock:
            ctx = self.users.get(tg_id)
            if not ctx:
                return
            st = ctx["tables"][table_key]
            sid = (pend or {}).get("sid") or (parse_md5_raw_session(md5_raw) if md5_raw else None) or st.get("session_id") or "?"
            sid_str = str(sid)
            md5_before = str((pend or {}).get("md5_before") or st["last_md5_seen"].get(sid_str, "") or "")
            md5_after, md5_match = verify_md5_pair(md5_before, md5_raw) if md5_raw else ("", None)

            if is_xd:
                st["engine"].ingest([{"session": sid, "result": actual, "vi": result_vi, "dices": dice}])
            else:
                st["engine"].ingest([{"session": sid, "result": actual, "total": total_pt, "dice": dice}])
            pred = (pend or {}).get("pred")
            p_side = float((pend or {}).get("p_side") or 0.5)
            if pred in valid_sides:
                st["engine"].record(pred, p_side, actual)

            placed = bool((pend or {}).get("placed"))
            bet_amt = int((pend or {}).get("bet") or 0)
            legs_done = list((pend or {}).get("legs") or [])
            pred_ok = None if pred not in valid_sides else (pred == actual)
            bal_before = int((pend or {}).get("balance_before") or ctx["balance"])

            if placed:
                if pred_ok:
                    st["total_win"] += 1
                    st["win_streak"] += 1
                    st["lose_streak"] = 0
                else:
                    st["total_lose"] += 1
                    st["lose_streak"] += 1
                    st["win_streak"] = 0

            self._release_reservation(ctx, pend)
            if pend:
                pend["done"] = True

        real_bal = self._sync_balance(ctx, force=True)
        delta: int | None = None
        if placed and real_bal is not None:
            delta = int(real_bal) - bal_before
        elif placed:
            delta = int(round(bet_amt * config.WIN_NET_RATE)) if pred_ok else -bet_amt

        self.storage.save_bet_record(tg_id, table_key, {
            "sid": sid,
            "pred": pred,
            "res": actual,
            "dice": dice,
            "total": total_pt,
            "pred_ok": pred_ok,
            "placed": placed,
            "bet": bet_amt,
            "delta": delta,
            "md5_before": md5_before,
            "md5_raw": md5_raw,
            "md5_after": md5_after,
            "md5_match": md5_match,
            "confidence": p_side,
            "reason": (pend or {}).get("bridge", ""),
            "ts": time.time(),
        })

        with self.lock:
            st["card"] = {
                "sid": sid,
                "phase": "SETTLED",
                "pred": pred,
                "p_side": p_side,
                "actual": actual,
                "dice": dice,
                "total": total_pt,
                "pred_ok": pred_ok,
                "placed": placed,
                "bet": bet_amt,
                "legs": legs_done,
                "delta": delta,
                "md5_before": md5_before,
                "md5_raw": md5_raw,
                "md5_after": md5_after,
                "md5_match": md5_match,
            }

        try:
            ai_record_outcome(table_key, sid, actual)
        except Exception:
            pass

        if st.get("card_msg_id"):
            self._push_live_card(tg_id, table_key, force_edit=True)

    def _ws_worker(self, tg_id: int, table_key: str, gen: int) -> None:
        cfg = config.TABLES[table_key]
        ctx = self._get_user(tg_id)
        st = ctx["tables"][table_key]
        client: LC79Client | None = ctx.get("client")
        if not client or not client.jwt:
            return

        http_url = cfg["ws_url"].replace("wss://", "https://").replace("ws://", "http://")
        sio = socketio.Client(
            reconnection=True,
            reconnection_attempts=99999,
            reconnection_delay=2,
            logger=False,
            engineio_logger=False,
        )
        with self.lock:
            self.sockets[(tg_id, table_key)] = sio

        @sio.event(namespace=cfg["namespace"])
        def connect() -> None:
            with self.lock:
                if st["gen"] != gen:
                    return
                st["ws_connected"] = True
            try:
                sio.emit("get-current-my-info", namespace=cfg["namespace"])
            except Exception:
                pass

        @sio.event(namespace=cfg["namespace"])
        def disconnect() -> None:
            with self.lock:
                if st["gen"] == gen:
                    st["ws_connected"] = False

        @sio.on("new-session", namespace=cfg["namespace"])
        def on_new_session(d: dict[str, Any]) -> None:
            if st["gen"] != gen:
                return
            self._open_round(tg_id, table_key, d.get("id"), str(d.get("md5") or "").strip())

        @sio.on("tick-update", namespace=cfg["namespace"])
        def on_tick(d: dict[str, Any]) -> None:
            if st["gen"] != gen:
                return
            state_str = str(d.get("state") or "").upper()
            with self.lock:
                card = st.get("card")
                phase_changed = False
                raw_jp = d.get("jackpot")
                if raw_jp is not None:
                    try:
                        jp_val = int(float(raw_jp))
                        if jp_val > 0:
                            st["jackpot"] = jp_val
                    except Exception:
                        pass
                if card and str(card.get("sid")) == str(d.get("id") or card.get("sid")):
                    raw_tk = d.get("tick")
                    card["tick"] = raw_tk
                    if raw_tk is not None:
                        try:
                            close_tk = 19 if table_key == "tx" else (12 if table_key == "md5" else 0)
                            card["bet_remaining"] = max(0, int(raw_tk) - close_tk) if state_str == "BETTING" else 0
                        except Exception:
                            pass
                    if st.get("jackpot"):
                        card["jackpot"] = int(st["jackpot"])
                    if state_str in ("REFUNDING", "SHOW_RESULT") and card.get("phase") != state_str:
                        card["phase"] = state_str
                        phase_changed = True
            if state_str == "BETTING":
                if not st.get("pending") and d.get("id"):
                    self._open_round(tg_id, table_key, d.get("id"))
                self._try_place_bet(tg_id, table_key, sio)
                now_t = time.time()
                if table_key in ("tx", "md5") and st.get("card_msg_id") and (now_t - float(st.get("last_live_edit") or 0.0)) >= 2.5:
                    st["last_live_edit"] = now_t
                    threading.Thread(
                        target=self._push_live_card,
                        args=(tg_id, table_key),
                        kwargs={"force_edit": True},
                        daemon=True,
                    ).start()
            elif state_str in ("REFUNDING", "SHOW_RESULT") and phase_changed and st.get("card_msg_id"):
                self._push_live_card(tg_id, table_key, force_edit=True)

        @sio.on("jackpot-update", namespace=cfg["namespace"])
        def on_jackpot(d: dict[str, Any]) -> None:
            if st["gen"] != gen or not isinstance(d, dict):
                return
            try:
                val = int(float(d.get("amount") or 0))
                if val > 0:
                    with self.lock:
                        st["jackpot"] = val
                        if st.get("card"):
                            st["card"]["jackpot"] = val
                    now_j = time.time()
                    if table_key == "tx" and st.get("card_msg_id") and (now_j - float(st.get("last_live_edit") or 0.0)) >= 2.5:
                        st["last_live_edit"] = now_j
                        threading.Thread(
                            target=self._push_live_card,
                            args=(tg_id, table_key),
                            kwargs={"force_edit": True},
                            daemon=True,
                        ).start()
            except Exception:
                pass

        @sio.on("your-info", namespace=cfg["namespace"])
        def on_your_info(d: dict[str, Any]) -> None:
            if st["gen"] != gen or not isinstance(d, dict):
                return
            if "balance" in d and d["balance"] is not None:
                try:
                    self._apply_balance(ctx, int(float(d["balance"])))
                except Exception:
                    pass

        @sio.on("won-session", namespace=cfg["namespace"])
        def on_won_session(d: dict[str, Any]) -> None:
            if st["gen"] != gen or not isinstance(d, dict):
                return
            if "balance" in d and d["balance"] is not None:
                try:
                    self._apply_balance(ctx, int(float(d["balance"])))
                except Exception:
                    pass

        @sio.on("bet-result", namespace=cfg["namespace"])
        def on_bet_result(d: dict[str, Any]) -> None:
            if st["gen"] != gen or not isinstance(d, dict):
                return
            if "postBalance" in d:
                try:
                    bal = int(float(d["postBalance"]))
                    self._apply_balance(ctx, bal)
                    with self.lock:
                        pend = st.get("pending")
                        if pend:
                            self._release_reservation(ctx, pend)
                            if pend.get("sent") and not pend.get("placed"):
                                pend["placed"] = True
                                st["day_bet"] += pend["bet"]
                            if st.get("card"):
                                st["card"]["placed"] = True
                                st["card"]["status_note"] = ""
                except Exception:
                    pass
                self._push_live_card(tg_id, table_key, force_edit=True)

        @sio.on("session-result", namespace=cfg["namespace"])
        def on_result(d: dict[str, Any]) -> None:
            if st["gen"] != gen:
                return
            with self.lock:
                pend = st.get("pending")
                st["pending"] = None
            threading.Thread(
                target=self._settle_round, args=(tg_id, table_key, d, pend), daemon=True
            ).start()

        try:
            sio.connect(
                http_url,
                socketio_path=cfg["ws_path"],
                namespaces=[cfg["namespace"]],
                transports=["websocket"],
                auth={"token": client.jwt},
                headers={"User-Agent": "Mozilla/5.0", "Origin": cfg["origin"]},
            )
            sio.wait()
        except Exception as exc:
            log.warning("WS %s err: %s", table_key, str(exc)[:100])
            with self.lock:
                if st["gen"] == gen:
                    st["ws_connected"] = False

    def _sync_worker(self, tg_id: int, table_key: str, gen: int) -> None:
        ctx = self._get_user(tg_id)
        st = ctx["tables"][table_key]
        last_hist = 0.0
        while self.running and st["running"] and st["gen"] == gen:
            try:
                now = time.time()
                old_bal = int(ctx["balance"])
                new_bal = self._sync_balance(ctx, force=True)
                if new_bal is not None and int(new_bal) != old_bal:
                    if st.get("card_msg_id"):
                        self._push_live_card(tg_id, table_key, force_edit=True)

                if now - last_hist >= config.SYNC_INTERVAL:
                    if config.TABLES[table_key]["kind"] != "xd":
                        rows = fetch_history(table_key, config.MAX_HISTORY)
                        if rows:
                            with self.lock:
                                st["engine"].ingest(rows)
                    last_hist = now
            except Exception:
                pass
            time.sleep(config.BALANCE_SYNC_INTERVAL)

    def _send_deposit_qr(self, tg_id: int, amount: int) -> None:
        ctx = self._get_user(tg_id)
        client: LC79Client | None = ctx.get("client")
        if not client:
            self.tg.send_message(tg_id, "⚠️ Vui lòng /login trước.")
            return

        key = (tg_id, int(amount))
        with self.deposit_lock:
            cached = self.deposit_cache.get(key)
        now = time.time()
        if cached:
            dep = cached["deposit"]
            remain = (float(dep["created_at"]) + int(dep["expired"])) - now
            if remain >= config.QR_CACHE_MIN_REMAINING:
                with self.deposit_lock:
                    old_qr_id = self.last_qr_msg.pop(tg_id, None)
                if old_qr_id:
                    self.tg.delete_message(tg_id, old_qr_id)
                caption, kb = ui.render_deposit_qr_caption(dep)
                sent_id = self.tg.send_photo(tg_id, cached["png"], caption, kb, filename=f"qr_{amount}.png")
                if sent_id:
                    with self.deposit_lock:
                        self.last_qr_msg[tg_id] = sent_id
                else:
                    sent_id = self.tg.send_message(tg_id, caption, kb)
                self._start_deposit_watcher(tg_id, dep, sent_id)
                return

        wait_id = self.tg.send_message(tg_id, f"⏳ Đang tạo QR <code>{ui.fmt(amount)}đ</code>...")
        try:
            deposit = client.create_deposit(amount)
            png = build_qr_png(deposit)
            caption, kb = ui.render_deposit_qr_caption(deposit)
            with self.deposit_lock:
                self.deposit_cache[key] = {"deposit": deposit, "png": png}
                old_qr_id = self.last_qr_msg.pop(tg_id, None)
            if wait_id:
                self.tg.delete_message(tg_id, wait_id)
            if old_qr_id:
                self.tg.delete_message(tg_id, old_qr_id)
            sent_id = self.tg.send_photo(tg_id, png, caption, kb, filename=f"qr_nap_{amount}.png")
            if sent_id:
                with self.deposit_lock:
                    self.last_qr_msg[tg_id] = sent_id
            else:
                self.tg.send_message(tg_id, caption, kb)
            self._start_deposit_watcher(tg_id, deposit, sent_id)
        except Exception as exc:
            msg = f"❌ <b>Lỗi tạo QR:</b> {ui.esc(str(exc)[:180])}"
            kb = ui.markup([[ui.btn("🔄 Thử lại", "wallet:deposit", style=ui.BLUE), ui.btn("🏠 Menu", "menu:home", style=ui.RED)]])
            if wait_id:
                self.tg.edit_message(tg_id, wait_id, msg, kb)
            else:
                self.tg.send_message(tg_id, msg, kb)

    @staticmethod
    def _is_deposit_success(status: str) -> bool:
        s = str(status or "").strip().lower()
        return any(k in s for k in ("thành công", "thanh cong", "success", "hoàn tất", "completed"))

    @staticmethod
    def _match_deposit_record(rec: dict[str, Any], deposit: dict[str, Any], seen_ids: set[str]) -> bool:
        if not LC79BotApp._is_deposit_success(rec.get("status", "")):
            return False
        rid = str(rec.get("id") or "")
        rec_amt = int(rec.get("amount") or 0)
        dep_amt = int(deposit.get("amount") or 0)
        rec_content = str(rec.get("content") or "").strip().upper().replace(" CK", "").strip()
        dep_content = str(deposit.get("content") or deposit.get("msg") or "").strip().upper().replace(" CK", "").strip()
        if rec_content and dep_content and (rec_content in dep_content or dep_content in rec_content):
            return True
        if rid and rid not in seen_ids and dep_amt > 0 and rec_amt == dep_amt:
            return True
        return False

    def _start_deposit_watcher(self, tg_id: int, deposit: dict[str, Any], qr_msg_id: int | None) -> None:
        with self.lock:
            gen = int(self.deposit_watch_gen.get(tg_id) or 0) + 1
            self.deposit_watch_gen[tg_id] = gen
        threading.Thread(
            target=self._watch_deposit_qr,
            args=(tg_id, dict(deposit), qr_msg_id, gen),
            daemon=True,
        ).start()

    def _watch_deposit_qr(self, tg_id: int, deposit: dict[str, Any], qr_msg_id: int | None, gen: int) -> None:
        ctx = self.users.get(tg_id)
        if not ctx:
            return
        client: LC79Client | None = ctx.get("client")
        if not client:
            return

        seen_ids: set[str] = set()
        try:
            for r in client.get_deposit_history(limit=10):
                if self._is_deposit_success(r.get("status", "")) and r.get("id"):
                    seen_ids.add(str(r["id"]))
        except Exception:
            pass

        deadline = float(deposit.get("created_at") or time.time()) + int(deposit.get("expired") or 300)
        dep_amt = int(deposit.get("amount") or 0)

        while self.running and time.time() < deadline:
            time.sleep(15)
            with self.lock:
                if self.deposit_watch_gen.get(tg_id) != gen:
                    return
                ctx = self.users.get(tg_id)
                if not ctx or ctx.get("client") is not client:
                    return
            try:
                rows = client.get_deposit_history(limit=10)
            except Exception:
                continue
            matched = next((r for r in rows if self._match_deposit_record(r, deposit, seen_ids)), None)
            if matched:
                with self.deposit_lock:
                    if qr_msg_id:
                        self.tg.delete_message(tg_id, int(qr_msg_id))
                    if self.last_qr_msg.get(tg_id) == qr_msg_id:
                        self.last_qr_msg.pop(tg_id, None)
                    self.deposit_cache.pop((tg_id, dep_amt), None)
                bal = self._sync_balance(ctx, force=True)
                bal_txt = f"{ui.fmt(int(bal))}đ" if bal is not None else f"{ui.fmt(int(ctx.get('balance') or 0))}đ"
                amt_ok = int(matched.get("amount") or dep_amt)
                content_ok = str(matched.get("content") or deposit.get("content") or "").strip()
                self.tg.send_message(
                    tg_id,
                    f"✅ <b>NẠP TIỀN THÀNH CÔNG</b>\n"
                    f"• Số tiền: <b><code>+{ui.fmt(amt_ok)}đ</code></b>\n"
                    + (f"• Nội dung: <code>{ui.esc(content_ok)}</code>\n" if content_ok else "")
                    + f"• Số dư mới: <b><code>{bal_txt}</code></b>",
                )
                return

        with self.deposit_lock:
            if self.deposit_watch_gen.get(tg_id) == gen:
                self.deposit_cache.pop((tg_id, dep_amt), None)

    @staticmethod
    def _classify_withdraw_status(status: str) -> str | None:
        s = str(status or "").strip().lower()
        if any(k in s for k in ("thành công", "thanh cong", "success", "hoàn tất", "completed")):
            return "success"
        if any(k in s for k in ("thất bại", "that bai", "từ chối", "tu choi", "hủy", "huy", "fail", "reject", "cancel")):
            return "failed"
        return None

    @staticmethod
    def _match_withdraw_record(rec: dict[str, Any], amount: int, seen_ids: set[str]) -> str | None:
        rid = str(rec.get("id") or "")
        if not rid or rid in seen_ids:
            return None
        if int(rec.get("amount") or 0) != int(amount):
            return None
        return LC79BotApp._classify_withdraw_status(rec.get("status", ""))

    def _start_withdraw_watcher(self, tg_id: int, res: dict[str, Any], pending_msg_id: int | None = None) -> None:
        with self.lock:
            gen = int(self.withdraw_watch_gen.get(tg_id) or 0) + 1
            self.withdraw_watch_gen[tg_id] = gen
        threading.Thread(
            target=self._watch_withdraw,
            args=(tg_id, dict(res), pending_msg_id, gen),
            daemon=True,
        ).start()

    def _watch_withdraw(self, tg_id: int, res: dict[str, Any], pending_msg_id: int | None, gen: int) -> None:
        ctx = self.users.get(tg_id)
        if not ctx:
            return
        client: LC79Client | None = ctx.get("client")
        if not client:
            return

        wd_amt = int(res.get("amount") or 0)
        seen_ids: set[str] = set()
        try:
            for r in client.get_withdraw_history(limit=10):
                if r.get("id") and self._classify_withdraw_status(r.get("status", "")) is not None:
                    seen_ids.add(str(r["id"]))
        except Exception:
            pass

        deadline = time.time() + 900
        while self.running and time.time() < deadline:
            time.sleep(15)
            with self.lock:
                if self.withdraw_watch_gen.get(tg_id) != gen:
                    return
                ctx = self.users.get(tg_id)
                if not ctx or ctx.get("client") is not client:
                    return
            try:
                rows = client.get_withdraw_history(limit=10)
            except Exception:
                continue
            for r in rows:
                outcome = self._match_withdraw_record(r, wd_amt, seen_ids)
                if outcome is None:
                    continue
                if pending_msg_id:
                    self.tg.delete_message(tg_id, int(pending_msg_id))
                bal = self._sync_balance(ctx, force=True)
                bal_txt = f"{ui.fmt(int(bal))}đ" if bal is not None else f"{ui.fmt(int(ctx.get('balance') or 0))}đ"
                bank_lbl = f"{ui.esc(res.get('bank') or '')} ••••{ui.esc(res.get('account_tail') or '')}"
                if outcome == "success":
                    self.tg.send_message(
                        tg_id,
                        f"✅ <b>RÚT TIỀN THÀNH CÔNG</b>\n"
                        f"• Số tiền: <b><code>{ui.fmt(wd_amt)}đ</code></b>\n"
                        f"• Ngân hàng: <b>{bank_lbl}</b>\n"
                        f"• Số dư hiện tại: <b><code>{bal_txt}</code></b>",
                    )
                else:
                    reason = str(r.get("reason") or r.get("status") or "Bị từ chối").strip()
                    self.tg.send_message(
                        tg_id,
                        f"❌ <b>RÚT TIỀN THẤT BẠI</b>\n"
                        f"• Số tiền: <b><code>{ui.fmt(wd_amt)}đ</code></b>\n"
                        f"• Lý do: <i>{ui.esc(reason[:160])}</i>\n"
                        f"• Số dư hiện tại: <b><code>{bal_txt}</code></b>",
                    )
                return

    def _show_home(self, tg_id: int, msg_id: int | None = None, *, refresh_api: bool = False) -> None:
        ctx = self._get_user(tg_id)
        ctx["is_vip"] = True
        ctx["is_admin"] = self._is_admin(tg_id)
        if not ctx.get("client"):
            tg_info = {
                "id": tg_id,
                "name": ctx.get("tg_name") or "",
                "username": ctx.get("tg_username") or "",
                "is_vip": True,
                "is_admin": ctx.get("is_admin", False),
            }
            text, kb = ui.render_welcome_logged_out(tg_info)
        else:
            if refresh_api:
                try:
                    self._sync_balance(ctx, force=True)
                except Exception:
                    pass
            text, kb = ui.render_home(ctx)
        if msg_id:
            ok = self.tg.edit_message(tg_id, msg_id, text, kb)
            if ok:
                ctx["home_msg_id"] = msg_id
                return
        sent_id = self.tg.send_message(tg_id, text, kb)
        if sent_id:
            ctx["home_msg_id"] = sent_id

    def _show_withdraw(self, tg_id: int, msg_id: int | None = None) -> None:
        ctx = self._get_user(tg_id)
        client: LC79Client | None = ctx.get("client")
        if not client:
            self._show_home(tg_id, msg_id)
            return
        try:
            self._sync_balance(ctx, force=True)
            banks = client.get_linked_banks()
            wcfg = client.get_withdraw_config()
            try:
                hist = client.get_withdraw_history(4)
            except Exception:
                hist = []
            text, kb = ui.render_withdraw_menu(ctx["balance"], banks, wcfg, hist)
        except Exception as exc:
            text = f"❌ <b>Lỗi tải rút tiền:</b> {ui.esc(str(exc)[:180])}"
            kb = ui.markup([[ui.btn("🔄 Thử lại", "wallet:withdraw", style=ui.BLUE), ui.btn("🏠 Menu", "menu:home", style=ui.RED)]])
        if msg_id:
            self.tg.edit_message(tg_id, msg_id, text, kb)
        else:
            self.tg.send_message(tg_id, text, kb)


    def _parse_manual_bet_cmd(self, raw_text: str) -> tuple[str, int, str] | None:
        m = re.match(
            r"^/?(t|tai|tài|x|xiu|xỉu|c|chan|chẵn|l|le|lẻ)\s+"
            r"([0-9][0-9.,]*\s*(?:k|m|tr|b|đ|d|vnd)?)"
            r"(?:\s+(md5|txmd5|tx|thuong|thường|xd|xocdia|xóc\s*đĩa))?$",
            str(raw_text or "").strip().lower(),
        )
        if not m:
            return None
        side_raw, amt_raw, tbl_raw = m.group(1), m.group(2), (m.group(3) or "").replace(" ", "")
        side_map = {
            "t": "TAI", "tai": "TAI", "tài": "TAI",
            "x": "XIU", "xiu": "XIU", "xỉu": "XIU",
            "c": "CHAN", "chan": "CHAN", "chẵn": "CHAN",
            "l": "LE", "le": "LE", "lẻ": "LE",
        }
        side = side_map[side_raw]
        try:
            amt = parse_amount(amt_raw)
        except Exception:
            return None
        if tbl_raw in ("md5", "txmd5"):
            tbl = "md5"
        elif tbl_raw in ("tx", "thuong", "thường"):
            tbl = "tx"
        elif tbl_raw in ("xd", "xocdia", "xócđĩa"):
            tbl = "xd"
        else:
            tbl = "xd" if side in ("CHAN", "LE") else "md5"
        if side in ("CHAN", "LE") and tbl != "xd":
            tbl = "xd"
        if side in ("TAI", "XIU") and tbl == "xd":
            return None
        return side, int(amt), tbl

    def _handle_manual_bet(self, tg_id: int, side: str, amt: int, table_key: str) -> None:
        ctx = self._get_user(tg_id)
        if not ctx.get("client"):
            self.tg.send_message(tg_id, "🔐 Bạn chưa đăng nhập LC79. Bấm /login trước nhé.")
            return
        if amt < 1000:
            self.tg.send_message(tg_id, "⚠️ Mức cược tối thiểu là <code>1.000 VNĐ</code> (ví dụ: <code>t 1k md5</code>).")
            return
        avail = int(ctx.get("balance") or 0) - int(ctx.get("reserved_bets") or 0)
        if avail > 0 and amt > avail:
            self.tg.send_message(
                tg_id,
                f"⚠️ Số dư khả dụng không đủ (còn <code>{ui.fmt(avail)} VNĐ</code>).",
            )
            return
        cfg = config.TABLES[table_key]
        st = ctx["tables"][table_key]
        prev_auto = bool(st.get("auto"))
        if not st.get("running"):
            ok_run, err_run = self._ensure_table_running(tg_id, table_key)
            if not ok_run:
                self.tg.send_message(tg_id, f"❌ Không kết nối được bàn <b>{cfg['label']}</b>: {ui.esc(err_run)}")
                return
            st["auto"] = prev_auto

        sio = None
        for _ in range(25):
            sio = self.sockets.get((tg_id, table_key))
            if sio is not None and getattr(sio, "connected", False):
                break
            time.sleep(0.1)
        if sio is None or not getattr(sio, "connected", False):
            self.tg.send_message(tg_id, f"⚠️ Bàn <b>{cfg['label']}</b> đang kết nối, thử gửi lại sau 1 giây nhé.")
            return

        side_lbl = {"TAI": "TÀI", "XIU": "XỈU", "CHAN": "CHẴN", "LE": "LẺ"}.get(side, side)
        sid = st.get("session_id") or "?"
        done_ev = threading.Event()
        result: dict[str, Any] = {"ok": True, "msg": ""}

        def _ack(*args: Any) -> None:
            data = args[0] if args else None
            if isinstance(data, dict) and (
                bool(data.get("error"))
                or data.get("success") is False
                or data.get("status") in (False, 0, "error", "fail", "failed")
            ):
                result["ok"] = False
                result["msg"] = str(data.get("message") or data.get("error") or "Server từ chối lệnh")[:80]
            done_ev.set()

        try:
            sio.emit(
                "bet",
                {"type": side, "amount": int(amt)},
                namespace=cfg["namespace"],
                callback=_ack,
            )
            done_ev.wait(timeout=3.5)
        except Exception as exc:
            self.tg.send_message(tg_id, f"❌ Lỗi đặt cược: <code>{ui.esc(str(exc)[:120])}</code>")
            return

        if result["ok"]:
            time.sleep(0.4)
            real_bal = self._sync_balance(ctx, force=True)
            bal_now = int(real_bal) if real_bal is not None else int(ctx.get("balance") or 0)
            self.tg.send_message(
                tg_id,
                f"✅ <b>ĐẶT TAY THÀNH CÔNG</b>\n"
                f"• Bàn: <b>{cfg['label']}</b> (Phiên <code>#{sid}</code>)\n"
                f"• Cửa: <b>{side_lbl}</b> · Tiền: <code>{ui.fmt(amt)} VNĐ</code>\n"
                f"• 💰 Số dư thực: <code>{ui.fmt(bal_now)} VNĐ</code>",
            )
        else:
            self.tg.send_message(
                tg_id,
                f"❌ <b>Đặt tay thất bại</b> ({cfg['label']} · {side_lbl} {ui.fmt(amt)} VNĐ): {ui.esc(result['msg'])}",
            )

    def handle_message(self, msg: dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        tg_id = int(chat.get("id") or 0)
        if not tg_id or not self._allowed(tg_id):
            return
        text = str(msg.get("text") or "").strip()
        caption = str(msg.get("caption") or "").strip()
        photos = msg.get("photo") or []
        msg_id = int(msg.get("message_id") or 0)
        ctx = self._get_user(tg_id)
        self._capture_tg_profile(ctx, msg.get("from") or chat)
        cur_state = ctx.get("input_state") or {}
        doc = msg.get("document") or None
        if doc and cur_state.get("kind") == "admin_restore" and self._is_admin(tg_id):
            ctx["input_state"] = None
            fid = str(doc.get("file_id") or "")
            fname = str(doc.get("file_name") or "backup.zip")
            self._handle_restore_upload(tg_id, fid, fname)
            return
        if photos:
            best_fid = str(photos[-1].get("file_id") or "")
            if best_fid and cur_state.get("kind") == "fb_photos":
                with self.lock:
                    cur_photos = list(cur_state.get("photos") or [])
                    cur_photos.append(best_fid)
                    cur_state["photos"] = cur_photos
                    cnt = len(cur_photos)
                    status_mid = cur_state.get("status_msg_id")
                ack_txt = (
                    f"⭐ <b>GỬI FEEDBACK — BƯỚC 1/2</b>\n\n"
                    f"✅ Đã nhận <b>{cnt} ảnh</b>!\n"
                    f"Gửi thêm ảnh nếu muốn, hoặc bấm <b>➡️ Xong bước 1</b> để nhập mô tả."
                )
                ack_kb = ui.markup([
                    [ui.btn("➡️ Xong bước 1 (Nhập mô tả)", "fb:step2", style=ui.GREEN)],
                    [ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)],
                ])
                edited = False
                if status_mid:
                    edited = self.tg.edit_message(tg_id, int(status_mid), ack_txt, ack_kb)
                if not edited:
                    new_mid = self.tg.send_message(tg_id, ack_txt, ack_kb)
                    if new_mid:
                        with self.lock:
                            cur_state["status_msg_id"] = int(new_mid)
                return
            if best_fid and cur_state.get("kind") == "admin_broadcast" and self._is_admin(tg_id):
                ctx["input_state"] = None
                self._start_broadcast(tg_id, text=caption, photo_file_id=best_fid)
                return
        if not text:
            return
        ok_spam, ban_s = self._check_spam(tg_id, f"msg:{text.split()[0].lower()[:24]}")
        if not ok_spam:
            if ban_s:
                self.tg.send_message(tg_id, f"🚫 Bạn thao tác quá nhanh, bot tạm khóa <b>{ban_s} giây</b> để tránh spam.")
            return

        if not text.startswith("/") and self.utils.has_pending_input(tg_id):
            self.utils.handle_input(
                tg_id, text,
                send_fn=self.tg.send_message,
                delete_msg_fn=self.tg.delete_message,
                msg_id=msg_id,
                prefix="ut",
            )
            return
        state = ctx.get("input_state")
        if state and not text.startswith("/"):
            self._handle_stateful_input(tg_id, msg_id, text, state)
            return

        low_txt = text.lower().strip()
        manual = self._parse_manual_bet_cmd(low_txt)
        if manual is not None:
            m_side, m_amt, m_tbl = manual
            self._handle_manual_bet(tg_id, m_side, m_amt, m_tbl)
            return
        cmd = text.split()[0].lower().split("@")[0]
        if cmd in ("/start", "/menu"):
            ctx["input_state"] = None
            if cmd == "/start":
                self.storage.touch_user(tg_id)
            if not ctx.get("client") and msg_id:
                ctx.setdefault("auth_msg_ids", []).append(msg_id)
            self._show_home(tg_id, refresh_api=bool(ctx.get("client")))
        elif cmd in ("/stats", "/thongke"):
            stats = self.storage.get_bet_stats(tg_id, None)
            recent = self.storage.get_recent_bets(tg_id, None, limit=30)
            t, kb = ui.render_stats(stats, recent, scope="all")
            self.tg.send_message(tg_id, t, kb)
        elif cmd in ("/help", "/hdsd"):
            t, kb = ui.render_help()
            self.tg.send_message(tg_id, t, kb)
        elif cmd == "/login":
            ctx["input_state"] = {"kind": "login_user"}
            m_list = ctx.setdefault("auth_msg_ids", [])
            if msg_id:
                m_list.append(msg_id)
            if ctx.get("home_msg_id"):
                m_list.append(int(ctx["home_msg_id"]))
            pid = self.tg.send_message(
                tg_id,
                "🔐 <b>ĐĂNG NHẬP LC79</b>\n\nNhập <b>tên tài khoản</b>:",
                ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
            )
            if pid:
                m_list.append(pid)
        elif cmd == "/nap":
            if not ctx.get("client"):
                self._show_home(tg_id)
                return
            parts = text.split()
            if len(parts) >= 2:
                try:
                    amt = parse_amount(parts[1])
                    if amt >= config.MIN_DEPOSIT_BANK:
                        self._send_deposit_qr(tg_id, amt)
                        return
                except ValueError:
                    pass
            self._sync_balance(ctx)
            t, kb = ui.render_deposit_menu(ctx["balance"])
            self.tg.send_message(tg_id, t, kb)
        elif cmd == "/rut":
            self._show_withdraw(tg_id)
        elif low_txt in ("tx on", "/tx on", "md5 on", "/md5 on", "xd on", "/xd on"):
            if not ctx.get("client"):
                self._show_home(tg_id)
                return
            tbl = "tx" if "tx" in low_txt else ("md5" if "md5" in low_txt else "xd")
            self._ensure_table_running(tg_id, tbl)
            self._push_live_card(tg_id, tbl, force_new=True)
            return
        elif low_txt in ("tx off", "/tx off", "md5 off", "/md5 off", "xd off", "/xd off"):
            tbl = "tx" if "tx" in low_txt else ("md5" if "md5" in low_txt else "xd")
            ctx["tables"][tbl]["auto"] = False
            self.tg.send_message(tg_id, f"🛑 Đã tắt Auto bàn <b>{config.TABLES[tbl]['label']}</b>.")
            self._show_home(tg_id, refresh_api=True)
            return
        elif cmd in ("/md5", "/tx", "/xd"):
            if not ctx.get("client"):
                self._show_home(tg_id)
                return
            tbl = cmd.lstrip("/")
            self._ensure_table_running(tg_id, tbl)
            self._push_live_card(tg_id, tbl, force_new=True)
        elif cmd == "/tienich":
            if self.utils.has_access(tg_id):
                t, kb = self.utils.render_utils_hub(prefix="ut")
            else:
                t, kb = self.utils.render_paywall_prompt(prefix="ut")
            self.tg.send_message(tg_id, t, kb)
            return
        elif cmd == "/logtele":
            if not self._is_admin(tg_id):
                return
            t, kb = self.utils.render_tg_accounts(prefix="ut")
            self.tg.send_message(tg_id, t, kb)
            return
        elif cmd == "/checkin":
            if not self._is_admin(tg_id):
                return
            self.tg.send_message(tg_id, "⏳ Đang chạy check-in tất cả TK Tele...")
            threading.Thread(target=self.utils.run_checkin_all, kwargs={"notify_chat": tg_id}, daemon=True).start()
            return
        elif cmd in ("/xs", "/xsmb", "/xsmt", "/xsmn"):
            rk = "mb" if cmd in ("/xs", "/xsmb") else ("mt" if cmd == "/xsmt" else "mn")
            try:
                t, kb = render_lottery_card(rk, force=False)
                self.tg.send_message(tg_id, t, kb)
            except Exception as exc:
                self.tg.send_message(tg_id, f"⚠️ Không tải được dữ liệu xổ số: {ui.esc(str(exc)[:140])}")
            return
        elif cmd in ("/feedback", "/fb"):
            self._start_feedback(tg_id)
            return
        elif cmd == "/backup":
            if not self._is_admin(tg_id):
                return
            self._send_db_backup(tg_id)
            return
        elif cmd == "/webclone":
            if not self._is_admin(tg_id):
                return
            self._prompt_webclone(tg_id)
            return
        elif cmd == "/restore":
            if not self._is_admin(tg_id):
                return
            self._prompt_restore(tg_id)
            return
        elif cmd == "/broadcast":
            if not self._is_admin(tg_id):
                return
            self._prompt_broadcast(tg_id)
            return
        elif cmd == "/admin":
            if not self._is_admin(tg_id):
                return
            t, kb = ui.render_admin_panel(self.collect_admin_stats(), is_sunwin=False)
            self.tg.send_message(tg_id, t, kb)
            return
        elif cmd == "/stop":
            parts = text.split()
            target = normalize_table(parts[1]) if len(parts) >= 2 else None
            if target:
                ctx["tables"][target]["auto"] = False
                self.tg.send_message(tg_id, f"🛑 Đã dừng Auto bàn <b>{config.TABLES[target]['label']}</b>.")
            else:
                for tk in ("md5", "tx", "xd"):
                    ctx["tables"][tk]["auto"] = False
                self.tg.send_message(tg_id, "🛑 Đã dừng Auto cả 3 bàn (TX, MD5 & Xóc Đĩa).")
            self._show_home(tg_id, refresh_api=True)

    def _handle_stateful_input(self, tg_id: int, msg_id: int, text: str, state: dict[str, Any]) -> None:
        ctx = self._get_user(tg_id)
        kind = state.get("kind")

        if kind == "login_user":
            m_list = ctx.setdefault("auth_msg_ids", [])
            if msg_id:
                m_list.append(msg_id)
            ctx["input_state"] = {"kind": "login_pass", "username": text.strip()}
            pid = self.tg.send_message(
                tg_id,
                f"👤 <code>{ui.esc(text.strip())}</code>\n🔑 Nhập <b>mật khẩu</b> (sẽ tự xóa):",
                ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
            )
            if pid:
                m_list.append(pid)
            return

        if kind == "login_pass":
            username = state.get("username", "")
            ctx["input_state"] = None
            if msg_id:
                self.tg.delete_message(tg_id, msg_id)
            wait_id = self.tg.send_message(tg_id, "⏳ Đang đăng nhập LC79...")
            client, bal, err = LC79Client.login(username, text)
            if not client:
                kb = ui.markup([[ui.btn("🔄 Thử lại", "auth:login", style=ui.BLUE), ui.btn("🏠 Menu", "menu:home", style=ui.RED)]])
                if wait_id:
                    self.tg.edit_message(tg_id, wait_id, f"❌ {ui.esc(err)}", kb)
                return
            client.on_auth_rotated = lambda u, n, a, j, tid=tg_id: self._on_auth_rotated(tid, u, n, a, j)
            self.storage.save_user_auth(
                tg_id,
                username=client.username,
                nickname=client.nickname,
                access_token=client.access_token,
                jwt=client.jwt,
                balance=bal,
                password_md5=client.password_md5,
                reset_baseline=True,
            )
            with self.lock:
                ctx["client"] = client
                ctx["username"] = client.username
                ctx["nickname"] = client.nickname
                ctx["balance"] = bal
                ctx["initial_balance"] = bal
                for st in ctx["tables"].values():
                    st["balance"] = bal
                    st["initial_balance"] = bal
            to_del = list(dict.fromkeys([*(ctx.pop("auth_msg_ids", []) or []), *([wait_id] if wait_id else []), *([msg_id] if msg_id else [])]))
            if ctx.get("home_msg_id"):
                to_del.append(int(ctx["home_msg_id"]))
            for mid in dict.fromkeys(to_del):
                try:
                    self.tg.delete_message(tg_id, int(mid))
                except Exception:
                    pass
            ctx["home_msg_id"] = None
            self._show_home(tg_id, refresh_api=False)
            return

        if kind == "admin_webclone":
            if not self._is_admin(tg_id):
                ctx["input_state"] = None
                return
            ctx["input_state"] = None
            self._run_webclone(tg_id, text)
            return

        if kind == "admin_broadcast":
            if not self._is_admin(tg_id):
                ctx["input_state"] = None
                return
            ctx["input_state"] = None
            self._start_broadcast(tg_id, text=text)
            return

        if kind == "fb_photos":
            self.tg.send_message(
                tg_id,
                "📸 Bạn đang ở <b>Bước 1/2</b> — vui lòng gửi <b>ảnh</b> trước, rồi bấm <b>➡️ Xong bước 1</b> để nhập mô tả.",
                ui.markup([
                    [ui.btn("➡️ Xong bước 1 (Nhập mô tả)", "fb:step2", style=ui.GREEN)],
                    [ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)],
                ]),
            )
            return

        if kind == "fb_desc":
            photos = list(state.get("photos") or [])
            ctx["input_state"] = None
            tg_uname = str(ctx.get("tg_username") or "")
            tg_name = str(ctx.get("tg_name") or "")
            fb_id = self.storage.add_feedback(tg_id, tg_uname, tg_name, photos, text)
            self.tg.send_message(
                tg_id,
                f"✅ <b>Cảm ơn bạn đã gửi Feedback!</b>\n"
                f"Đã gửi <b>{len(photos)} ảnh</b> kèm mô tả tới Admin.",
                ui.markup([[ui.btn("🏠 Menu", "menu:home", style=ui.GREEN)]]),
            )
            threading.Thread(
                target=self._deliver_feedback_to_admins,
                args=(fb_id, tg_id, tg_uname, tg_name, photos, text),
                daemon=True,
            ).start()
            return

        if kind == "chpass_old":
            if msg_id:
                self.tg.delete_message(tg_id, msg_id)
            ctx["input_state"] = {"kind": "chpass_new", "old_pass": text}
            self.tg.send_message(
                tg_id,
                "🔑 Nhập <b>mật khẩu mới</b> (sẽ tự xóa):",
                ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
            )
            return

        if kind == "chpass_new":
            old_pass = state.get("old_pass", "")
            ctx["input_state"] = None
            if msg_id:
                self.tg.delete_message(tg_id, msg_id)
            client: LC79Client | None = ctx.get("client")
            if not client:
                self._show_home(tg_id)
                return
            try:
                new_md5 = client.change_password(old_pass, text)
                self.storage.update_user_password(tg_id, new_md5)
                self.tg.send_message(tg_id, "✅ <b>Đổi mật khẩu thành công!</b>", ui.markup([[ui.btn("🏠 Menu", "menu:home", style=ui.GREEN)]]))
            except Exception as exc:
                self.tg.send_message(
                    tg_id,
                    f"❌ <b>Đổi MK thất bại:</b> {ui.esc(str(exc)[:180])}",
                    ui.markup([[ui.btn("🏠 Menu", "menu:home", style=ui.RED)]]),
                )
            return

        if kind == "dep_custom":
            ctx["input_state"] = None
            try:
                amt = parse_amount(text)
                if amt < config.MIN_DEPOSIT_BANK:
                    raise ValueError("Nạp tối thiểu 10.000đ")
            except ValueError as exc:
                self.tg.send_message(tg_id, f"⚠️ {ui.esc(str(exc))}")
                return
            self._send_deposit_qr(tg_id, amt)
            return

        if kind == "wd_custom":
            ctx["input_state"] = None
            try:
                amt = parse_amount(text)
                if amt <= 0:
                    raise ValueError("Số tiền phải > 0")
            except ValueError as exc:
                self.tg.send_message(tg_id, f"⚠️ {ui.esc(str(exc))}")
                return
            self._ask_withdraw_confirm(tg_id, amt)
            return

        if kind == "set_bet":
            tbl = state["table"]
            ctx["input_state"] = None
            try:
                amt = parse_amount(text)
                if amt < 1000:
                    raise ValueError("Cược tối thiểu 1.000đ")
            except ValueError as exc:
                self.tg.send_message(tg_id, f"⚠️ {ui.esc(str(exc))}")
                return
            st = ctx["tables"][tbl]
            st["base_bet"] = amt
            self.storage.save_table_settings(tg_id, tbl, st)
            t, kb = ui.render_settings(tbl, st)
            self.tg.send_message(tg_id, t, kb)
            return

        if kind == "set_airange":
            tbl = state["table"]
            ctx["input_state"] = None
            parts = text.split()
            st = ctx["tables"][tbl]
            try:
                mn = parse_amount(parts[0]) if len(parts) >= 1 else 0
                mx = parse_amount(parts[1]) if len(parts) >= 2 else 0
                if mn > 0 and mx > 0 and mx < mn:
                    mn, mx = mx, mn
                st["ai_min_bet"] = mn
                st["ai_max_bet"] = mx
            except ValueError:
                self.tg.send_message(tg_id, "⚠️ Nhập dạng: <code>2k 20k</code> (hoặc <code>0 0</code> để AI tự tính).")
                return
            self.storage.save_table_settings(tg_id, tbl, st)
            t, kb = ui.render_settings(tbl, st)
            self.tg.send_message(tg_id, t, kb)
            return

        if kind == "set_risk":
            tbl = state["table"]
            ctx["input_state"] = None
            parts = text.split()
            st = ctx["tables"][tbl]
            try:
                st["stop_loss"] = parse_amount(parts[0]) if len(parts) >= 1 else 0
                st["stop_win"] = parse_amount(parts[1]) if len(parts) >= 2 else 0
                st["daily_limit"] = 0
            except ValueError:
                self.tg.send_message(tg_id, "⚠️ Nhập dạng: <code>200k 500k</code> (Dừng lỗ và Chốt lãi, 0 để tắt).")
                return
            disabled_aw = False
            if int(st.get("stop_win") or 0) < 200_000 and st.get("auto_withdraw"):
                st["auto_withdraw"] = False
                disabled_aw = True
            self.storage.save_table_settings(tg_id, tbl, st)
            if disabled_aw:
                self.tg.send_message(tg_id, "ℹ️ Đã tự tắt <b>Auto Rút TP</b> vì mức chốt lãi dưới 200.000đ.")
            t, kb = ui.render_settings(tbl, st)
            self.tg.send_message(tg_id, t, kb)
            return

    def _ask_withdraw_confirm(self, tg_id: int, amount: int, msg_id: int | None = None) -> None:
        text = (
            "<b>⚠️ XÁC NHẬN RÚT TIỀN</b>\n\n"
            f"Rút <b><code>{ui.fmt(amount)}đ</code></b> về ngân hàng đã liên kết?"
        )
        kb = ui.markup([
            [
                ui.btn("✅ RÚT NGAY", f"wd:confirm:{amount}", style=ui.GREEN),
                ui.btn("✖ HỦY", "wallet:withdraw", style=ui.RED),
            ]
        ])
        if msg_id:
            self.tg.edit_message(tg_id, msg_id, text, kb)
        else:
            self.tg.send_message(tg_id, text, kb)



    def _send_db_backup(self, admin_id: int) -> None:
        import csv, io, sqlite3, tempfile, zipfile

        self.tg.send_message(admin_id, "⏳ Đang tạo bản sao lưu...")
        db_path = self.storage.db_path
        key_path = db_path + ".key"
        ts = datetime.now(config.VN_TZ).strftime("%Y%m%d_%H%M")
        counts: dict[str, int] = {}

        try:
            with tempfile.TemporaryDirectory() as td:
                snap_db = os.path.join(td, "lc79_bot.sqlite3")
                with self.storage._lock:
                    src = sqlite3.connect(db_path, timeout=15)
                    dst = sqlite3.connect(snap_db)
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                        src.close()

                conn = sqlite3.connect(snap_db)
                conn.row_factory = sqlite3.Row
                try:
                    tables = [
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                    ]
                    for tname in tables:
                        try:
                            counts[tname] = int(conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0])
                        except Exception:
                            pass

                    txt_users: list[dict] = []
                    csv_buf = io.StringIO()
                    w = csv.writer(csv_buf)
                    w.writerow([
                        "Loai", "TG_ID", "Username", "Nickname",
                        "So_Du_VND", "Password_Enc", "Password_MD5", "Access_Token",
                    ])
                    if "users" in tables:
                        for r in conn.execute("SELECT * FROM users").fetchall():
                            d = dict(r)
                            enc = str(d.get("password_enc") or "")
                            dec_md5 = self.storage.decrypt_secret(enc) if enc else ""
                            w.writerow([
                                "LC79_USER", d.get("tg_id", ""), d.get("username", ""),
                                d.get("nickname", ""), d.get("last_balance", 0),
                                enc, dec_md5, d.get("access_token", ""),
                            ])
                            txt_users.append({
                                "loai": "LC79",
                                "tg_id": d.get("tg_id", ""),
                                "username": d.get("username", ""),
                                "nickname": d.get("nickname", ""),
                                "balance": int(d.get("last_balance") or 0),
                                "enc": enc,
                                "md5": dec_md5,
                            })
                    if "redeem_accounts" in tables:
                        for r in conn.execute("SELECT * FROM redeem_accounts").fetchall():
                            d = dict(r)
                            w.writerow([
                                "REDEEM_ACC", d.get("owner_id", ""), d.get("username", ""),
                                d.get("nickname", ""), d.get("balance", 0),
                                "", d.get("password_md5", ""), d.get("access_token", ""),
                            ])
                            txt_users.append({
                                "loai": "REDEEM",
                                "tg_id": d.get("owner_id", ""),
                                "username": d.get("username", ""),
                                "nickname": d.get("nickname", ""),
                                "balance": int(d.get("balance") or 0),
                                "enc": "",
                                "md5": str(d.get("password_md5") or ""),
                            })
                finally:
                    conn.close()

                zip_buf = io.BytesIO()
                with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.write(snap_db, arcname="lc79_bot.sqlite3")
                    if os.path.exists(key_path):
                        zf.write(key_path, arcname="lc79_bot.sqlite3.key")
                    zf.writestr("accounts_export.csv", csv_buf.getvalue().encode("utf-8-sig"))
                    meta = {
                        "created_at_vn": ts,
                        "tables": counts,
                        "note": "Gui lai file .zip nay vao muc /admin -> Khoi phuc DB sau khi deploy moi.",
                    }
                    zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))

                summary = "\n".join(f"• <code>{k}</code>: <b>{v}</b>" for k, v in sorted(counts.items()))
                txt_lines = [
                    f"BAN SAO LUU HE THONG ({ts} VN)",
                    "=" * 42,
                    "",
                ]
                for idx, row in enumerate(txt_users, 1):
                    txt_lines.append(
                        f"{idx}. [{row['loai']}] ID: {row['tg_id']} | TK: {row['username']} | "
                        f"Ten: {row['nickname']} | So du: {row['balance']:,} VND | "
                        f"MK ma hoa: {row['enc'] or '-'} | MK MD5: {row['md5'] or '-'}"
                    )
                if not txt_users:
                    txt_lines.append("(Chua co tai khoan nao)")
                txt_lines += ["", "Tong hop so luong:"]
                for k, v in sorted(counts.items()):
                    txt_lines.append(f"- {k}: {v}")
                txt_bytes = "\n".join(txt_lines).encode("utf-8")

                cap = (
                    f"📤 <b>BẢN SAO LƯU</b> ({ts} VN)\n"
                    f"<i>Giữ riêng tư. Khi cần nạp lại, bấm <b>📥 Khôi phục</b> rồi gửi lại file .zip này.</i>"
                )
                ok1 = self.tg.send_document(admin_id, zip_buf.getvalue(), f"lc79_backup_{ts}.zip", cap)
                ok2 = self.tg.send_document(
                    admin_id,
                    txt_bytes,
                    f"lc79_ban_tho_{ts}.txt",
                    f"📄 <b>Bản thô .txt</b> ({len(txt_users)} tài khoản · {ts} VN)",
                )
                if not ok1 and not ok2:
                    self.tg.send_message(admin_id, "❌ Không gửi được file sao lưu lên Telegram. Vui lòng thử lại.")
        except Exception as exc:
            log.exception("Backup DB err: %s", exc)
            self.tg.send_message(admin_id, f"❌ Lỗi sao lưu: <code>{ui.esc(str(exc)[:180])}</code>")

    def _prompt_restore(self, tg_id: int) -> None:
        ctx = self._get_user(tg_id)
        ctx["input_state"] = {"kind": "admin_restore"}
        self.tg.send_message(
            tg_id,
            "📥 <b>KHÔI PHỤC</b>\n\n"
            "Hãy gửi <b>file <code>.zip</code></b> đã xuất từ nút <b>📤 Sao lưu</b>.\n"
            "<i>Bot sẽ tự nạp lại toàn bộ tài khoản, cấu hình, hạn dùng và danh sách người dùng.</i>",
            ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
        )

    def _handle_restore_upload(self, admin_id: int, file_id: str, filename: str) -> None:
        import io, shutil, sqlite3, tempfile, zipfile

        if not file_id:
            self.tg.send_message(admin_id, "❌ Không đọc được file đính kèm.")
            return
        self.tg.send_message(admin_id, f"⏳ Đang tải và kiểm tra <code>{ui.esc(filename)}</code>...")
        raw = self.tg.download_file(file_id)
        if not raw:
            self.tg.send_message(admin_id, "❌ Không tải được file từ Telegram (hoặc vượt quá 20MB).")
            return

        db_path = self.storage.db_path
        key_path = db_path + ".key"
        counts: dict[str, int] = {}
        try:
            with tempfile.TemporaryDirectory() as td:
                in_db = os.path.join(td, "restore.sqlite3")
                in_key = os.path.join(td, "restore.key")
                has_key = False

                if filename.lower().endswith(".zip") or raw[:2] == b"PK":
                    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                        names = zf.namelist()
                        db_member = next((n for n in names if n.endswith("lc79_bot.sqlite3") or n.endswith(".sqlite3") or n.endswith(".db")), None)
                        if not db_member:
                            self.tg.send_message(admin_id, "❌ File zip không hợp lệ.")
                            return
                        with open(in_db, "wb") as fh:
                            fh.write(zf.read(db_member))
                        key_member = next((n for n in names if n.endswith(".key")), None)
                        if key_member:
                            with open(in_key, "wb") as fh:
                                fh.write(zf.read(key_member))
                            has_key = True
                else:
                    with open(in_db, "wb") as fh:
                        fh.write(raw)

                # Integrity check before overwriting live DB
                chk = sqlite3.connect(in_db)
                try:
                    res = chk.execute("PRAGMA integrity_check").fetchone()
                    if not res or str(res[0]).lower() != "ok":
                        self.tg.send_message(admin_id, "❌ File sao lưu bị lỗi hoặc hỏng.")
                        return
                    tables = [
                        r[0]
                        for r in chk.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                    ]
                    if not tables:
                        self.tg.send_message(admin_id, "❌ File sao lưu trống.")
                        return
                    for tname in tables:
                        try:
                            counts[tname] = int(chk.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0])
                        except Exception:
                            pass
                finally:
                    chk.close()

                # Restore atomically via SQLite backup API
                with self.storage._lock:
                    if has_key:
                        shutil.copy2(in_key, key_path)
                        self.storage._cipher = None
                    src = sqlite3.connect(in_db)
                    dst = sqlite3.connect(db_path, timeout=15)
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                        src.close()

                # Re-run schema init safely so any newer tables/columns exist
                self.storage._init_db()
                try:
                    self.utils.store._init()
                except Exception:
                    pass
                # Clear cached RAM user contexts so restored accounts load fresh on next interaction
                with self.lock:
                    for key in list(self.sockets.keys()):
                        try:
                            self._stop_table_socket(*key)
                        except Exception:
                            pass
                    self.users.clear()
                try:
                    self.utils._watcher_reload.set()
                except Exception:
                    pass

            summary = "\n".join(f"• <code>{k}</code>: <b>{v}</b>" for k, v in sorted(counts.items()))
            self.tg.send_message(
                admin_id,
                f"✅ <b>KHÔI PHỤC THÀNH CÔNG!</b>\n\n"
                f"{summary}",
                ui.markup([[ui.btn("👑 Bảng Admin", "admin:panel", style=ui.BLUE)]]),
            )
        except Exception as exc:
            log.exception("Restore DB err: %s", exc)
            self.tg.send_message(admin_id, f"❌ Lỗi khôi phục: <code>{ui.esc(str(exc)[:180])}</code>")


    def _prompt_webclone(self, tg_id: int) -> None:
        ctx = self._get_user(tg_id)
        ctx["input_state"] = {"kind": "admin_webclone"}
        self.tg.send_message(
            tg_id,
            "🌐 <b>SAO CHÉP GIAO DIỆN WEB</b>\n\n"
            "Gửi <b>link web</b> (ví dụ: <code>https://example.com</code>).\n"
            "Bot sẽ tải toàn bộ <b>HTML, CSS, ảnh, JS</b>, gọi <b>AI phân tích giao diện</b> rồi nén <code>.zip</code> gửi lại cho bạn.",
            ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
        )

    def _run_webclone(self, admin_id: int, url: str) -> None:
        import re
        from urllib.parse import urlparse
        from engine import clone_website_to_zip

        self.tg.send_message(admin_id, f"⏳ Đang tải HTML, CSS, ảnh &amp; gọi AI phân tích...\n<code>{ui.esc(url)}</code>")

        def _worker() -> None:
            try:
                zip_bytes, meta = clone_website_to_zip(url)
                host = urlparse(meta["url"]).netloc.replace("www.", "")
                safe_host = re.sub(r"[^a-zA-Z0-9_-]", "_", host)[:30] or "site"
                c = meta["counts"]
                sz_kb = meta["size_bytes"] / 1024
                ai_tag = "🟢 Đã phân tích AI" if meta["ai_used"] else "🟡 Tóm tắt tự động"
                colors_txt = " ".join(f"<code>{hx}</code>" for hx in meta["colors"]) if meta["colors"] else "—"
                cap = (
                    f"🌐 <b>{ui.esc(meta['title'])}</b>\n"
                    f"• CSS: <b>{c['css']}</b> · Ảnh: <b>{c['img']}</b> · JS: <b>{c['js']}</b> · Font: <b>{c['font']}</b>\n"
                    f"• AI: {ai_tag} · Dung lượng: <b>{sz_kb:.0f} KB</b>\n"
                    f"• Màu chính: {colors_txt}\n"
                    f"<i>Mở <code>index.html</code> bên trong để xem offline, kèm <code>ai_design_report.md</code>.</i>"
                )
                ok = self.tg.send_document(admin_id, zip_bytes, f"web_{safe_host}.zip", cap)
                if not ok:
                    self.tg.send_message(admin_id, "❌ Không gửi được file .zip lên Telegram (có thể quá dung lượng).")
            except Exception as exc:
                self.tg.send_message(admin_id, f"❌ Lỗi sao chép web: <code>{ui.esc(str(exc)[:180])}</code>")

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_broadcast(self, tg_id: int) -> None:
        ctx = self._get_user(tg_id)
        ctx["input_state"] = {"kind": "admin_broadcast"}
        self.tg.send_message(
            tg_id,
            "📢 <b>GỬI THÔNG BÁO TỚI TẤT CẢ USER</b>\n\n"
            "Hãy nhập <b>nội dung thông báo</b> (hoặc gửi <b>1 ảnh kèm chú thích</b>).\n"
            "Bot sẽ tự gửi tới toàn bộ user đã từng dùng bot.",
            ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
        )

    def _start_broadcast(self, admin_id: int, text: str = "", photo_file_id: str = "") -> None:
        uids = set(self.storage.list_all_user_ids())
        with self.lock:
            uids.update(self.users.keys())
        if self.peer_bot:
            with self.peer_bot.lock:
                uids.update(self.peer_bot.users.keys())
        target_list = sorted(int(u) for u in uids if int(u) > 0)
        self.tg.send_message(
            admin_id,
            f"⏳ Đang gửi thông báo tới <b>{len(target_list)} user</b>...",
        )
        body = f"📢 <b>THÔNG BÁO TỪ ADMIN</b>\n\n{ui.esc(text)}" if text else "📢 <b>THÔNG BÁO TỪ ADMIN</b>"

        def _worker() -> None:
            sent = 0
            failed = 0
            for uid in target_list:
                try:
                    if photo_file_id:
                        ok = self.tg.send_photo_id(uid, photo_file_id, caption=body[:1020])
                    else:
                        ok = self.tg.send_message(uid, body)
                    if ok:
                        sent += 1
                    else:
                        failed += 1
                except Exception:
                    failed += 1
                time.sleep(0.05)
            self.tg.send_message(
                admin_id,
                f"✅ <b>Hoàn tất gửi thông báo!</b>\n"
                f"• Thành công: <b>{sent}</b>\n"
                f"• Thất bại / chặn bot: <b>{failed}</b>\n"
                f"• Tổng: <b>{len(target_list)}</b>",
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _start_feedback(self, tg_id: int) -> None:
        ctx = self._get_user(tg_id)
        ctx["input_state"] = {"kind": "fb_photos", "photos": [], "status_msg_id": None}
        mid = self.tg.send_message(
            tg_id,
            "⭐ <b>GỬI FEEDBACK — BƯỚC 1/2</b>\n\n"
            "Hãy gửi <b>ảnh</b> của bạn (số lượng bao nhiêu cũng được — 1 ảnh, nhiều ảnh lẻ hoặc album đều ok).\n"
            "Gửi xong bấm <b>➡️ Xong bước 1</b> để nhập mô tả.",
            ui.markup([
                [ui.btn("➡️ Xong bước 1 (Nhập mô tả)", "fb:step2", style=ui.GREEN)],
                [ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)],
            ]),
        )
        if mid:
            with self.lock:
                st = ctx.get("input_state")
                if isinstance(st, dict) and st.get("kind") == "fb_photos":
                    st["status_msg_id"] = int(mid)

    def _deliver_feedback_to_admins(
        self,
        fb_id: int,
        tg_id: int,
        tg_username: str,
        tg_name: str,
        photo_ids: list[str],
        desc: str,
    ) -> None:
        ts_vn = datetime.now(config.VN_TZ).strftime("%H:%M %d/%m/%Y")
        uname_str = f"@{ui.esc(tg_username)}" if tg_username else "<i>chưa có</i>"
        header = (
            f"⭐ <b>FEEDBACK MỚI #{fb_id}</b>\n"
            f"👤 <b>{ui.esc(tg_name or 'User')}</b> ({uname_str}) · ID: <code>{tg_id}</code>\n"
            f"🖼 Số ảnh: <b>{len(photo_ids)}</b> · 🕒 {ts_vn} VN\n\n"
            f"💬 <b>Mô tả:</b>\n<blockquote>{ui.esc(desc)}</blockquote>"
        )
        for aid in sorted(config.ADMIN_TELEGRAM_IDS):
            try:
                if not photo_ids:
                    self.tg.send_message(aid, header)
                    continue
                first_chunk = True
                for i in range(0, len(photo_ids), 10):
                    chunk = photo_ids[i : i + 10]
                    if len(chunk) == 1:
                        cap = header if (first_chunk and len(header) <= 1020) else ""
                        if first_chunk and not cap:
                            self.tg.send_message(aid, header)
                        self.tg.send_photo_id(aid, chunk[0], caption=cap)
                    else:
                        media = []
                        for idx, fid in enumerate(chunk):
                            item: dict[str, Any] = {"type": "photo", "media": fid}
                            if first_chunk and idx == 0 and len(header) <= 1020:
                                item["caption"] = header
                                item["parse_mode"] = "HTML"
                            media.append(item)
                        if first_chunk and len(header) > 1020:
                            self.tg.send_message(aid, header)
                        self.tg.send_media_group(aid, media)
                    first_chunk = False
                    time.sleep(0.15)
            except Exception as exc:
                log.warning("Send feedback #%s to admin %s err: %s", fb_id, aid, exc)

    def handle_callback(self, cb: dict[str, Any]) -> None:
        cb_id = str(cb.get("id") or "")
        from_user = cb.get("from") or {}
        tg_id = int(from_user.get("id") or 0)
        msg = cb.get("message") or {}
        chat_id = int((msg.get("chat") or {}).get("id") or tg_id)
        msg_id = int(msg.get("message_id") or 0)
        is_photo_msg = bool(msg.get("photo"))
        data = str(cb.get("data") or "")

        if not self._allowed(tg_id):
            self.tg.answer_callback(cb_id, "Không có quyền truy cập.", show_alert=True)
            return
        ok_spam, ban_s = self._check_spam(tg_id, f"cb:{data[:32]}")
        if not ok_spam:
            if ban_s:
                self.tg.answer_callback(cb_id, f"Thao tác quá nhanh! Tạm khóa {ban_s}s.", show_alert=True)
                self.tg.send_message(chat_id, f"🚫 Bạn bấm quá nhanh, bot tạm khóa <b>{ban_s} giây</b> để tránh spam.")
            else:
                self.tg.answer_callback(cb_id)
            return

        edit_id = None if is_photo_msg else msg_id
        ctx = self._get_user(tg_id)
        self._capture_tg_profile(ctx, from_user)

        if data == "menu:cancel_input":
            ctx["input_state"] = None
            self.tg.answer_callback(cb_id, "Đã hủy")
            self._show_home(chat_id, edit_id)
            return

        if data.startswith("ut:"):
            self.utils.handle_callback(data.split(":", 1)[1], tg_id, chat_id, edit_id, cb_id, self.tg, prefix="ut")
            return

        if data.startswith("xs:"):
            parts = data.split(":")
            force = len(parts) >= 3 and parts[1] == "refresh"
            rk = parts[2] if force else parts[1]
            self.tg.answer_callback(cb_id, "Đang cập nhật dữ liệu mới..." if force else f"Xổ số {rk.upper()}")
            try:
                t, kb = render_lottery_card(rk, force=force)
                if edit_id:
                    self.tg.edit_message(chat_id, edit_id, t, kb)
                else:
                    self.tg.send_message(chat_id, t, kb)
            except Exception as exc:
                self.tg.send_message(chat_id, f"⚠️ Lỗi tải xổ số: {ui.esc(str(exc)[:140])}")
            return

        if data == "fb:start":
            self.tg.answer_callback(cb_id)
            self._start_feedback(chat_id)
            return

        if data == "fb:step2":
            st = ctx.get("input_state") or {}
            if st.get("kind") != "fb_photos":
                self.tg.answer_callback(cb_id, "Phiên feedback đã hết hạn, bấm ⭐ Feedback để bắt đầu lại.", show_alert=True)
                return
            photos = list(st.get("photos") or [])
            if not photos:
                self.tg.answer_callback(cb_id, "Hãy gửi ít nhất 1 ảnh ở Bước 1 trước nhé!", show_alert=True)
                return
            with self.lock:
                st["kind"] = "fb_desc"
            self.tg.answer_callback(cb_id, f"Đã nhận {len(photos)} ảnh!")
            self.tg.send_message(
                chat_id,
                f"✍️ <b>GỬI FEEDBACK — BƯỚC 2/2</b>\n\n"
                f"Đã nhận <b>{len(photos)} ảnh</b> ✅\n"
                f"Bây giờ hãy nhập <b>mô tả / cảm nhận</b> của bạn.\n"
                f"<i>Ví dụ: tool ngon vl, thông căng đét, bú đậm, chạy mượt...</i>",
                ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
            )
            return

        if data == "admin:webclone":
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ Admin!", show_alert=True)
                return
            self.tg.answer_callback(cb_id)
            self._prompt_webclone(chat_id)
            return

        if data == "admin:backup":
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ Admin!", show_alert=True)
                return
            self.tg.answer_callback(cb_id, "Đang tạo bản sao lưu...")
            threading.Thread(target=self._send_db_backup, args=(chat_id,), daemon=True).start()
            return

        if data == "admin:restore":
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ Admin!", show_alert=True)
                return
            self.tg.answer_callback(cb_id)
            self._prompt_restore(chat_id)
            return

        if data == "admin:broadcast":
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ Admin!", show_alert=True)
                return
            self.tg.answer_callback(cb_id)
            self._prompt_broadcast(chat_id)
            return

        if data == "admin:export":
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ Admin!", show_alert=True)
                return
            import csv, io
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["TG_ID", "Username", "Game_Nick", "So_Du_VND", "Auto_Active", "W", "L", "PnL_VND", "Han_Tien_Ich"])
            with self._lock:
                items = list(self.users.items())
            for uid, uctx in items:
                active = ",".join(tk.upper() for tk in ("tx", "md5", "xd") if uctx["tables"][tk].get("auto"))
                tw = sum(int(uctx["tables"][tk].get("total_win") or 0) for tk in ("tx", "md5", "xd"))
                tl = sum(int(uctx["tables"][tk].get("total_lose") or 0) for tk in ("tx", "md5", "xd"))
                w.writerow([
                    uid,
                    uctx.get("tg_username") or "",
                    uctx.get("nickname") or uctx.get("username") or "",
                    int(uctx.get("balance") or 0),
                    active or "TAT",
                    tw,
                    tl,
                    int(uctx.get("session_profit") or 0),
                    self.utils.expiry_label_vn(uid),
                ])
            csv_bytes = buf.getvalue().encode("utf-8-sig")
            ts = datetime.now(config.VN_TZ).strftime("%Y%m%d_%H%M")
            self.tg.answer_callback(cb_id, "Đang xuất file CSV...")
            self.tg.send_document(chat_id, csv_bytes, f"ds_user_{ts}.csv", f"📥 <b>Danh sách User</b> ({len(items)} tài khoản · {ts} VN)")
            return

        if data.startswith("admin:"):
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ dành cho Admin", show_alert=True)
                return
            act = data.split(":", 1)[1]
            if act == "stop_all":
                c1 = self.stop_all_auto()
                c2 = self.peer_bot.stop_all_auto() if self.peer_bot else 0
                self.tg.answer_callback(cb_id, f"Đã dừng {c1 + c2} phiên auto")
                t, kb = ui.render_admin_panel(self.collect_admin_stats(), is_sunwin=False)
            elif act == "users":
                self.tg.answer_callback(cb_id)
                t, kb = ui.render_admin_users(self.collect_all_user_rows(), is_sunwin=False)
            else:
                self.tg.answer_callback(cb_id, "Đã cập nhật")
                t, kb = ui.render_admin_panel(self.collect_admin_stats(), is_sunwin=False)
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        if data.startswith("stats:view:"):
            scope = data.split(":", 2)[2].strip().lower()
            if scope not in ("all", "md5", "tx", "xd"):
                scope = "all"
            self.tg.answer_callback(cb_id)
            tk = None if scope == "all" else scope
            stats = self.storage.get_bet_stats(tg_id, tk)
            recent = self.storage.get_recent_bets(tg_id, tk, limit=30)
            t, kb = ui.render_stats(stats, recent, scope=scope)
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        if data == "menu:help":
            self.tg.answer_callback(cb_id)
            t, kb = ui.render_help()
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        if data == "menu:home":
            ctx["input_state"] = None
            self.tg.answer_callback(cb_id, "Đã cập nhật số dư")
            self._show_home(chat_id, edit_id, refresh_api=True)
            return

        if data == "auth:login":
            ctx["input_state"] = {"kind": "login_user"}
            m_list = ctx.setdefault("auth_msg_ids", [])
            if msg_id:
                m_list.append(msg_id)
            self.tg.answer_callback(cb_id)
            t = "🔐 <b>ĐĂNG NHẬP LC79</b>\n\nNhập <b>tên tài khoản</b>:"
            kb = ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]])
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
                m_list.append(edit_id)
            else:
                pid = self.tg.send_message(chat_id, t, kb)
                if pid:
                    m_list.append(pid)
            return

        if data == "auth:logout_confirm":
            self.tg.answer_callback(cb_id)
            kb = ui.markup([
                [ui.btn("🚪 ĐĂNG XUẤT", "auth:logout", style=ui.RED), ui.btn("✖ Hủy", "menu:home", style=ui.BLUE)]
            ])
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, "⚠️ <b>Xác nhận đăng xuất LC79?</b>\n<i>Đăng xuất sẽ xóa sạch cài đặt, SL/TP và lịch sử phiên để login lại từ đầu.</i>", kb)
            return

        if data == "auth:logout":
            for tk in ("md5", "tx", "xd"):
                self._stop_table_socket(tg_id, tk)
            self.storage.reset_user_all(tg_id)
            with self.lock:
                self.users.pop(tg_id, None)
                self.last_qr_msg.pop(tg_id, None)
                self.deposit_watch_gen[tg_id] = int(self.deposit_watch_gen.get(tg_id) or 0) + 1
                self.withdraw_watch_gen[tg_id] = int(self.withdraw_watch_gen.get(tg_id) or 0) + 1
                for key in [k for k in self.deposit_cache if k[0] == tg_id]:
                    self.deposit_cache.pop(key, None)
            self.tg.answer_callback(cb_id, "Đã đăng xuất & reset sạch")
            t, kb = ui.render_welcome_logged_out()
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        if not ctx.get("client"):
            self.tg.answer_callback(cb_id, "Vui lòng đăng nhập trước!", show_alert=True)
            self._show_home(chat_id, edit_id)
            return

        if data == "auth:chpass":
            ctx["input_state"] = {"kind": "chpass_old"}
            self.tg.answer_callback(cb_id)
            kb = ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]])
            self.tg.send_message(chat_id, "🔑 Nhập <b>mật khẩu hiện tại</b> (sẽ tự xóa):", kb)
            return

        if data.startswith("tbl:"):
            tbl = normalize_table(data.split(":", 1)[1]) or "md5"
            self.tg.answer_callback(cb_id, f"Mở {config.TABLES[tbl]['short']}...")
            self._sync_balance(ctx, force=True)
            self._ensure_table_running(tg_id, tbl)
            self._push_live_card(tg_id, tbl, force_new=True)
            return

        if data.startswith("auto:"):
            _, act, target = data.split(":", 2)
            targets = ["md5", "tx", "xd"] if target == "all" else [normalize_table(target) or "md5"]
            if act == "toggle":
                tk = targets[0]
                turned_on = False
                if ctx["tables"][tk]["auto"]:
                    ctx["tables"][tk]["auto"] = False
                    ctx["tables"][tk]["low_bal_locked"] = False
                    ctx["tables"][tk]["low_bal_warned"] = False
                    ctx["tables"][tk]["pending_bet"] = None
                    try:
                        self.storage.save_settings(tg_id, tk, ctx["tables"][tk])
                    except Exception:
                        pass
                    self.tg.answer_callback(cb_id, f"Đã TẮT Auto {config.TABLES[tk]['short']}")
                else:
                    ok_run, err_run = self._ensure_table_running(tg_id, tk)
                    if not ok_run:
                        self.tg.answer_callback(
                            cb_id,
                            err_run or f"Không kết nối được {config.TABLES[tk]['short']}!",
                            show_alert=True,
                        )
                        return
                    ctx["tables"][tk]["auto"] = True
                    ctx["tables"][tk]["low_bal_locked"] = False
                    ctx["tables"][tk]["low_bal_warned"] = False
                    try:
                        self.storage.save_settings(tg_id, tk, ctx["tables"][tk])
                    except Exception:
                        pass
                    turned_on = True
                    self.tg.answer_callback(cb_id, f"Đã BẬT Auto {config.TABLES[tk]['short']} — đang mở card live!")
                if msg and "CÀI ĐẶT" in str(msg.get("text") or ""):
                    t, kb = ui.render_settings(tk, ctx["tables"][tk])
                    if edit_id:
                        self.tg.edit_message(chat_id, edit_id, t, kb)
                else:
                    self._show_home(chat_id, edit_id, refresh_api=False)
                if turned_on:
                    self._push_live_card(tg_id, tk, force_new=True)
                return
            if act == "start":
                bal = self._sync_balance(ctx, force=True)
                if bal is None:
                    self.tg.answer_callback(cb_id, "Không đọc được số dư!", show_alert=True)
                    return
                started: list[str] = []
                failed: list[str] = []
                for tk in targets:
                    ok_run, err_run = self._ensure_table_running(tg_id, tk)
                    if not ok_run:
                        failed.append(f"{config.TABLES[tk]['short']}: {err_run}")
                        continue
                    ctx["tables"][tk]["auto"] = True
                    ctx["tables"][tk]["low_bal_locked"] = False
                    ctx["tables"][tk]["low_bal_warned"] = False
                    try:
                        self.storage.save_settings(tg_id, tk, ctx["tables"][tk])
                    except Exception:
                        pass
                    started.append(tk)
                if not started:
                    self.tg.answer_callback(
                        cb_id,
                        " | ".join(failed) or "Không bật được Auto!",
                        show_alert=True,
                    )
                    return
                if failed:
                    self.tg.answer_callback(
                        cb_id,
                        f"Đã bật {len(started)}/{len(targets)} bàn (lỗi: {', '.join(failed)})",
                        show_alert=True,
                    )
                else:
                    self.tg.answer_callback(cb_id, f"Đã BẬT Auto ({len(started)} bàn)!")
                if len(targets) == 1 and ctx["tables"][targets[0]].get("card_msg_id") == msg_id:
                    self._push_live_card(tg_id, targets[0], force_edit=True)
                else:
                    self._show_home(chat_id, edit_id, refresh_api=False)
                    for tk in started:
                        self._push_live_card(tg_id, tk, force_new=True)
                return
            else:
                for tk in targets:
                    ctx["tables"][tk]["auto"] = False
                    ctx["tables"][tk]["low_bal_locked"] = False
                    ctx["tables"][tk]["low_bal_warned"] = False
                    ctx["tables"][tk]["pending_bet"] = None
                    try:
                        self.storage.save_settings(tg_id, tk, ctx["tables"][tk])
                    except Exception:
                        pass
                self.tg.answer_callback(cb_id, "Đã DỪNG Auto")

            if len(targets) == 1 and ctx["tables"][targets[0]].get("card_msg_id") == msg_id:
                self._push_live_card(tg_id, targets[0], force_edit=True)
            else:
                self._show_home(chat_id, edit_id, refresh_api=True)
            return

        if data == "wallet:balance":
            bal = self._sync_balance(ctx, force=True)
            self.tg.answer_callback(
                cb_id,
                f"Số dư: {ui.fmt(bal)}đ" if bal is not None else "Không đọc được số dư",
                show_alert=True,
            )
            return

        if data == "wallet:deposit":
            self.tg.answer_callback(cb_id)
            self._sync_balance(ctx, force=True)
            t, kb = ui.render_deposit_menu(ctx["balance"])
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        if data.startswith("dep:amt:"):
            amt = int(data.split(":", 2)[2])
            self.tg.answer_callback(cb_id, f"QR {ui.fmt(amt)}đ...")
            threading.Thread(target=self._send_deposit_qr, args=(chat_id, amt), daemon=True).start()
            return

        if data == "dep:custom":
            ctx["input_state"] = {"kind": "dep_custom"}
            self.tg.answer_callback(cb_id)
            kb = ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]])
            self.tg.send_message(chat_id, "✏️ Nhập số tiền nạp (vd: <code>50k</code>, <code>100000</code>):", kb)
            return

        if data == "wallet:withdraw":
            self.tg.answer_callback(cb_id, "Đang tải...")
            self._show_withdraw(chat_id, edit_id)
            return

        if data.startswith("wd:amt:"):
            amt = int(data.split(":", 2)[2])
            self.tg.answer_callback(cb_id)
            self._ask_withdraw_confirm(chat_id, amt, edit_id)
            return

        if data == "wd:custom":
            ctx["input_state"] = {"kind": "wd_custom"}
            self.tg.answer_callback(cb_id)
            kb = ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]])
            self.tg.send_message(chat_id, "✏️ Nhập số tiền rút (kể cả số lẻ, vd: <code>234567</code>):", kb)
            return

        if data.startswith("wd:confirm:"):
            amt = int(data.split(":", 2)[2])
            self.tg.answer_callback(cb_id, "Đang gửi lệnh rút...")
            try:
                res = ctx["client"].withdraw(amt)
                if res.get("current_money") is not None:
                    self._apply_balance(ctx, int(res["current_money"]))
                else:
                    self._sync_balance(ctx, force=True)
                msg_ok = (
                    f"✅ <b>Đã gửi lệnh rút!</b>\n"
                    f"• Tiền: <b><code>{ui.fmt(res['amount'])}đ</code></b>\n"
                    f"• Ví: <code>{ui.esc(res['bank'])}</code> ****{ui.esc(res['account_tail'])}\n"
                    f"• Số dư còn: <code>{ui.fmt(ctx['balance'])}đ</code>"
                )
                kb = ui.markup([[ui.btn("🏠 Menu", "menu:home", style=ui.GREEN)]])
                if edit_id:
                    self.tg.edit_message(chat_id, edit_id, msg_ok, kb)
                    wd_msg_id = edit_id
                else:
                    wd_msg_id = self.tg.send_message(chat_id, msg_ok, kb)
                self._start_withdraw_watcher(tg_id, res, wd_msg_id)
            except Exception as exc:
                kb = ui.markup([[ui.btn("🔙 Quay lại", "wallet:withdraw", style=ui.RED)]])
                if edit_id:
                    self.tg.edit_message(chat_id, edit_id, f"❌ <b>Rút thất bại:</b> {ui.esc(str(exc)[:180])}", kb)
            return

        if data.startswith("cfg:"):
            parts = data.split(":")
            action = parts[1]
            if action == "baseline":
                bal = self._sync_balance(ctx, force=True)
                if bal is not None:
                    with self.lock:
                        ctx["initial_balance"] = bal
                        for st in ctx["tables"].values():
                            st["initial_balance"] = bal
                    self.storage.update_balance(tg_id, bal, reset_baseline=True)
                self.tg.answer_callback(cb_id, "Đã đặt lại mốc vốn!", show_alert=True)
                self._show_home(chat_id, edit_id)
                return

            tbl = normalize_table(parts[2]) or "md5"
            st = ctx["tables"][tbl]
            if action == "menu":
                self.tg.answer_callback(cb_id)
            elif action == "pm" and len(parts) >= 4:
                pm = config.normalize_play_mode(parts[3])
                st["play_mode"] = pm
                self.storage.save_table_settings(tg_id, tbl, st)
                self.tg.answer_callback(cb_id, f"Chế độ: {config.PLAY_MODES[pm]['short']}")
            elif action == "betmenu":
                self.tg.answer_callback(cb_id)
                t, kb = ui.render_bet_presets(tbl, st["base_bet"])
                if edit_id:
                    self.tg.edit_message(chat_id, edit_id, t, kb)
                return
            elif action == "setbet" and len(parts) >= 4:
                st["base_bet"] = max(1000, int(parts[3]))
                self.storage.save_table_settings(tg_id, tbl, st)
                self.tg.answer_callback(cb_id, f"Cược gốc: {ui.fmt(st['base_bet'])}đ")
            elif action == "custombet":
                ctx["input_state"] = {"kind": "set_bet", "table": tbl}
                self.tg.answer_callback(cb_id)
                self.tg.send_message(
                    chat_id,
                    "✏️ Nhập mức cược gốc (vd: <code>5k</code>, <code>20000</code>):",
                    ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
                )
                return
            elif action == "airange":
                ctx["input_state"] = {"kind": "set_airange", "table": tbl}
                self.tg.answer_callback(cb_id)
                self.tg.send_message(
                    chat_id,
                    "📊 Nhập biên AI đánh nhỏ–to: <code>Min Max</code>\nVí dụ: <code>2k 25k</code> (hoặc <code>0 0</code> = tự động theo số dư).",
                    ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
                )
                return
            elif action in ("lot", "quad"):
                st["lot_enabled"] = True
                st["lot_quad_enabled"] = True
                self.tg.answer_callback(cb_id, "Lót 3T/3Đ và Lót Tứ luôn mặc định bật")
            elif action == "autowd":
                tp = int(st.get("stop_win") or 0)
                if not st.get("auto_withdraw", False):
                    if tp < 200_000:
                        self.tg.answer_callback(cb_id, "Cần đặt TP ≥ 200.000đ trước", show_alert=True)
                        self.tg.send_message(
                            chat_id,
                            "⚠️ Để bật <b>Auto Rút Full TP</b>, bạn hãy vào <b>Dừng lỗ / Chốt lãi</b> và đặt mức chốt lãi từ <b>200.000đ</b> trở lên trước.",
                        )
                        return
                    client = ctx.get("client")
                    if not client:
                        self.tg.answer_callback(cb_id, "Chưa đăng nhập LC79", show_alert=True)
                        return
                    try:
                        banks = client.get_linked_banks()
                    except Exception:
                        banks = []
                    if not banks:
                        self.tg.answer_callback(cb_id, "Chưa có ngân hàng liên kết!", show_alert=True)
                        self.tg.send_message(
                            chat_id,
                            "⚠️ Tài khoản chưa có ngân hàng liên kết sẵn nên chưa thể bật <b>Auto Rút Full TP</b>. Vui lòng thêm ngân hàng trên LC79 trước.",
                        )
                        return
                    st["auto_withdraw"] = True
                    self.storage.save_table_settings(tg_id, tbl, st)
                    self.tg.answer_callback(cb_id, f"Đã BẬT Auto rút full về {banks[0]['bankCode']}")
                else:
                    st["auto_withdraw"] = False
                    self.storage.save_table_settings(tg_id, tbl, st)
                    self.tg.answer_callback(cb_id, "Đã TẮT Auto rút TP")
            elif action == "risk":
                ctx["input_state"] = {"kind": "set_risk", "table": tbl}
                self.tg.answer_callback(cb_id)
                self.tg.send_message(
                    chat_id,
                    "🛑 <b>CÀI DỪNG LỖ / CHỐT LÃI</b>\nNhập: <code>Dừng_lỗ Chốt_lãi</code>\nVí dụ: <code>200k 500k</code> (nhập <code>0</code> để tắt).",
                    ui.markup([[ui.btn("✖ Hủy", "menu:cancel_input", style=ui.RED)]]),
                )
                return
            t, kb = ui.render_settings(tbl, st)
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return

        self.tg.answer_callback(cb_id)

    def run(self) -> None:
        if not config.LC79_BOT_USERNAME:
            me = self.tg.get_me()
            if me and me.get("username"):
                config.LC79_BOT_USERNAME = str(me["username"]).strip().lstrip("@")
                log.info("Auto-detected LC79 bot username: @%s", config.LC79_BOT_USERNAME)
        self.tg.set_commands()
        self.utils.start_background_loops()
        log.info("LC79 Telegram Bot đã khởi động...")
        offset = 0
        while self.running:
            updates = self.tg.get_updates(offset, timeout=config.POLL_TIMEOUT)
            for upd in updates:
                offset = max(offset, int(upd.get("update_id", 0)) + 1)
                try:
                    if "message" in upd:
                        threading.Thread(target=self.handle_message, args=(upd["message"],), daemon=True).start()
                    elif "callback_query" in upd:
                        threading.Thread(target=self.handle_callback, args=(upd["callback_query"],), daemon=True).start()
                except Exception as exc:
                    log.exception("Update handler error: %s", exc)

    def shutdown(self) -> None:
        self.running = False
        self.utils.stop()
        for key in list(self.sockets.keys()):
            self._stop_table_socket(*key)


def _start_health_server(bot: LC79BotApp, sunwin_bot: Any = None) -> None:
    import os
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    port_raw = os.environ.get("PORT", "").strip()
    if not port_raw:
        return
    try:
        port = int(port_raw)
    except ValueError:
        return

    started_at = time.time()

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            payload = json.dumps({
                "ok": True,
                "service": "lc79-telebot",
                "uptime_sec": int(time.time() - started_at),
                "active_users": len(bot.users),
                "sunwin_enabled": bool(sunwin_bot),
                "sunwin_users": len(sunwin_bot.users) if sunwin_bot else 0,
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    def _serve() -> None:
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
            log.info("Health server listening on 0.0.0.0:%d", port)
            srv.serve_forever()
        except Exception as exc:
            log.warning("Health server err: %s", str(exc)[:120])

    threading.Thread(target=_serve, daemon=True).start()


def main() -> None:
    if not config.BOT_TOKEN:
        print("Thiếu biến môi trường TELEGRAM_BOT_TOKEN! Xem file .env.example.", file=sys.stderr)
        sys.exit(2)
    bot = LC79BotApp(config.BOT_TOKEN)
    sunwin_bot = None
    if config.SUNWIN_BOT_TOKEN:
        from sunwin_bot import SunwinBotApp
        sunwin_bot = SunwinBotApp(config.SUNWIN_BOT_TOKEN, peer_bot=bot, utils=bot.utils)
        bot.peer_bot = sunwin_bot
        threading.Thread(target=sunwin_bot.run, daemon=True).start()
        log.info("spiderman auto cược SunWin đã khởi chạy chung tiến trình.")
    _start_health_server(bot, sunwin_bot)

    def _sig(_signum: int, _frame: Any) -> None:
        log.info("Đang tắt bot an toàn...")
        if sunwin_bot:
            sunwin_bot.shutdown()
        bot.shutdown()

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    bot.run()


if __name__ == "__main__":
    main()
