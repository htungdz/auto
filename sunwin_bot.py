from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any

import requests

import config
import ui
from engine import TxQuantEngine, calc_ai_bet, signal_strength

try:
    import msgpack
except ImportError:
    msgpack = None

try:
    import websocket
except ImportError:
    websocket = None

log = logging.getLogger("sunwin_bot")

SUNWIN_LOGIN_URL = "https://api.azhkthg1.net/id"
SUNWIN_WS_BASE = "wss://websocket.azhkthg1.net/wsbinary"
SUNWIN_HSK = "kUHH2za4EuRjWGPk"
SUNWIN_DEVICE_ID = "3XO9KXIYx9E3g1y0ggmh"
SUNWIN_PLATFORM_ID = 4
SUNWIN_ORIGIN = "https://web.sunwin.republican"
SUNWIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
SUNWIN_HEADERS = {
    "accept": "*/*",
    "accept-language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    "authorization": "5b06352693c74b649d6824f4a91ced44",
    "content-type": "application/json; charset=UTF-8",
    "origin": SUNWIN_ORIGIN,
    "referer": SUNWIN_ORIGIN + "/",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "cross-site",
    "priority": "u=1, i",
    "user-agent": SUNWIN_UA,
}
SUNWIN_PROXY = (os.environ.get("PROXY") or os.environ.get("SUNWIN_PROXY", "")).strip()

MSG_LOGIN = 1
MSG_ZONE_PLUGIN = 6
MSG_PING = 7

CMD_BET = 1000
CMD_START_GAME = 1002
CMD_SHOW_RESULT = 1003
CMD_CALC_RESULT = 1004
CMD_SUBSCRIBE_INFO = 1005
CMD_UPDATE_BET_INFO = 1008
CMD_USER_INFO = 100
CMD_BALANCE = 310

GIF_FILES = {
    "win": "win.gif",
    "lose": "lose.gif",
    "tp": "tp.gif",
    "sl": "sl.gif",
}


def _parse_money(raw: str) -> int:
    s = str(raw or "").strip().lower().replace(" ", "").replace("đ", "").replace("vnd", "").replace("d", "")
    mult = 1
    if s.endswith("k"):
        mult = 1_000
        s = s[:-1]
    elif s.endswith("m") or s.endswith("tr"):
        mult = 1_000_000
        s = s[:-2] if s.endswith("tr") else s[:-1]
    elif s.endswith("b") or s.endswith("ty"):
        mult = 1_000_000_000
        s = s[:-2] if s.endswith("ty") else s[:-1]
    if mult > 1:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "").replace(".", "")
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return -1
    return int(round(float(s) * mult))


def sunwin_login(username: str, password: str, timeout: float = 12.0) -> dict[str, Any]:
    uname = username.strip().lower()
    ts = str(int(time.time() * 1000))
    raw_hash = f"{uname}{password}{SUNWIN_PLATFORM_ID}{SUNWIN_DEVICE_ID}{ts}{SUNWIN_HSK}"
    h = hashlib.md5(raw_hash.encode("utf-8")).hexdigest()
    payload = {
        "command": "loginWebHash",
        "username": uname,
        "password": password,
        "platformId": SUNWIN_PLATFORM_ID,
        "advId": "",
        "deviceId": SUNWIN_DEVICE_ID,
        "hash": h,
        "brand": "sun.win",
        "sessionId": "",
        "timestamp": ts,
    }
    proxies = {"http": SUNWIN_PROXY, "https": SUNWIN_PROXY} if SUNWIN_PROXY else None
    resp = requests.post(
        SUNWIN_LOGIN_URL,
        headers=SUNWIN_HEADERS,
        json=payload,
        proxies=proxies,
        timeout=timeout,
    )
    if resp.status_code == 403:
        raw_txt = (resp.text or "")[:180].lower()
        if "cloudflare" in raw_txt or "just a moment" in raw_txt or "attention required" in raw_txt or "cf-ray" in str(resp.headers).lower():
            raise ValueError(
                "Sunwin (Cloudflare) đang chặn IP máy chủ Render (403). "
                "Bạn hãy chạy trên VPS/máy IP Việt Nam hoặc thêm biến SUNWIN_PROXY."
            )
        raise ValueError(f"Sunwin từ chối kết nối (HTTP 403). Kiểm tra lại mạng hoặc thêm SUNWIN_PROXY.")
    if resp.status_code >= 400:
        raise ValueError(f"Lỗi máy chủ Sunwin (HTTP {resp.status_code}). Thử lại sau.")
    try:
        data = resp.json()
    except Exception:
        raise ValueError("Phản hồi Sunwin không hợp lệ (có thể bị WAF/Cloudflare chặn).")
    if data.get("status") != 0:
        msg = data.get("message") or data.get("msg") or f"status={data.get('status')}"
        raise ValueError(f"Đăng nhập thất bại: {msg}")
    inner = data.get("data") or {}
    if not inner.get("wsToken") or not inner.get("info") or not inner.get("signature"):
        raise ValueError("Phản hồi thiếu wsToken / info / signature.")
    return inner


class SunwinTG:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"
        self.session = requests.Session()
        self.gif_cache: dict[str, str] = {}
        self.base_dir = os.path.dirname(os.path.abspath(__file__))

    def _call(self, method: str, payload: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        try:
            r = self.session.post(f"{self.base}/{method}", json=payload or {}, timeout=timeout)
            return r.json()
        except Exception as exc:
            log.warning("TG %s error: %s", method, str(exc)[:120])
            return {"ok": False}

    def get_me(self) -> dict[str, Any] | None:
        res = self._call("getMe", {})
        return res.get("result") if res.get("ok") and isinstance(res.get("result"), dict) else None

    def set_commands(self) -> None:
        user_cmds = [
            {"command": "start", "description": "Mở giao diện chính"},
            {"command": "login", "description": "Đăng nhập Sunwin"},
            {"command": "auto", "description": "Bật auto cược"},
            {"command": "stop", "description": "Dừng auto cược"},
            {"command": "stats", "description": "Xem thống kê"},
            {"command": "help", "description": "Hướng dẫn nhanh"},
        ]
        self._call("setMyCommands", {"commands": user_cmds})


    def get_updates(self, offset: int, timeout: int = 30) -> list[dict[str, Any]]:
        res = self._call(
            "getUpdates",
            {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]},
            timeout=timeout + 10,
        )
        return res.get("result") or [] if res.get("ok") else []

    def send_message(self, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._call("sendMessage", payload)
        if not res.get("ok") and reply_markup:
            payload["reply_markup"] = ui.strip_button_styles(reply_markup)
            res = self._call("sendMessage", payload)
        if res.get("ok"):
            return int(res["result"]["message_id"])
        return None

    def edit_message(self, chat_id: int, message_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._call("editMessageText", payload)
        if not res.get("ok") and reply_markup:
            payload["reply_markup"] = ui.strip_button_styles(reply_markup)
            res = self._call("editMessageText", payload)
        return bool(res.get("ok"))

    def delete_message(self, chat_id: int, message_id: int) -> None:
        self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def answer_callback(self, cb_id: str, text: str = "", show_alert: bool = False) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:190], "show_alert": show_alert})

    def send_anim_file(self, chat_id: int, fname: str, caption: str = "") -> None:
        fid = self.gif_cache.get(fname)
        if fid:
            res = self._call(
                "sendAnimation",
                {"chat_id": chat_id, "animation": fid, "caption": caption, "parse_mode": "HTML"},
            )
            if res.get("ok"):
                return
            self.gif_cache.pop(fname, None)
        path = os.path.join(self.base_dir, fname)
        if not os.path.exists(path):
            return
        mime = "video/mp4" if fname.lower().endswith(".mp4") else "image/gif"
        try:
            with open(path, "rb") as f:
                r = self.session.post(
                    f"{self.base}/sendAnimation",
                    data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
                    files={"animation": (fname, f, mime)},
                    timeout=25.0,
                )
            res = r.json()
            if res.get("ok"):
                anim = res["result"].get("animation") or res["result"].get("document") or {}
                if anim.get("file_id"):
                    self.gif_cache[fname] = str(anim["file_id"])
        except Exception as exc:
            log.warning("send_anim_file %s err: %s", fname, str(exc)[:120])

    def send_gif(self, chat_id: int, kind: str, caption: str = "") -> None:
        return


class SunwinUserSession:
    def __init__(self, bot: "SunwinBotApp", tg_id: int, chat_id: int) -> None:
        self.bot = bot
        self.tg_id = tg_id
        self.chat_id = chat_id
        self.lock = threading.RLock()

        self.tg_name = ""
        self.tg_username = ""
        self.is_vip = True
        self.is_admin = tg_id in config.ADMIN_TELEGRAM_IDS

        self.logged_in = False
        self.username = ""
        self.display_name = ""
        self.ws_token = ""
        self.info = ""
        self.signature = ""
        self.balance = 0
        self.initial_balance = 0

        self.auto = False
        self.play_mode = "ai"
        self.base_bet = 5_000
        self.stop_loss = 0
        self.stop_win = 0

        self.engine = TxQuantEngine()
        self.sid: int | None = None
        self.game_state = 0
        self.rm_t = 0
        self.pool_tai = 0
        self.pool_xiu = 0
        self.users_tai = 0
        self.users_xiu = 0

        self.total_win = 0
        self.total_lose = 0
        self.win_streak = 0
        self.lose_streak = 0
        self.round_idx = 0
        self.recent_bets: list[int] = []
        self.last_gif_round = -99
        self.last_logo_sent = 0.0

        self.card_msg_id: int | None = None
        self.last_card_edit = 0.0
        self.bet_sid: int | None = None
        self.active_bet: dict[str, Any] | None = None
        self.last_result: dict[str, Any] | None = None
        self.input_state: str | None = None

        self.ws: Any = None
        self.ws_running = False
        self.ws_connected = False
        self.subscribed = False
        self.ping_seq = 0
        self._ws_gen = 0

    def pnl(self) -> int:
        if not self.initial_balance:
            return 0
        return int(self.balance) - int(self.initial_balance)

    def reset_stats(self) -> None:
        self.initial_balance = self.balance
        self.total_win = 0
        self.total_lose = 0
        self.win_streak = 0
        self.lose_streak = 0
        self.round_idx = 0
        self.recent_bets.clear()
        self.last_result = None

    def start_ws(self) -> None:
        if msgpack is None or websocket is None:
            self.bot.tg.send_message(self.chat_id, "⚠️ Server thiếu thư viện <code>msgpack</code> hoặc <code>websocket-client</code>.")
            return
        self.stop_ws()
        with self.lock:
            self._ws_gen += 1
            gen = self._ws_gen
            self.ws_running = True
            self.ws_connected = False
            self.subscribed = False
        threading.Thread(target=self._ws_loop, args=(gen,), daemon=True).start()

    def stop_ws(self) -> None:
        with self.lock:
            self._ws_gen += 1
            self.ws_running = False
            self.ws_connected = False
            self.subscribed = False
            ws = self.ws
            self.ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _send_pkt(self, payload: list[Any]) -> bool:
        ws = self.ws
        if ws is None or not self.ws_connected or msgpack is None:
            return False
        try:
            raw = msgpack.packb(payload, use_bin_type=True)
            ws.send(raw, opcode=websocket.ABNF.OPCODE_BINARY)
            return True
        except Exception as exc:
            log.warning("Sunwin send err: %s", str(exc)[:100])
            return False

    def _ws_loop(self, gen: int) -> None:
        while self.ws_running and self._ws_gen == gen and self.logged_in:
            url = f"{SUNWIN_WS_BASE}?token={self.ws_token}"
            ping_stop = threading.Event()

            def _on_open(ws_app: Any) -> None:
                if self._ws_gen != gen:
                    ws_app.close()
                    return
                with self.lock:
                    self.ws = ws_app
                    self.ws_connected = True
                    self.subscribed = False
                self._send_pkt([MSG_LOGIN, "MiniGame", "", "", {"info": self.info, "signature": self.signature}])

                def _ping() -> None:
                    while not ping_stop.wait(5.0):
                        if not self.ws_connected or self._ws_gen != gen:
                            break
                        with self.lock:
                            self.ping_seq += 1
                            seq = self.ping_seq
                        self._send_pkt([MSG_PING, "Simms", seq, 0])

                threading.Thread(target=_ping, daemon=True).start()

            def _on_message(_ws_app: Any, message: Any) -> None:
                if self._ws_gen != gen:
                    return
                try:
                    if isinstance(message, (bytes, bytearray)):
                        msg = msgpack.unpackb(message, raw=False)
                    elif isinstance(message, str):
                        msg = json.loads(message)
                    else:
                        return
                except Exception:
                    return
                self._handle_ws_msg(msg)

            def _on_close(_ws_app: Any, _code: Any, _reason: Any) -> None:
                ping_stop.set()
                with self.lock:
                    if self._ws_gen == gen:
                        self.ws_connected = False
                        self.subscribed = False

            def _on_error(_ws_app: Any, _err: Any) -> None:
                ping_stop.set()

            ws_headers = [
                f"Origin: {SUNWIN_ORIGIN}",
                f"User-Agent: {SUNWIN_UA}",
                "Accept-Language: vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
            ]
            ws_app = websocket.WebSocketApp(
                url,
                header=ws_headers,
                on_open=_on_open,
                on_message=_on_message,
                on_close=_on_close,
                on_error=_on_error,
            )
            try:
                ws_app.run_forever(ping_interval=0)
            except Exception as exc:
                log.warning("Sunwin WS err (%s): %s", self.tg_id, str(exc)[:100])
            ping_stop.set()
            if self.ws_running and self._ws_gen == gen and self.logged_in:
                time.sleep(3.0)

    def _update_pool(self, gi: Any) -> None:
        if not isinstance(gi, list):
            return
        for item in gi:
            if isinstance(item, dict) and item.get("aid") == 1:
                b = item.get("B") or {}
                s = item.get("S") or {}
                self.users_tai = int(b.get("tU") or 0)
                self.pool_tai = int(b.get("tB") or 0)
                self.users_xiu = int(s.get("tU") or 0)
                self.pool_xiu = int(s.get("tB") or 0)
                break

    def _handle_ws_msg(self, msg: Any) -> None:
        if not isinstance(msg, list) or not msg:
            return

        if not self.subscribed and msg[0] == MSG_LOGIN and len(msg) > 1 and msg[1] is True:
            self.subscribed = True
            self._send_pkt([MSG_ZONE_PLUGIN, "MiniGame", "taixiuPlugin", {"cmd": CMD_SUBSCRIBE_INFO}])
            return

        body = msg[1] if len(msg) > 1 and isinstance(msg[1], dict) else None
        if not body:
            return
        cmd = body.get("cmd")

        if cmd == CMD_USER_INFO:
            with self.lock:
                self.display_name = str(body.get("dn") or body.get("displayName") or body.get("nickname") or body.get("name") or body.get("u") or self.username)
                gold = (body.get("As") or {}).get("gold")
                if gold is not None:
                    self.balance = int(gold)
                    if not self.initial_balance:
                        self.initial_balance = self.balance
            return

        if cmd == CMD_BALANCE:
            gold = (body.get("As") or {}).get("gold")
            if gold is not None:
                with self.lock:
                    self.balance = int(gold)
            return

        if cmd == CMD_SUBSCRIBE_INFO:
            with self.lock:
                self.sid = body.get("sid")
                self.game_state = int(body.get("gS") or 0)
                self.rm_t = int(body.get("rmT") or 0)
                self._update_pool(body.get("gi"))
                htr = body.get("htr") or []
                recs = []
                for r in htr:
                    if not isinstance(r, dict):
                        continue
                    d1, d2, d3 = int(r.get("d1") or 0), int(r.get("d2") or 0), int(r.get("d3") or 0)
                    if d1 and d2 and d3:
                        total = d1 + d2 + d3
                        recs.append({
                            "session": r.get("sid"),
                            "result": config.TAI if total > 10 else config.XIU,
                            "dice": [d1, d2, d3],
                            "total": total,
                        })
                if recs:
                    self.engine.ingest(recs)
            if self.auto and self.game_state == 2 and self.rm_t >= 3000:
                self._maybe_place_auto_bet()
            return

        if cmd == CMD_START_GAME:
            with self.lock:
                self.sid = body.get("sid")
                self.game_state = 2
                self.rm_t = int(body.get("rmT") or 50000)
                self.bet_sid = None
                self.active_bet = None
                self.pool_tai = self.pool_xiu = 0
                self.users_tai = self.users_xiu = 0
            if self.auto:
                self._maybe_place_auto_bet()
            return

        if cmd == CMD_UPDATE_BET_INFO:
            with self.lock:
                if body.get("sid") is not None:
                    self.sid = body.get("sid")
                self._update_pool(body.get("gi"))
            if self.auto and self.active_bet and self.sid == self.active_bet.get("sid"):
                self._update_live_card(force=False)
            return

        if cmd == CMD_BET:
            if body.get("aid") == 1:
                with self.lock:
                    ab = body.get("ab")
                    if ab is not None:
                        self.balance = int(ab)
                    if self.active_bet and self.active_bet.get("sid") == self.sid:
                        self.active_bet["confirmed"] = True
                if self.auto:
                    self._update_live_card(force=True)
            return

        if cmd == CMD_SHOW_RESULT:
            d1, d2, d3 = int(body.get("d1") or 0), int(body.get("d2") or 0), int(body.get("d3") or 0)
            if not (d1 and d2 and d3):
                return
            total = d1 + d2 + d3
            actual = config.TAI if total > 10 else config.XIU
            self._handle_round_result(actual, [d1, d2, d3], total)
            return

        if cmd == CMD_CALC_RESULT:
            with self.lock:
                self.game_state = 3
            return

    def _risk_stop_reason(self) -> tuple[str, str] | None:
        pnl = self.pnl()
        if self.stop_win > 0 and pnl >= self.stop_win:
            return ("tp", f"🎉 ĐÃ CHỐT LÃI <b>{ui.signed(pnl)}</b> (Mục tiêu +{ui.fmt(self.stop_win)}đ)")
        if self.stop_loss > 0 and pnl <= -self.stop_loss:
            return ("sl", f"🛑 ĐÃ DỪNG LỖ <b>{ui.signed(pnl)}</b> (Giới hạn -{ui.fmt(self.stop_loss)}đ)")
        return None

    def _maybe_place_auto_bet(self) -> None:
        risk_to_send: tuple[str, str] | None = None
        low_bal_msg: str | None = None
        with self.lock:
            if not self.auto or not self.logged_in or not self.ws_connected:
                return
            sid = self.sid
            if not sid or self.bet_sid == sid:
                return
            risk = self._risk_stop_reason()
            if risk:
                self.auto = False
                risk_to_send = risk
            else:
                pred_info = self.engine.predict(play_mode=self.play_mode)
                side = pred_info["side"]
                p_side = float(pred_info.get("p") or 0.52)
                amt = calc_ai_bet(
                    balance=self.balance,
                    base_bet=self.base_bet,
                    p_side=p_side,
                    win_streak=self.win_streak,
                    lose_streak=self.lose_streak,
                    play_mode=self.play_mode,
                    round_idx=self.round_idx,
                    last_bet=self.recent_bets[-1] if self.recent_bets else 0,
                    recent_bets=self.recent_bets,
                    pnl=self.pnl(),
                    stop_win=self.stop_win,
                    stop_loss=self.stop_loss,
                )
                if self.balance < 1_000 or amt > self.balance:
                    self.auto = False
                    low_bal_msg = f"⚠️ Số dư không đủ (<code>{ui.fmt(self.balance)}đ</code>). Đã tạm dừng auto."
        if risk_to_send:
            self._send_risk_stop(risk_to_send[0], risk_to_send[1])
            return
        if low_bal_msg:
            self.bot.tg.send_message(self.chat_id, low_bal_msg)
            return
        with self.lock:
            if not self.auto or not self.logged_in or not self.ws_connected or self.sid != sid or self.bet_sid == sid:
                return
            side_id = 1 if side == config.TAI else 2
            self.bet_sid = sid
            self.active_bet = {
                "sid": sid,
                "side": side,
                "side_id": side_id,
                "p_side": p_side,
                "bridge": pred_info.get("bridge") or "",
                "amount": amt,
                "confirmed": False,
                "phase": "BETTING",
            }
            self.recent_bets.append(amt)
            if len(self.recent_bets) > 10:
                self.recent_bets = self.recent_bets[-10:]
            self.round_idx += 1

        ok = self._send_pkt([
            MSG_ZONE_PLUGIN,
            "MiniGame",
            "taixiuPlugin",
            {"cmd": CMD_BET, "b": amt, "aid": 1, "sid": sid, "eid": side_id},
        ])
        if ok:
            self._update_live_card(force=True, new_round=True)
        else:
            with self.lock:
                self.bet_sid = None
                self.active_bet = None

    def _handle_round_result(self, actual: str, dice: list[int], total: int) -> None:
        gif_kind: str | None = None
        gif_caption = ""
        risk_hit: tuple[str, str] | None = None
        with self.lock:
            sid = self.sid
            self.game_state = 3
            self.engine.ingest([{"session": sid, "result": actual, "dice": dice, "total": total}])
            bet = self.active_bet
            if bet and bet.get("sid") == sid:
                pred = bet["side"]
                amt = int(bet["amount"])
                self.engine.record(pred, bet["p_side"], actual)
                won = (pred == actual)
                if won:
                    self.total_win += 1
                    self.win_streak += 1
                    self.lose_streak = 0
                    delta = int(round(amt * config.WIN_NET_RATE))
                    res_label = f"✅ <b>THẮNG +{ui.fmt(delta)}đ</b>"
                    gif_kind = "win"
                else:
                    self.total_lose += 1
                    self.lose_streak += 1
                    self.win_streak = 0
                    delta = -amt
                    res_label = f"❌ <b>THUA -{ui.fmt(amt)}đ</b>"
                    gif_kind = "lose"
                self.last_result = {
                    "sid": sid,
                    "actual": actual,
                    "dice": dice,
                    "total": total,
                    "won": won,
                    "delta": delta,
                    "label": res_label,
                }
                bet["phase"] = "RESULT"
                bet["result_label"] = res_label
                bet["dice"] = dice
                bet["total"] = total
                bet["actual"] = actual
                need_card = True
                risk_hit = self._risk_stop_reason()
                if risk_hit:
                    self.auto = False
                elif gif_kind and (self.round_idx - self.last_gif_round) >= config.GIF_COOLDOWN_ROUNDS:
                    self.last_gif_round = self.round_idx
                    gif_caption = f"<b>PHIÊN #{sid}</b> • {res_label}\nSố dư: <code>{ui.fmt(self.balance)}đ</code> ({ui.signed(self.pnl())})"
                else:
                    gif_kind = None
            else:
                need_card = False

        if need_card:
            self._update_live_card(force=True)
        if risk_hit:
            self._send_risk_stop(risk_hit[0], risk_hit[1])

    def _send_risk_stop(self, kind: str, reason: str) -> None:
        self.bot.tg.send_message(self.chat_id, f"{reason}\nĐã tự động dừng Auto Cược SunWin.")
        t, kb = self.render_home()
        self.bot.tg.send_message(self.chat_id, t, kb)

    def _update_live_card(self, force: bool = False, new_round: bool = False) -> None:
        now = time.time()
        if not force and (now - self.last_card_edit) < config.CARD_EDIT_MIN_INTERVAL:
            return
        self.last_card_edit = now
        bet = self.active_bet
        if not bet:
            return
        sid = bet["sid"]
        side_txt = ui.side_badge(bet["side"])
        amt_txt = f"<code>{ui.fmt(bet['amount'])}đ</code>"
        s_lbl, s_bar = signal_strength(bet["p_side"])
        m_short = config.PLAY_MODES.get(self.play_mode, config.PLAY_MODES["ai"])["short"]
        road = ui.road_strip(self.engine.recent_road(10), 10)
        wl = f"{self.total_win}W-{self.total_lose}L"
        phase = bet.get("phase") or "BETTING"

        if phase == "RESULT":
            dice_txt = ui.dice_row(bet.get("dice"))
            res_line = bet.get("result_label") or "—"
            actual_txt = ui.side_badge(bet.get("actual"))
            text = (
                f"◆ <b>SUNWIN</b> · <b>PHIÊN #{sid}</b>\n"
                f"{res_line}\n"
                f"Cửa: {side_txt}\n"
                f"Tiền: {amt_txt}\n"
                f"Kết quả: {dice_txt} → <b>{bet.get('total')}</b>  {actual_txt}\n"
                f"{road}\n"
                f"<i>Số dư:</i> <b><code>{ui.fmt(self.balance)}đ</code></b>  ·  <i>{ui.signed(self.pnl())} · {wl} · {m_short}</i>"
            )
        else:
            ack = "🟢 Đã khớp lệnh" if bet.get("confirmed") else "⏳ Đang gửi lệnh..."
            br = ui.esc(bet.get("bridge") or "")
            br_line = f"Cầu AI: <b>{br}</b>\n" if br and br != "khởi tạo" else ""
            text = (
                f"◆ <b>SUNWIN</b> · <b>PHIÊN #{sid}</b>\n"
                f"{ack}  ·  <b>{bet['p_side']:.0%}</b> <i>{s_lbl}</i> <code>{s_bar}</code>\n"
                f"Cửa: {side_txt}\n"
                f"Tiền: {amt_txt}\n"
                f"{br_line}"
                f"Kết quả: <i>Đang chờ mở bát...</i>\n"
                f"{road}\n"
                f"<i>Số dư:</i> <b><code>{ui.fmt(self.balance)}đ</code></b>  ·  <i>{ui.signed(self.pnl())} · {wl} · {m_short}</i>"
            )

        if new_round and self.card_msg_id:
            if self.bot.tg.edit_message(self.chat_id, self.card_msg_id, text, None):
                return
            self.card_msg_id = None

        if self.card_msg_id:
            if self.bot.tg.edit_message(self.chat_id, self.card_msg_id, text, None):
                return
        mid = self.bot.tg.send_message(self.chat_id, text, None)
        if mid:
            self.card_msg_id = mid

    def render_welcome(self) -> tuple[str, dict[str, Any]]:
        name = ui.esc(self.tg_name or "bạn")
        uname = f"@{ui.esc(self.tg_username)}" if self.tg_username else "<i>Chưa đặt</i>"
        vip = " · 👑 <b>ADMIN</b>" if self.is_admin else " · 🆓 <b>FREE</b>"
        text = (
            "🌞 <b>SPIDERMAN AUTO CƯỢC SUNWIN</b>\n"
            "⚡️ <i>TỰ DỰ ĐOÁN - TỰ CHỌN CỬA - ĐI VỐN THÔNG MINH</i>\n\n"
            f"👤 <b>Xin chào, {name}!</b>{vip}\n"
            f"🆔 <i>ID</i> · <code>{self.tg_id}</code>\n"
            f"🔒 <i>Nick</i> · {uname}\n\n"
            "<blockquote>"
            "Chỉ có chế độ <b>Auto Cược tự động</b>: bot tự đọc cầu, tự chọn <b>TÀI</b> hoặc <b>XỈU</b> "
            "và tự quản lý vốn theo chế độ bạn cài."
            "</blockquote>\n"
            "<i>Hỗ trợ:</i> <b>@saiginh200</b>"
        )
        rows = [
            [ui.btn("🔐 ĐĂNG NHẬP", "sw:login", style=ui.BLUE), ui.btn("📖 HDSD", "sw:help", style=ui.GREEN)],
        ]
        if config.LC79_BOT_USERNAME:
            rows.append([ui.btn("⭐️ spiderman auto cược Lc79", url=f"https://t.me/{config.LC79_BOT_USERNAME}", style=ui.BLUE)])
        return text, ui.markup(rows)

    def render_home(self) -> tuple[str, dict[str, Any]]:
        if not self.logged_in:
            return self.render_welcome()
        name = ui.esc(self.display_name or self.username or self.tg_name)
        uname = f"@{ui.esc(self.tg_username)}" if self.tg_username else f"<code>{ui.esc(self.username)}</code>"
        vip = " · 👑 <b>ADMIN</b>" if self.is_admin else " · 🆓 <b>FREE</b>"
        m_info = config.PLAY_MODES.get(self.play_mode, config.PLAY_MODES["ai"])
        ws_tag = "🟢 Kết nối" if self.ws_connected else "🟡 Đang nối..."
        auto_tag = "🟢 ĐANG CHẠY" if self.auto else "⚪ ĐANG DỪNG"
        sl_txt = f"-{ui.fmt(self.stop_loss)}đ" if self.stop_loss > 0 else "Tắt"
        tp_txt = f"+{ui.fmt(self.stop_win)}đ" if self.stop_win > 0 else "Tắt"
        base_line = "Tự động theo số dư" if self.play_mode == "ai" else f"<code>{ui.fmt(self.base_bet)}đ</code>"
        wl = f"{self.total_win}W-{self.total_lose}L"
        acc = f"{self.engine.accuracy():.1f}%" if self.engine.perf else "—"
        text = (
            "🌞 <b>SPIDERMAN AUTO CƯỢC SUNWIN</b>\n"
            "⚡️ <i>TỰ DỰ ĐOÁN - TỰ CHỌN CỬA - ĐI VỐN THÔNG MINH</i>\n\n"
            f"👤 <b>Xin chào, {name}!</b>{vip}\n"
            f"🆔 <i>ID</i> · <code>{self.tg_id}</code>\n"
            f"🔒 <i>Nick</i> · {uname}\n"
            f"💰 <b><code>{ui.fmt(self.balance)}đ</code></b>  <i>({ui.signed(self.pnl())})</i>\n\n"
            f"<b>Auto</b> · {auto_tag}  |  {ws_tag}\n"
            f"<b>Chế độ</b> · {m_info['label']} ({base_line})\n"
            f"<b>Dừng lỗ / Chốt lãi</b> · {sl_txt} / {tp_txt}\n"
            f"<b>Thống kê</b> · <b>{wl}</b>  •  Độ chuẩn: <b>{acc}</b>\n\n"
            "<i>/auto bật  |  /stop dừng  |  /stats xem nhanh</i>"
        )
        rows = [
            [
                ui.btn("⏹ DỪNG AUTO", "sw:stop", style=ui.RED) if self.auto else ui.btn("▶️ BẬT AUTO", "sw:start", style=ui.GREEN),
                ui.btn("🔄 LÀM MỚI", "sw:home", style=ui.BLUE),
            ],
            [
                ui.btn("🤖 Thông minh theo cầu AI(khuyên dùng)" + (" ✓" if self.play_mode == "ai" else ""), "sw:mode:ai", style=ui.GREEN if self.play_mode == "ai" else None),
            ],
            [
                ui.btn("⚖️ Đánh đều" + (" ✓" if self.play_mode == "flat" else ""), "sw:mode:flat", style=ui.BLUE if self.play_mode == "flat" else None),
            ],
            [
                ui.btn("💵 Cược gốc", "sw:set_base"),
                ui.btn("🛑 Dừng lỗ / Chốt lãi", "sw:set_risk"),
            ],
            [
                ui.btn("📊 Thống kê", "sw:stats"),
                ui.btn("🚪 Thoát", "sw:logout", style=ui.RED),
            ],
        ]
        if config.LC79_BOT_USERNAME:
            rows.append([ui.btn("⭐️ spiderman auto cược Lc79", url=f"https://t.me/{config.LC79_BOT_USERNAME}", style=ui.BLUE)])
        return text, ui.markup(rows)

    def render_stats(self) -> tuple[str, dict[str, Any]]:
        total = self.total_win + self.total_lose
        wr = (self.total_win / total * 100.0) if total else 0.0
        road = ui.road_strip(self.engine.recent_road(15), 15)
        text = (
            "📊 <b>THỐNG KÊ SPIDERMAN AUTO CƯỢC SUNWIN</b>\n\n"
            f"Số dư: <code>{ui.fmt(self.balance)}đ</code>\n"
            f"Lãi/Lỗ: <b>{ui.signed(self.pnl())}</b>\n"
            f"Thắng/Thua: <b>{self.total_win}W - {self.total_lose}L</b> ({wr:.1f}%)\n"
            f"Chuỗi: Thắng {self.win_streak} • Thua {self.lose_streak}\n"
            f"Cầu gần nhất: {road}"
        )
        kb = ui.markup([
            [ui.btn("🧹 Reset thống kê", "sw:reset_stats"), ui.btn("⬅️ Về Menu", "sw:home", style=ui.BLUE)],
        ])
        return text, kb


class SunwinBotApp:
    def __init__(self, token: str, peer_bot: Any = None, utils: Any = None) -> None:
        self.tg = SunwinTG(token)
        self.peer_bot = peer_bot
        self.utils = utils
        self.started_at = time.time()
        self.users: dict[int, SunwinUserSession] = {}
        self.lock = threading.Lock()
        self.running = True

    def _allowed(self, tg_id: int) -> bool:
        return True

    def _is_admin(self, tg_id: int) -> bool:
        return tg_id in config.ADMIN_TELEGRAM_IDS

    def collect_self_stats(self) -> dict[str, Any]:
        with self.lock:
            us = list(self.users.values())
        logged_in = auto_active = ws_conn = wins = losses = bal = pnl = 0
        for u in us:
            if u.logged_in:
                logged_in += 1
                bal += int(u.balance or 0)
                pnl += u.pnl()
            if u.auto:
                auto_active += 1
            if u.ws_connected:
                ws_conn += 1
            wins += int(u.total_win or 0)
            losses += int(u.total_lose or 0)
        return {
            "enabled": True,
            "username": config.SUNWIN_BOT_USERNAME,
            "known_users": len(us),
            "logged_in": logged_in,
            "auto_active": auto_active,
            "ws_connected": ws_conn,
            "wins": wins,
            "losses": losses,
            "balance": bal,
            "pnl": pnl,
        }

    def collect_user_rows(self) -> list[dict[str, Any]]:
        with self.lock:
            us = list(self.users.values())
        return [
            {
                "bot": "SW",
                "tg_id": u.tg_id,
                "tg_name": u.tg_name or u.display_name or u.username or "",
                "tg_username": u.tg_username or "",
                "logged_in": u.logged_in,
                "auto": u.auto,
                "wins": u.total_win,
                "losses": u.total_lose,
                "balance": u.balance,
                "pnl": u.pnl(),
            }
            for u in us
        ]

    def stop_all_auto(self) -> int:
        cnt = 0
        with self.lock:
            us = list(self.users.values())
        for u in us:
            if u.auto:
                u.auto = False
                cnt += 1
        return cnt

    def collect_admin_stats(self) -> dict[str, Any]:
        lc = self.peer_bot.collect_self_stats() if self.peer_bot else {"enabled": False}
        return {
            "uptime_sec": int(time.time() - self.started_at),
            "lc79": lc,
            "sunwin": self.collect_self_stats(),
        }

    def collect_all_user_rows(self) -> list[dict[str, Any]]:
        rows = self.collect_user_rows()
        if self.peer_bot:
            rows.extend(self.peer_bot.collect_user_rows())
        rows.sort(key=lambda r: (not r.get("auto"), not r.get("logged_in"), -(r.get("wins") or 0)))
        return rows

    def _get_user(self, tg_id: int, chat_id: int, from_user: dict[str, Any] | None = None) -> SunwinUserSession:
        with self.lock:
            u = self.users.get(tg_id)
            if u is None:
                u = SunwinUserSession(self, tg_id, chat_id)
                self.users[tg_id] = u
        u.chat_id = chat_id
        if from_user:
            fn = str(from_user.get("first_name") or "").strip()
            ln = str(from_user.get("last_name") or "").strip()
            u.tg_name = f"{fn} {ln}".strip() or str(from_user.get("username") or "bạn")
            u.tg_username = str(from_user.get("username") or "").strip().lstrip("@")
        return u

    def _prompt_login(self, u: SunwinUserSession) -> None:
        u.input_state = "login"
        self.tg.send_message(
            u.chat_id,
            "🔐 <b>ĐĂNG NHẬP SUNWIN</b>\nNhập theo định dạng: <code>taikhoan matkhau</code>\n<i>(Bot sẽ tự xoá tin nhắn chứa mật khẩu ngay sau khi đọc)</i>",
            ui.markup([[ui.btn("✖ Hủy", "sw:cancel", style=ui.RED)]]),
        )

    def handle_message(self, msg: dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        if chat.get("type") != "private":
            return
        from_user = msg.get("from") or {}
        tg_id = int(from_user.get("id") or 0)
        chat_id = int(chat.get("id") or tg_id)
        if not tg_id or not self._allowed(tg_id):
            self.tg.send_message(chat_id, "⛔ Bạn chưa được cấp quyền dùng bot này.")
            return
        u = self._get_user(tg_id, chat_id, from_user)
        text = str(msg.get("text") or "").strip()
        if not text:
            return

        if text.startswith("/"):
            cmd = text.split()[0].split("@")[0].lower()
            u.input_state = None
            if cmd == "/start":
                t, kb = u.render_home()
                self.tg.send_message(chat_id, t, kb)
            elif cmd == "/login":
                self._prompt_login(u)
            elif cmd == "/auto":
                if not u.logged_in:
                    self._prompt_login(u)
                    return
                u.auto = True
                if not u.ws_connected:
                    u.start_ws()
                u._maybe_place_auto_bet()
                t, kb = u.render_home()
                self.tg.send_message(chat_id, t, kb)
            elif cmd == "/stop":
                u.auto = False
                t, kb = u.render_home()
                self.tg.send_message(chat_id, t, kb)
            elif cmd == "/stats":
                t, kb = u.render_stats()
                self.tg.send_message(chat_id, t, kb)

            elif cmd == "/help":
                self.tg.send_message(
                    chat_id,
                    "📖 <b>HDSD SPIDERMAN AUTO CƯỢC SUNWIN</b>\n"
                    "• <code>/login</code> — Đăng nhập tài khoản Sunwin\n"
                    "• <code>/auto</code> — Bật tự động dự đoán & đặt cược\n"
                    "• <code>/stop</code> — Dừng ngay\n"
                    "• <code>/stats</code> — Xem lãi/lỗ & cầu\n\n"
                    "<i>Bot chỉ tự phân tích cầu và chọn cửa TÀI/XỈU hoàn toàn tự động (không đặt tay).</i>",
                )
            return

        if False:
            self.utils.handle_input(
                tg_id, text,
                send_fn=self.tg.send_message,
                delete_msg_fn=self.tg.delete_message,
                msg_id=msg.get("message_id"),
                prefix="swut",
            )
            return
        state = u.input_state
        if state == "login":
            mid = msg.get("message_id")
            if mid:
                self.tg.delete_message(chat_id, int(mid))
            parts = text.split(maxsplit=1)
            if len(parts) < 2:
                self.tg.send_message(chat_id, "⚠️ Nhập đúng: <code>taikhoan matkhau</code>")
                return
            u.input_state = None
            uname, pwd = parts[0].strip(), parts[1].strip()
            self.tg.send_message(chat_id, "⏳ Đang đăng nhập Sunwin...")
            try:
                data = sunwin_login(uname, pwd)
            except Exception as exc:
                self.tg.send_message(chat_id, f"❌ {ui.esc(exc)}")
                return
            with u.lock:
                u.logged_in = True
                u.username = uname
                u.ws_token = str(data["wsToken"])
                u.info = str(data["info"])
                u.signature = str(data["signature"])
                u.reset_stats()
            u.start_ws()
            t, kb = u.render_home()
            self.tg.send_message(chat_id, "✅ Đăng nhập thành công!\n\n" + t, kb)
            return

        if state == "set_base":
            amt = _parse_money(text)
            if amt < 1_000:
                self.tg.send_message(chat_id, "⚠️ Cược gốc tối thiểu <code>1.000đ</code>. Ví dụ: <code>10k</code>")
                return
            u.input_state = None
            u.base_bet = amt
            t, kb = u.render_home()
            self.tg.send_message(chat_id, f"✅ Đã đặt cược gốc: <code>{ui.fmt(amt)}đ</code>\n\n" + t, kb)
            return

        if state == "set_risk":
            parts = text.split()
            if len(parts) == 1 and parts[0] == "0":
                u.stop_loss = 0
                u.stop_win = 0
            elif len(parts) >= 2:
                sl = _parse_money(parts[0])
                tp = _parse_money(parts[1])
                if sl < 0 or tp < 0:
                    self.tg.send_message(chat_id, "⚠️ Ví dụ đúng: <code>200k 500k</code> (hoặc <code>0</code> để tắt)")
                    return
                u.stop_loss = sl
                u.stop_win = tp
            else:
                self.tg.send_message(chat_id, "⚠️ Nhập: <code>Dừng_lỗ Chốt_lãi</code> (ví dụ <code>200k 500k</code>)")
                return
            u.input_state = None
            t, kb = u.render_home()
            self.tg.send_message(chat_id, "✅ Đã cập nhật Dừng lỗ / Chốt lãi!\n\n" + t, kb)
            return

    def handle_callback(self, cb: dict[str, Any]) -> None:
        cb_id = str(cb.get("id") or "")
        from_user = cb.get("from") or {}
        tg_id = int(from_user.get("id") or 0)
        msg = cb.get("message") or {}
        chat_id = int((msg.get("chat") or {}).get("id") or tg_id)
        edit_id = msg.get("message_id")
        data = str(cb.get("data") or "")
        if not tg_id or not self._allowed(tg_id):
            self.tg.answer_callback(cb_id, "Không có quyền", show_alert=True)
            return
        u = self._get_user(tg_id, chat_id, from_user)

        if False and data.startswith("swut:"):
            if not self.utils:
                self.tg.answer_callback(cb_id, "Tiện ích chưa sẵn sàng", show_alert=True)
                return
            self.utils.handle_callback(data.split(":", 1)[1], tg_id, chat_id, edit_id, cb_id, self.tg, prefix="swut")
            return
        if False and data.startswith("sw:admin:"):
            if not self._is_admin(tg_id):
                self.tg.answer_callback(cb_id, "Chỉ dành cho Admin", show_alert=True)
                return
            act = data.split(":", 2)[2]
            if act == "stop_all":
                c1 = self.stop_all_auto()
                c2 = self.peer_bot.stop_all_auto() if self.peer_bot else 0
                self.tg.answer_callback(cb_id, f"Đã dừng {c1 + c2} phiên auto")
                t, kb = ui.render_admin_panel(self.collect_admin_stats(), is_sunwin=True)
            elif act == "users":
                self.tg.answer_callback(cb_id)
                t, kb = ui.render_admin_users(self.collect_all_user_rows(), is_sunwin=True)
            else:
                self.tg.answer_callback(cb_id, "Đã cập nhật")
                t, kb = ui.render_admin_panel(self.collect_admin_stats(), is_sunwin=True)
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return
        if data == "sw:login":
            self.tg.answer_callback(cb_id)
            self._prompt_login(u)
            return
        if data == "sw:cancel":
            u.input_state = None
            self.tg.answer_callback(cb_id, "Đã hủy")
            t, kb = u.render_home()
            self.tg.send_message(chat_id, t, kb)
            return
        if data == "sw:help":
            self.tg.answer_callback(cb_id)
            self.tg.send_message(
                chat_id,
                "📖 <b>HDSD SPIDERMAN AUTO CƯỢC SUNWIN</b>\n"
                "• Chọn chế độ vốn: <b>AI</b> / <b>Cược đều</b>\n"
                "• Cài <b>Dừng lỗ / Chốt lãi</b> để bảo vệ vốn\n"
                "• Bấm <b>BẬT AUTO</b> — bot tự dự đoán cầu và chọn cửa TÀI/XỈU mỗi phiên.",
            )
            return
        if data == "sw:home":
            self.tg.answer_callback(cb_id)
            t, kb = u.render_home()
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return
        if data == "sw:stats":
            self.tg.answer_callback(cb_id)
            t, kb = u.render_stats()
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            else:
                self.tg.send_message(chat_id, t, kb)
            return
        if data == "sw:reset_stats":
            u.reset_stats()
            self.tg.answer_callback(cb_id, "Đã reset thống kê")
            t, kb = u.render_stats()
            if edit_id:
                self.tg.edit_message(chat_id, edit_id, t, kb)
            return
        if not u.logged_in:
            self.tg.answer_callback(cb_id, "Chưa đăng nhập Sunwin", show_alert=True)
            return
        if data == "sw:start":
            u.auto = True
            if not u.ws_connected:
                u.start_ws()
            u._maybe_place_auto_bet()
            self.tg.answer_callback(cb_id, "Đã BẬT Auto Cược Sunwin")
        elif data == "sw:stop":
            with u.lock:
                u.auto = False
                u.active_bet = None
            u._update_live_card(force=True)
            self.tg.answer_callback(cb_id, "Đã DỪNG Auto Cược SunWin!", show_alert=False)
        elif data.startswith("sw:mode:"):
            mode = config.normalize_play_mode(data.split(":", 2)[2])
            u.play_mode = mode
            self.tg.answer_callback(cb_id, f"Chế độ: {config.PLAY_MODES[mode]['short']}")
        elif data == "sw:set_base":
            u.input_state = "set_base"
            self.tg.answer_callback(cb_id)
            self.tg.send_message(
                chat_id,
                "💵 <b>CÀI CƯỢC GỐC</b>\nNhập số tiền (VD: <code>5k</code>, <code>20k</code>, <code>50k</code>):",
                ui.markup([[ui.btn("✖ Hủy", "sw:cancel", style=ui.RED)]]),
            )
            return
        elif data == "sw:set_risk":
            u.input_state = "set_risk"
            self.tg.answer_callback(cb_id)
            self.tg.send_message(
                chat_id,
                "🛑 <b>CÀI DỪNG LỖ / CHỐT LÃI</b>\nNhập: <code>Dừng_lỗ Chốt_lãi</code>\nVí dụ: <code>200k 500k</code> (nhập <code>0</code> để tắt).",
                ui.markup([[ui.btn("✖ Hủy", "sw:cancel", style=ui.RED)]]),
            )
            return
        elif data == "sw:logout":
            u.auto = False
            u.stop_ws()
            with u.lock:
                u.logged_in = False
                u.username = ""
                u.display_name = ""
                u.ws_token = ""
                u.info = ""
                u.signature = ""
                u.card_msg_id = None
            self.tg.answer_callback(cb_id, "Đã đăng xuất Sunwin")

        t, kb = u.render_home()
        if edit_id:
            self.tg.edit_message(chat_id, edit_id, t, kb)
        else:
            self.tg.send_message(chat_id, t, kb)

    def _maybe_send_logo(self, u: SunwinUserSession, *, force: bool = False, caption: str = "") -> None:
        return
        now = time.time()
        with u.lock:
            if not force and u.last_logo_sent > 0 and (now - u.last_logo_sent) < config.WELCOME_REPEAT_INTERVAL:
                return
            u.last_logo_sent = now
        cap = caption or "🌞 <b>SPIDERMAN AUTO CƯỢC SUNWIN</b>\n⚡️ <i>TỰ DỰ ĐOÁN - TỰ CHỌN CỬA - ĐI VỐN THÔNG MINH</i>"
        threading.Thread(
            target=self.tg.send_anim_file,
            args=(u.chat_id, "sunwin_anim.mp4", cap),
            daemon=True,
        ).start()

    def _logo_repeat_loop(self) -> None:
        while self.running:
            try:
                now = time.time()
                with self.lock:
                    us = list(self.users.values())
                for u in us:
                    if u.last_logo_sent > 0 and (now - u.last_logo_sent) >= config.WELCOME_REPEAT_INTERVAL:
                        self._maybe_send_logo(u, force=True, caption="🌞 <b>SPIDERMAN AUTO CƯỢC SUNWIN</b>\n⚡️ <i>Chúc anh em phiên mới xanh rực!</i>")
            except Exception:
                pass
            time.sleep(60)

    def run(self) -> None:
        if not config.SUNWIN_BOT_USERNAME:
            me = self.tg.get_me()
            if me and me.get("username"):
                config.SUNWIN_BOT_USERNAME = str(me["username"]).strip().lstrip("@")
                log.info("Auto-detected Sunwin bot username: @%s", config.SUNWIN_BOT_USERNAME)
        self.tg.set_commands()
        log.info("spiderman auto cược SunWin đã khởi động...")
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
                    log.exception("Sunwin update error: %s", exc)

    def shutdown(self) -> None:
        self.running = False
        for u in list(self.users.values()):
            u.stop_ws()
