from __future__ import annotations
import time

import hashlib
import random
from collections import deque
from typing import Any

import config

TAI, XIU = config.TAI, config.XIU
CHAN, LE = config.XD_CHAN, config.XD_LE


def sid_sort_key(value: Any) -> tuple[int, Any]:
    text = str(value)
    try:
        return (0, int(text))
    except (TypeError, ValueError):
        return (1, text)


def verify_md5_pair(md5_before: str, md5_raw: str) -> tuple[str, bool | None]:
    before = str(md5_before or "").strip().lower()
    raw = str(md5_raw or "").strip()
    if not raw:
        return "", None
    recomputed = hashlib.md5(raw.encode("utf-8")).hexdigest().lower()
    if not before:
        return recomputed, None
    return recomputed, (recomputed == before)


def parse_md5_raw_session(md5_raw: str) -> str:
    raw = str(md5_raw or "").strip()
    return raw.split(":", 1)[0].strip() if ":" in raw else ""


def signal_strength(p_side: float) -> tuple[str, str]:
    p = float(p_side or 0.5)
    if p >= 0.62:
        return "Mạnh", "▰▰▰▰▰"
    if p >= 0.57:
        return "Khá", "▰▰▰▰▱"
    if p >= 0.53:
        return "Vừa", "▰▰▰▱▱"
    return "Nhẹ", "▰▰▱▱▱"


def _round_k(amount: float) -> int:
    return max(1000, int(round(amount / 1000.0)) * 1000)


def resolve_ai_bounds(
    balance: int,
    base_bet: int,
    ai_min_bet: int = 0,
    ai_max_bet: int = 0,
    *,
    is_xocdia: bool = False,
) -> tuple[int, int]:
    floor_min = 2000 if is_xocdia else 1000
    base = max(floor_min, int(base_bet or (2000 if is_xocdia else 5000)))
    if ai_min_bet > 0:
        low = max(floor_min, int(ai_min_bet))
    else:
        low = floor_min if is_xocdia else max(1000, _round_k(base * 0.40))

    max_avail = max(1000, (balance // 1000) * 1000) if balance > 0 else 0
    if ai_max_bet > 0:
        high = max(low, int(ai_max_bet))
    else:
        auto_hi = _round_k(max(base * 4.0, low * 3.5))
        if balance <= 0:
            bal_cap = auto_hi
        elif balance <= 100_000:
            bal_cap = _round_k(balance * 0.14)
        elif balance <= 500_000:
            bal_cap = _round_k(balance * 0.10)
        else:
            bal_cap = _round_k(balance * 0.07)
        high = max(low, min(auto_hi, max(base, bal_cap)))
        if max_avail >= low + 2000:
            high = max(high, min(max_avail, low + 2000))

    if max_avail > 0:
        low = min(low, max_avail)
        high = min(high, max(low, max_avail))
    return low, high


def calc_ai_bet(
    *,
    balance: int,
    base_bet: int,
    p_side: float,
    win_streak: int = 0,
    lose_streak: int = 0,
    play_mode: str = "ai",
    ai_min_bet: int = 0,
    ai_max_bet: int = 0,
    round_idx: int = 0,
    last_bet: int = 0,
    recent_bets: list[int] | tuple[int, ...] | None = None,
    pnl: int = 0,
    stop_win: int = 0,
    stop_loss: int = 0,
    is_xocdia: bool = False,
    rng: random.Random | None = None,
) -> int:
    floor_min = 2000 if is_xocdia else 1000
    base = max(floor_min, int(base_bet or (2000 if is_xocdia else 5000)))
    mode = config.normalize_play_mode(play_mode)
    if mode == "flat":
        return base
    if mode == "turbo":
        mult = 1.6
        if win_streak >= 2:
            mult = 2.4
        elif lose_streak >= 1:
            mult = 2.0 if lose_streak == 1 else 2.6
        elif float(p_side or 0.5) >= 0.58:
            mult = 2.0
        turbo_amt = _round_k(base * mult)
        if balance > 0:
            max_avail = (balance // 1000) * 1000
            cap = max(base, _round_k(balance * 0.35))
            turbo_amt = min(turbo_amt, cap, max_avail if max_avail >= floor_min else turbo_amt)
        return max(floor_min, turbo_amt)

    ai_auto_base = max(floor_min, _round_k(balance * 0.035)) if balance > 0 else (2000 if is_xocdia else 5000)
    low, high = resolve_ai_bounds(balance, ai_auto_base, 0, 0, is_xocdia=is_xocdia)
    if high <= low:
        return low

    p = max(0.50, min(0.72, float(p_side or 0.52)))
    conf_score = (p - 0.50) / 0.18

    wave_pattern = (0.12, 0.36, 0.64, 0.24, 0.72, 0.34, 0.54, 0.18, 0.46, 0.68, 0.28, 0.40)
    wave = wave_pattern[abs(int(round_idx)) % len(wave_pattern)]

    if win_streak >= 3:
        streak_adj = -0.22
    elif win_streak == 2:
        streak_adj = 0.22
    elif win_streak == 1:
        streak_adj = 0.10
    elif lose_streak >= 3:
        streak_adj = -0.42
    elif lose_streak == 2:
        streak_adj = -0.24
    elif lose_streak == 1:
        streak_adj = 0.12 if p >= 0.55 else -0.10
    else:
        streak_adj = 0.0

    r = rng or random
    jitter = r.uniform(-0.18, 0.18)

    pnl_adj = 0.0
    if stop_win > 0:
        progress = pnl / float(stop_win)
        if progress >= 0.65:
            pnl_adj -= 0.32
        elif 0.15 <= progress < 0.65 and p >= 0.54:
            pnl_adj += 0.25
    if stop_loss > 0 and pnl < 0:
        loss_ratio = abs(pnl) / float(stop_loss)
        if loss_ratio >= 0.75:
            pnl_adj -= 0.35
        elif 0.25 <= loss_ratio < 0.65 and p >= 0.55 and lose_streak <= 2:
            pnl_adj += 0.20

    score = 0.38 * wave + 0.36 * conf_score + streak_adj + pnl_adj + jitter
    if win_streak <= 1 and lose_streak <= 1 and p < 0.57 and abs(int(round_idx)) % 4 == 3:
        score = 0.55 * score + 0.45 * 0.46
    score = max(0.0, min(1.0, score))

    max_avail = (balance // 1000) * 1000 if balance > 0 else high
    eff_high = min(high, max_avail) if max_avail >= low else high
    amt = max(low, min(eff_high, _round_k(low + (eff_high - low) * score)))

    history = [int(x) for x in (recent_bets or []) if int(x) > 0]
    prev = int(last_bet or (history[-1] if history else 0))
    if prev and prev not in history:
        history.append(prev)
    recent_set = set(history[-2:])

    candidates = list(range(low, eff_high + 1, 1000))
    if len(candidates) >= 2:
        if amt == prev or (len(candidates) >= 3 and amt in recent_set):
            fresh = [c for c in candidates if c != prev and c not in recent_set]
            if not fresh:
                fresh = [c for c in candidates if c != prev]
            if fresh:
                target = low + (eff_high - low) * score
                amt = min(fresh, key=lambda c: (abs(c - target), -c if score >= 0.5 else c))

    if max_avail >= 1000:
        amt = min(amt, max_avail)
    return max(1000, min(high, max(low, amt)))


class TxQuantEngine:
    VERSION = "TX-QUANT 5.0"
    MAX_MODEL_HISTORY = 600

    def __init__(self) -> None:
        self.recs: dict[Any, tuple[str, int | None, list[int]]] = {}
        self.perf: deque[tuple[str, str, float]] = deque(maxlen=150)
        self.last_info: dict[str, Any] = {}
        self._last_subs: dict[str, float] = {}
        self._sub_scores: dict[str, float] = {
            "bayes": 0.50,
            "markov": 0.50,
            "sum": 0.50,
            "bridge": 0.50,
            "decay": 0.50,
        }

    def ingest(self, records: list[dict[str, Any]]) -> int:
        added = 0
        for rec in records or []:
            sid = rec.get("session")
            res = rec.get("result")
            if sid is None or res not in (TAI, XIU):
                continue
            dice = rec.get("dice") or []
            total = rec.get("total")
            if total is None and len(dice) == 3:
                total = sum(dice)
            prev = self.recs.get(sid)
            if prev is None:
                self.recs[sid] = (res, total, list(dice))
                added += 1
            elif (not prev[2] and dice) or (prev[1] is None and total is not None):
                self.recs[sid] = (res, total, list(dice))
        if added:
            ordered = sorted(self.recs.items(), key=lambda kv: sid_sort_key(kv[0]))[-config.MAX_HISTORY :]
            self.recs = dict(ordered)
        return added

    def _ordered_rows(self) -> list[tuple[str, int | None, list[int]]]:
        return [kv[1] for kv in sorted(self.recs.items(), key=lambda kv: sid_sort_key(kv[0]))]

    def results(self) -> list[str]:
        return [r[0] for r in self._ordered_rows()]

    def recent_road(self, count: int = 10) -> list[str]:
        return self.results()[-count:]

    @staticmethod
    def _clip(value: float, low: float = 0.25, high: float = 0.75) -> float:
        return max(low, min(high, float(value)))

    @staticmethod
    def _streak(seq: list[str]) -> tuple[int, str | None]:
        if not seq:
            return 0, None
        last = seq[-1]
        n = 1
        for val in reversed(seq[:-1]):
            if val != last:
                break
            n += 1
        return n, last

    @staticmethod
    def _bayes(seq: list[str]) -> float:
        long_w = seq[-400:]
        short_w = seq[-40:]
        p_long = (sum(1 for x in long_w if x == TAI) + 2.0) / (len(long_w) + 4.0)
        p_short = (sum(1 for x in short_w if x == TAI) + 2.0) / (len(short_w) + 4.0)
        return TxQuantEngine._clip(0.55 * p_long + 0.45 * p_short, 0.30, 0.70)

    @staticmethod
    def _markov_multi(seq: list[str]) -> tuple[float, int]:
        win = seq[-500:]
        if len(win) < 5:
            return 0.5, 0
        preds: list[tuple[float, float]] = []
        total_n = 0
        for k, base_w, prior_s in ((1, 0.34, 10.0), (2, 0.40, 14.0), (3, 0.26, 18.0)):
            if len(win) <= k:
                continue
            key = tuple(win[-k:])
            samples = tai_next = 0
            for i in range(k, len(win)):
                if tuple(win[i - k : i]) == key:
                    samples += 1
                    if win[i] == TAI:
                        tai_next += 1
            total_n += samples
            if samples == 0:
                continue
            posterior = (tai_next + 1.5) / (samples + 3.0)
            rel = samples / (samples + prior_s)
            preds.append((base_w * rel, 0.5 + (posterior - 0.5) * rel))
        if not preds:
            return 0.5, 0
        w_sum = sum(w for w, _ in preds)
        p = sum(w * val for w, val in preds) / w_sum if w_sum > 0 else 0.5
        return TxQuantEngine._clip(p, 0.25, 0.75), total_n

    @staticmethod
    def _sum_signal(seq: list[str], totals: list[int | None]) -> float:
        valid = [t for t in totals[-32:] if isinstance(t, (int, float)) and 3 <= t <= 18]
        short = seq[-12:]
        p_s = (sum(1 for x in short if x == TAI) + 1.5) / (len(short) + 3.0)
        p = 0.5 + (p_s - 0.5) * 0.45
        if len(valid) >= 8:
            ewma = float(valid[0])
            for v in valid[1:]:
                ewma = 0.25 * float(v) + 0.75 * ewma
            z = (ewma - 10.5) / 2.2
            if abs(z) >= 0.7:
                p -= max(-0.08, min(0.08, z * 0.045))
        streak, last = TxQuantEngine._streak(seq)
        if streak >= 6:
            p -= (1.0 if last == TAI else -1.0) * min(0.11, (streak - 5) * 0.02)
        return TxQuantEngine._clip(p, 0.30, 0.70)

    @staticmethod
    def _bridge_signal(seq: list[str]) -> tuple[float, str]:
        if len(seq) < 4:
            return 0.5, "cầu ngắn"
        tail4 = seq[-4:]
        tail3 = seq[-3:]
        streak, last = TxQuantEngine._streak(seq)
        if streak >= 4:
            name = f"bệt {'TÀI' if last == TAI else 'XỈU'} x{streak}"
        elif tail4[0] != tail4[1] and tail4[1] != tail4[2] and tail4[2] != tail4[3]:
            name = "đảo 1-1"
        elif tail4[0] == tail4[1] and tail4[2] == tail4[3] and tail4[0] != tail4[2]:
            name = "cầu 2-2"
        elif tail3[0] == tail3[2] and tail3[0] != tail3[1]:
            name = "nhịp 1-2-1"
        else:
            name = "cầu thường"

        win = seq[-400:]
        if len(win) < 8:
            return 0.5, name
        pat = tuple(win[-4:])
        samples = tai_next = 0
        for i in range(4, len(win)):
            if tuple(win[i - 4 : i]) == pat:
                samples += 1
                if win[i] == TAI:
                    tai_next += 1
        if samples == 0:
            return 0.5, name
        post = (tai_next + 1.5) / (samples + 3.0)
        rel = samples / (samples + 12.0)
        return TxQuantEngine._clip(0.5 + (post - 0.5) * rel, 0.28, 0.72), name

    @staticmethod
    def _pattern_decay(seq: list[str]) -> float:
        win = seq[-400:]
        n = len(win)
        if n < 10:
            return 0.5
        tai_w = 1.5
        tot_w = 3.0
        for k, kw in ((2, 0.8), (3, 1.3), (4, 1.8)):
            if n <= k + 1:
                continue
            pat = tuple(win[-k:])
            for i in range(k, n):
                if tuple(win[i - k : i]) == pat:
                    age = n - 1 - i
                    decay = 0.985 ** age
                    w = kw * decay
                    tot_w += w
                    if win[i] == TAI:
                        tai_w += w
        return TxQuantEngine._clip(tai_w / tot_w, 0.26, 0.74)

    def predict(self, play_mode: str = config.DEFAULT_PLAY_MODE) -> dict[str, Any]:
        rows = self._ordered_rows()
        seq = [r[0] for r in rows][-self.MAX_MODEL_HISTORY :]
        tots = [r[1] for r in rows][-self.MAX_MODEL_HISTORY :]
        n = len(seq)

        if n == 0:
            res = {"side": TAI, "p": 0.51, "p_tai": 0.51, "bridge": "khởi tạo", "signal": True, "n": 0, "edge": 0.01}
            self.last_info = res
            return res

        if n < 5:
            side = XIU if seq[-1] == TAI else TAI
            res = {"side": side, "p": 0.52, "p_tai": 0.52 if side == TAI else 0.48, "bridge": "khởi tạo", "signal": True, "n": n, "edge": 0.02}
            self.last_info = res
            return res

        p_bayes = self._bayes(seq)
        p_markov, markov_n = self._markov_multi(seq)
        p_sum = self._sum_signal(seq, tots)
        p_bridge, bridge_name = self._bridge_signal(seq)
        p_decay = self._pattern_decay(seq)

        subs = {
            "bayes": p_bayes,
            "markov": p_markov,
            "sum": p_sum,
            "bridge": p_bridge,
            "decay": p_decay,
        }
        self._last_subs = subs

        mode = config.normalize_play_mode(play_mode)
        base_w = {
            "bayes": 0.16 if mode == "turbo" else 0.18,
            "markov": 0.30 if (markov_n >= 40 and abs(p_markov - 0.5) >= 0.06) else 0.24,
            "sum": 0.14 if mode == "turbo" else 0.16,
            "bridge": 0.20,
            "decay": 0.22,
        }
        # Adaptive weighting tilted by each sub-model's recent EWMA hit rate
        eff_w: dict[str, float] = {}
        for k, bw in base_w.items():
            sc = max(0.35, min(0.75, float(self._sub_scores.get(k, 0.50))))
            tilt = 1.0 + (sc - 0.50) * 2.2
            eff_w[k] = max(0.06, bw * tilt)

        w_tot = sum(eff_w.values())
        p_tai = sum(eff_w[k] * subs[k] for k in eff_w) / w_tot

        # Sharpness boost when multiple models strongly agree
        agree_tai = sum(1 for v in subs.values() if v >= 0.525)
        agree_xiu = sum(1 for v in subs.values() if v <= 0.475)
        if agree_tai >= 4 and p_tai > 0.5:
            p_tai = min(0.74, p_tai + 0.025)
        elif agree_xiu >= 4 and p_tai < 0.5:
            p_tai = max(0.26, p_tai - 0.025)

        p_tai = self._clip(p_tai, 0.26, 0.74)
        if abs(p_tai - 0.5) < 0.004:
            side = XIU if seq[-1] == TAI else TAI
            p_tai = 0.506 if side == TAI else 0.494
        else:
            side = TAI if p_tai >= 0.5 else XIU

        p_side = p_tai if side == TAI else (1.0 - p_tai)
        res = {
            "side": side,
            "p": round(p_side, 4),
            "p_tai": round(p_tai, 4),
            "bridge": bridge_name,
            "signal": True,
            "n": n,
            "edge": round(abs(p_side - 0.5), 4),
        }
        self.last_info = res
        return res

    def record(self, pred: str | None, p_side: float, actual: str) -> None:
        if pred in (TAI, XIU) and actual in (TAI, XIU):
            self.perf.append((pred, actual, max(0.01, min(0.99, float(p_side or 0.5)))))
            if self._last_subs:
                for k, pv in self._last_subs.items():
                    s_pick = TAI if pv >= 0.5 else XIU
                    hit = 1.0 if s_pick == actual else 0.0
                    prev = float(self._sub_scores.get(k, 0.50))
                    self._sub_scores[k] = round(0.90 * prev + 0.10 * hit, 4)

    def accuracy(self) -> float:
        if not self.perf:
            return 0.0
        return sum(1 for p, a, _ in self.perf if p == a) / len(self.perf) * 100.0


class XocDiaEngine:
    MAX_HISTORY = 400

    def __init__(self) -> None:
        self.recs: dict[Any, dict[str, Any]] = {}
        self.perf: deque[tuple[str, str, float]] = deque(maxlen=150)
        self.last_info: dict[str, Any] = {}
        self._since_lot = 0
        self._since_quad = 0

    def ingest(self, records: list[dict[str, Any]]) -> int:
        added = 0
        for rec in records or []:
            sid = rec.get("session")
            res = str(rec.get("result") or "").strip().lower()
            if sid is None or res not in (CHAN, LE):
                continue
            vi = str(rec.get("vi") or "").strip().lower()
            dices = list(rec.get("dices") or [])
            if sid not in self.recs:
                self.recs[sid] = {"sid": sid, "res": res, "vi": vi, "dices": dices}
                added += 1
        if added:
            ordered = sorted(self.recs.items(), key=lambda kv: sid_sort_key(kv[0]))[-self.MAX_HISTORY :]
            self.recs = dict(ordered)
        return added

    def _ordered(self) -> list[dict[str, Any]]:
        return [kv[1] for kv in sorted(self.recs.items(), key=lambda kv: sid_sort_key(kv[0]))]

    def recent_road(self, count: int = 10) -> list[str]:
        return [r["res"] for r in self._ordered()[-count:]]

    def predict(self) -> dict[str, Any]:
        rows = self._ordered()
        seq = [r["res"] for r in rows]
        n = len(seq)
        if n == 0:
            res = {"side": CHAN, "p": 0.51, "bridge": "khởi tạo", "n": 0, "fav_odd_vi": config.XD_THREE_TRANG}
            self.last_info = res
            return res

        win_20 = seq[-20:]
        c_rate_20 = (sum(1 for x in win_20 if x == CHAN) + 2.0) / (len(win_20) + 4.0)
        p_mean_rev = 1.0 - c_rate_20

        mk_seq = seq[-80:]
        m_n = len(mk_seq)
        p_markov = 0.5
        if m_n >= 6:
            preds = []
            for k, w in ((1, 0.45), (2, 0.55)):
                key = tuple(mk_seq[-k:])
                cnt = chan_nxt = 0
                for i in range(k, m_n):
                    if tuple(mk_seq[i - k : i]) == key:
                        cnt += 1
                        if mk_seq[i] == CHAN:
                            chan_nxt += 1
                if cnt > 0:
                    post = (chan_nxt + 2.0) / (cnt + 4.0)
                    rel = cnt / (cnt + 8.0)
                    preds.append((w * rel, 0.5 + (post - 0.5) * rel))
            if preds:
                ws = sum(w for w, _ in preds)
                p_markov = sum(w * v for w, v in preds) / ws if ws > 0 else 0.5

        tail = seq[-6:]
        run_len = 1
        for i in range(len(tail) - 2, -1, -1):
            if tail[i] == tail[-1]:
                run_len += 1
            else:
                break
        if run_len >= 4:
            p_bridge = 0.36 if tail[-1] == CHAN else 0.64
            bridge_lbl = f"bẻ bệt {run_len}"
        elif run_len in (2, 3):
            p_bridge = 0.56 if tail[-1] == CHAN else 0.44
            bridge_lbl = f"theo bệt {run_len}"
        else:
            p_bridge = 0.44 if tail[-1] == CHAN else 0.56
            bridge_lbl = "đảo 1-1"

        p_chan = max(0.32, min(0.68, 0.32 * p_markov + 0.34 * p_mean_rev + 0.34 * p_bridge))
        recent_preds = [p[1] for p in list(self.perf)[-3:]] if self.perf else []
        if len(recent_preds) == 3 and len(set(recent_preds)) == 1 and abs(p_chan - 0.5) < 0.08:
            side = LE if recent_preds[0] == CHAN else CHAN
            p_chan = 0.52 if side == CHAN else 0.48
        elif abs(p_chan - 0.5) < 0.01:
            side = LE if seq[-1] == CHAN else CHAN
            p_chan = 0.51 if side == CHAN else 0.49
        else:
            side = CHAN if p_chan >= 0.5 else LE

        recent_vis = [r.get("vi", "") for r in rows[-40:]]
        c_3t = sum(1 for v in recent_vis if v == config.XD_THREE_TRANG)
        c_3d = sum(1 for v in recent_vis if v == config.XD_THREE_DO)
        fav_odd_vi = config.XD_THREE_TRANG if c_3t <= c_3d else config.XD_THREE_DO

        quad_gap = 0
        for r in reversed(rows):
            if r.get("vi") in (config.XD_FOUR_TRANG, config.XD_FOUR_DO):
                break
            quad_gap += 1
        c_4t = sum(1 for v in recent_vis if v == config.XD_FOUR_TRANG)
        c_4d = sum(1 for v in recent_vis if v == config.XD_FOUR_DO)
        fav_quad_vi = config.XD_FOUR_TRANG if c_4t <= c_4d else config.XD_FOUR_DO

        p_side = p_chan if side == CHAN else (1.0 - p_chan)
        res = {
            "side": side,
            "p": round(p_side, 4),
            "bridge": bridge_lbl,
            "fav_odd_vi": fav_odd_vi,
            "alt_odd_vi": config.XD_THREE_DO if fav_odd_vi == config.XD_THREE_TRANG else config.XD_THREE_TRANG,
            "quad_gap": quad_gap,
            "fav_quad_vi": fav_quad_vi,
            "n": n,
        }
        self.last_info = res
        return res

    def build_bet_plan(
        self,
        *,
        main_side: str,
        main_amount: int,
        p_side: float,
        balance: int,
        lot_enabled: bool = True,
        lot_quad_enabled: bool = False,
        lot_ratio: int = 20,
        round_idx: int = 0,
        pred_info: dict[str, Any] | None = None,
        rng: random.Random | None = None,
    ) -> list[dict[str, Any]]:
        r = rng or random
        info = pred_info or self.last_info or {}
        main_amt = max(2000, _round_k(main_amount))
        legs: list[dict[str, Any]] = [{"type": main_side, "amount": main_amt, "role": "main"}]
        used = main_amt

        def _can_add(amt: int) -> bool:
            return balance <= 0 or (used + amt <= balance)

        if lot_enabled:
            self._since_lot += 1
            base_prob = 0.58 if main_side == LE else 0.38
            if p_side >= 0.57:
                base_prob += 0.10
            should_lot = (self._since_lot >= 3) or (r.random() < base_prob)
            if should_lot:
                self._since_lot = 0
                ratio = max(0.08, min(0.40, float(lot_ratio or 20) / 100.0))
                per_vi = 1000 if main_amt <= 9000 else _round_k(max(1000.0, main_amt * ratio * 0.45))
                vi_1 = info.get("fav_odd_vi", config.XD_THREE_TRANG)
                vi_2 = info.get("alt_odd_vi", config.XD_THREE_DO)
                chosen_vis = (vi_1, vi_2) if main_side == LE else (vi_1,)
                for vi in chosen_vis:
                    if _can_add(per_vi):
                        legs.append({"type": vi, "amount": per_vi, "role": "lot"})
                        used += per_vi

        if lot_quad_enabled:
            self._since_quad += 1
            quad_gap = int(info.get("quad_gap") or 0)
            trigger_quad = (quad_gap >= 14 and self._since_quad >= 5) or (self._since_quad >= 8 and r.random() < 0.25)
            if trigger_quad:
                self._since_quad = 0
                quad_amt = 1000 if main_amt <= 12000 else _round_k(max(1000.0, main_amt * 0.08))
                quad_vi = info.get("fav_quad_vi", config.XD_FOUR_TRANG)
                if _can_add(quad_amt):
                    legs.append({"type": quad_vi, "amount": quad_amt, "role": "quad"})
                    used += quad_amt

        return legs

    def record(self, pred: str | None, p_side: float, actual: str) -> None:
        if pred in (CHAN, LE) and actual in (CHAN, LE):
            self.perf.append((pred, actual, max(0.01, min(0.99, float(p_side or 0.5)))))

    def accuracy(self) -> float:
        if not self.perf:
            return 0.0
        return sum(1 for p, a, _ in self.perf if p == a) / len(self.perf) * 100.0


# === Merged from ai_advisor.py ===

from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import logging
import re
import threading
from typing import Any

import requests
from requests.adapters import HTTPAdapter

_http = requests.Session()
_http.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=16))
_http.mount("http://", HTTPAdapter(pool_connections=16, pool_maxsize=16))
_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="ai-vote")

import config

ai_log = logging.getLogger("lc79.ai_advisor")

_state_lock = threading.Lock()
_model_history: dict[str, deque[bool]] = {}
_pending_votes: dict[tuple[str, str], dict[str, str]] = {}


def ai_is_enabled() -> bool:
    return bool(config.AI_API_KEY and config.AI_API_BASE and get_models())


def get_models() -> list[str]:
    raw = str(getattr(config, "AI_MODELS", "") or getattr(config, "AI_MODEL", "") or "").strip()
    return [m.strip() for m in raw.split(",") if m.strip()]


def _model_weight(model: str) -> float:
    with _state_lock:
        hist = list(_model_history.get(model) or ())
    if not hist:
        return 1.0
    acc = (sum(1 for ok in hist if ok) + 2.5) / (len(hist) + 5.0)
    return round(0.4 + (acc ** 2) * 2.4, 3)


def ai_record_outcome(table_key: str, sid: Any, actual_side: str) -> None:
    if not actual_side:
        return
    key = (str(table_key), str(sid))
    with _state_lock:
        votes = _pending_votes.pop(key, None)
        if not votes:
            return
        for model, pred_side in votes.items():
            dq = _model_history.setdefault(model, deque(maxlen=40))
            dq.append(str(pred_side) == str(actual_side))


def _extract_json(text: str) -> dict[str, Any] | None:
    s = str(text or "").strip()
    if not s:
        return None
    m = re.search(r"\{[^{}]*\}", s, flags=re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _query_one_model(
    model: str,
    system_prompt: str,
    user_prompt: str,
    valid_sides: tuple[str, ...],
    low: int,
    high: int,
    fallback_amount: int,
) -> dict[str, Any] | None:
    url = config.AI_API_BASE.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.AI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": 70,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    try:
        resp = _http.post(url, headers=headers, json=payload, timeout=config.AI_ADVISOR_TIMEOUT)
        if resp.status_code != 200:
            return None
        body = resp.json()
        choices = body.get("choices") or []
        content = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
        parsed = _extract_json(content)
        if not parsed:
            return None
        side = str(parsed.get("side") or "").strip().lower()
        if side not in valid_sides:
            return None
        try:
            amt = int(round(float(parsed.get("amount")) / 1000.0)) * 1000
        except Exception:
            amt = int(fallback_amount)
        amt = max(int(low), min(int(high), max(1000, amt)))
        return {"model": model, "side": side, "amount": amt, "weight": _model_weight(model)}
    except Exception:
        return None


def aggregate_votes(
    votes: list[dict[str, Any]],
    low: int,
    high: int,
    fallback_side: str,
    fallback_amount: int,
) -> dict[str, Any] | None:
    if not votes:
        return None
    weight_by_side: dict[str, float] = {}
    count_by_side: dict[str, int] = {}
    for v in votes:
        s = str(v["side"])
        w = float(v.get("weight") or 1.0)
        weight_by_side[s] = weight_by_side.get(s, 0.0) + w
        count_by_side[s] = count_by_side.get(s, 0) + 1

    best_side = max(
        weight_by_side.keys(),
        key=lambda s: (weight_by_side[s], count_by_side[s], 1 if s == fallback_side else 0),
    )
    winners = [v for v in votes if v["side"] == best_side]
    w_sum = sum(float(v.get("weight") or 1.0) for v in winners)
    if w_sum > 0:
        avg_amt = sum(int(v["amount"]) * float(v.get("weight") or 1.0) for v in winners) / w_sum
        amt = int(round(avg_amt / 1000.0)) * 1000
    else:
        amt = int(fallback_amount)
    amt = max(int(low), min(int(high), max(1000, amt)))
    return {
        "side": best_side,
        "amount": amt,
        "votes_for": count_by_side.get(best_side, 0),
        "votes_total": len(votes),
        "reason": f"{count_by_side.get(best_side, 0)}/{len(votes)} model chọn",
        "by_model": {str(v["model"]): str(v["side"]) for v in votes},
    }


def ai_advise_bet(
    *,
    table_key: str,
    sid: Any = None,
    recent_road: list[str],
    quant_side: str,
    quant_p: float,
    balance: int,
    low: int,
    high: int,
    fallback_amount: int,
    win_streak: int = 0,
    lose_streak: int = 0,
    pnl: int = 0,
    stop_win: int = 0,
    stop_loss: int = 0,
    prev_bet: int = 0,
) -> dict[str, Any] | None:
    if not is_enabled():
        return None

    models = get_models()
    is_xd = config.TABLES[table_key]["kind"] == "xd"
    valid_sides = (config.XD_CHAN, config.XD_LE) if is_xd else (config.TAI, config.XIU)
    short_road = "".join(
        ("C" if x == config.XD_CHAN else "L") if is_xd else ("T" if x == config.TAI else "X")
        for x in (recent_road or [])[-20:]
    )

    system_prompt = (
        "Bạn là bộ quản lý vốn an toàn cho game xác suất ngắn hạn. "
        "Chỉ trả về đúng 1 JSON nhỏ gọn dạng "
        '{"side":"...","amount":5000}. Không giải thích thêm. '
        "Ưu tiên đi vốn nhẹ, khóa lãi khi thắng >=3 hoặc sát TP, "
        "giảm mạnh khi thua >=2 hoặc sát SL, không lặp đúng mức tiền phiên trước."
    )
    user_prompt = (
        f"table={table_key} valid={list(valid_sides)} road20={short_road} "
        f"quant={quant_side} p={quant_p:.2f} bal={balance} range=[{low},{high}] "
        f"fallback={fallback_amount} prev={prev_bet} "
        f"ws={win_streak} ls={lose_streak} pnl={pnl} tp={stop_win} sl={stop_loss}"
    )

    votes: list[dict[str, Any]] = []
    futs = [
        _pool.submit(_query_one_model, m, system_prompt, user_prompt, valid_sides, low, high, fallback_amount)
        for m in models
    ]
    try:
        for fut in as_completed(futs, timeout=config.AI_ADVISOR_TIMEOUT + 0.35):
            try:
                res = fut.result()
                if res:
                    votes.append(res)
                    if len(votes) >= min(5, len(models)):
                        break
            except Exception:
                continue
    except Exception:
        pass
    for fut in futs:
        if not fut.done():
            fut.cancel()

    agg = aggregate_votes(votes, low, high, quant_side, fallback_amount)
    if agg and sid is not None:
        with _state_lock:
            _pending_votes[(str(table_key), str(sid))] = agg["by_model"]
            if len(_pending_votes) > 200:
                oldest = next(iter(_pending_votes))
                _pending_votes.pop(oldest, None)
    return agg


# === Vietnam Lottery Analyzer (api.383.im — MB / MT / MN) ===

LOTTERY_BASE = "https://api.383.im/lottery"
LOTTERY_REGIONS = {
    "mb": "Miền Bắc",
    "mt": "Miền Trung",
    "mn": "Miền Nam",
}
_LOTTERY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_LOTTERY_LOCK = threading.Lock()
_LOTTERY_TTL = 120.0  # auto-refresh every 2 minutes


def _iter_prize_dicts(item: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(item.get("pr"), dict):
        return [item["pr"]]
    ps = item.get("ps")
    if isinstance(ps, list):
        return [p["g"] for p in ps if isinstance(p, dict) and isinstance(p.get("g"), dict)]
    return []


def _extract_2d_all(item: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for pr in _iter_prize_dicts(item):
        for vals in pr.values():
            if not isinstance(vals, list):
                continue
            for v in vals:
                s = re.sub(r"\D", "", str(v or ""))
                if len(s) >= 2:
                    out.append(s[-2:])
    return out


def _extract_db(item: dict[str, Any]) -> str:
    for pr in _iter_prize_dicts(item):
        db_list = pr.get("db") or []
        if db_list:
            return re.sub(r"\D", "", str(db_list[0] or ""))
    return ""


def _extract_g1(item: dict[str, Any]) -> str:
    for pr in _iter_prize_dicts(item):
        g1_list = pr.get("g1") or []
        if g1_list:
            return str(g1_list[0])
    return ""


def _extract_station(item: dict[str, Any]) -> str:
    if item.get("draw_i"):
        return str(item["draw_i"])
    ps = item.get("ps")
    if isinstance(ps, list) and ps:
        return ", ".join(str(p.get("i") or "") for p in ps if isinstance(p, dict) and p.get("i"))
    return ""


def fetch_lottery_region(region: str = "mb", force: bool = False) -> list[dict[str, Any]]:
    rk = region.lower().strip()
    if rk not in LOTTERY_REGIONS:
        rk = "mb"
    now = time.time()
    with _LOTTERY_LOCK:
        cached = _LOTTERY_CACHE.get(rk)
        if not force and cached and (now - cached[0]) < _LOTTERY_TTL:
            return cached[1]
    url = f"{LOTTERY_BASE}/region/{rk}.json"
    r = _http.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; LC79Bot/1.0)"}, timeout=10.0)
    r.raise_for_status()
    data = r.json()
    items = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not isinstance(items, list):
        items = []
    with _LOTTERY_LOCK:
        _LOTTERY_CACHE[rk] = (now, items)
    return items


def analyze_lottery(region: str = "mb", force: bool = False) -> dict[str, Any]:
    rk = region.lower().strip()
    if rk not in LOTTERY_REGIONS:
        rk = "mb"
    items = fetch_lottery_region(rk, force=force)
    if not items:
        raise ValueError(f"Không có dữ liệu xổ số {LOTTERY_REGIONS[rk]}")

    n_all = len(items)
    n30 = min(30, n_all)
    n60 = min(60, n_all)
    n90 = min(90, n_all)

    # All 2-digit numbers per draw (items[0] is newest)
    draws_2d = [_extract_2d_all(it) for it in items]
    draws_set = [set(ds) for ds in draws_2d]
    db_full_list = [_extract_db(it) for it in items]
    db_2d_list = [d[-2:] for d in db_full_list if len(d) >= 2]
    db_3d_list = [d[-3:] for d in db_full_list if len(d) >= 3]

    all_nums = [f"{i:02d}" for i in range(100)]
    freq_30 = {x: 0 for x in all_nums}
    freq_90 = {x: 0 for x in all_nums}
    freq_ewma = {x: 0.0 for x in all_nums}
    last_seen = {x: n_all for x in all_nums}

    for idx, ds in enumerate(draws_2d):
        w = 0.94 ** idx
        seen_here = set()
        for num in ds:
            if num in freq_30:
                if idx < n30:
                    freq_30[num] += 1
                if idx < n90:
                    freq_90[num] += 1
                freq_ewma[num] += w
                if num not in seen_here:
                    seen_here.add(num)
                    if last_seen[num] == n_all:
                        last_seen[num] = idx

    # Composite Lô score (balances hot momentum, 30/90d rate & moderate overdue bounce)
    lo_scores: list[tuple[float, str]] = []
    for x in all_nums:
        gap = last_seen[x]
        gap_boost = 0.35 if 4 <= gap <= 12 else (0.15 if gap > 12 else -0.1)
        score = (freq_ewma[x] * 1.6) + (freq_30[x] / max(1, n30)) * 3.0 + (freq_90[x] / max(1, n90)) * 1.5 + gap_boost
        lo_scores.append((score, x))
    lo_scores.sort(reverse=True)

    btl = lo_scores[0][1]
    top_lo = [x for _, x in lo_scores[:6]]

    # Best Song thủ Lô (AB - BA pair)
    score_map = {x: s for s, x in lo_scores}
    best_stl = (btl, btl[::-1])
    best_stl_score = -1e9
    for a in all_nums:
        b = a[::-1]
        if a >= b:
            continue
        ps = score_map[a] + score_map[b]
        if ps > best_stl_score:
            best_stl_score = ps
            best_stl = (a, b)

    # Xiên 2 & Xiên 3 based on real co-occurrence in last 90 draws among top 15 candidates
    cands = [x for _, x in lo_scores[:15]]
    cooc: dict[tuple[str, str], int] = {}
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            a, b = cands[i], cands[j]
            cnt = sum(1 for s in draws_set[:n90] if a in s and b in s)
            cooc[(a, b)] = cnt
    xien2 = [f"{a}-{b}" for (a, b), _ in sorted(cooc.items(), key=lambda kv: (kv[1], score_map[kv[0][0]] + score_map[kv[0][1]]), reverse=True)[:3]]

    tri_scores: list[tuple[int, float, tuple[str, str, str]]] = []
    top8 = cands[:8]
    for i in range(len(top8)):
        for j in range(i + 1, len(top8)):
            for k in range(j + 1, len(top8)):
                a, b, c = top8[i], top8[j], top8[k]
                cnt = sum(1 for s in draws_set[:n90] if a in s and b in s and c in s)
                tri_scores.append((cnt, score_map[a] + score_map[b] + score_map[c], (a, b, c)))
    tri_scores.sort(reverse=True)
    xien3 = [f"{t[0]}-{t[1]}-{t[2]}" for _, _, t in tri_scores[:2]]

    # Lô Gan (longest absent)
    lo_gan = sorted(((last_seen[x], x) for x in all_nums), reverse=True)[:6]

    # Kép bằng (00..99)
    keps = [f"{d}{d}" for d in range(10)]
    kep_top = sorted(keps, key=lambda x: (last_seen[x] * 0.4 + freq_30[x] * 1.2 + freq_ewma[x]), reverse=True)[:3]

    # Đề (Special prize DB) stats
    db_head = {str(d): 0 for d in range(10)}
    db_tail = {str(d): 0 for d in range(10)}
    db_touch = {str(d): 0 for d in range(10)}
    db_sum = {str(d): 0 for d in range(10)}
    db_freq = {x: 0 for x in all_nums}
    db_hundred = {str(d): 0 for d in range(10)}

    for idx, d2 in enumerate(db_2d_list):
        if idx < n30:
            db_head[d2[0]] += 1
            db_tail[d2[1]] += 1
            db_touch[d2[0]] += 1
            if d2[1] != d2[0]:
                db_touch[d2[1]] += 1
        if idx < n60:
            db_sum[str((int(d2[0]) + int(d2[1])) % 10)] += 1
        db_freq[d2] += 1 + (0.95 ** idx)

    for idx, d3 in enumerate(db_3d_list[:n90]):
        db_hundred[d3[0]] += 1

    cham = [d for d, _ in sorted(db_touch.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    dau = [d for d, _ in sorted(db_head.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    duoi = [d for d, _ in sorted(db_tail.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    tong = [d for d, _ in sorted(db_sum.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    dan_de_10 = [x for x, _ in sorted(db_freq.items(), key=lambda kv: kv[1], reverse=True)[:10]]
    top_hundreds = [d for d, _ in sorted(db_hundred.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    cang_3 = [f"{top_hundreds[i % len(top_hundreds)]}{dan_de_10[i]}" for i in range(3)]

    latest = items[0]
    latest_db = _extract_db(latest)
    latest_g1 = _extract_g1(latest)

    return {
        "region": rk,
        "region_name": LOTTERY_REGIONS[rk],
        "draws": n_all,
        "latest_date": str(latest.get("d") or ""),
        "latest_station": _extract_station(latest),
        "latest_db": latest_db,
        "latest_g1": str(latest_g1),
        "btl": btl,
        "stl": best_stl,
        "top_lo": top_lo,
        "xien2": xien2,
        "xien3": xien3,
        "lo_gan": lo_gan,
        "kep_top": kep_top,
        "cham": cham,
        "dau": dau,
        "duoi": duoi,
        "tong": tong,
        "dan_de_10": dan_de_10,
        "cang_3": cang_3,
    }


def render_lottery_card(region: str = "mb", force: bool = False) -> tuple[str, dict[str, Any]]:
    import ui
    from datetime import datetime
    import config

    d = analyze_lottery(region, force=force)
    rk = d["region"]
    now_vn = datetime.now(config.VN_TZ).strftime("%H:%M %d/%m")
    gan_txt = " · ".join(f"{num}({g}n)" for g, num in d["lo_gan"])
    text = (
        f"🔮 <b>DỰ ĐOÁN XỔ SỐ {d['region_name'].upper()}</b>\n"
        f"<i>Phân tích {d['draws']} kỳ · Cập nhật {now_vn} (VN)</i>\n\n"
        f"📅 <b>Kỳ gần nhất:</b> <code>{d['latest_date']}</code> ({d['latest_station']})\n"
        f"🏆 <b>ĐB:</b> <code>{d['latest_db']}</code>  |  <b>G1:</b> <code>{d['latest_g1']}</code>\n\n"
        f"🎯 <b>Bạch thủ Lô:</b> <code>{d['btl']}</code>\n"
        f"✌️ <b>Song thủ Lô:</b> <code>{d['stl'][0]} - {d['stl'][1]}</code>\n"
        f"💎 <b>Lô đẹp (6 số):</b> <code>{' · '.join(d['top_lo'])}</code>\n"
        f"🔗 <b>Xiên 2:</b> <code>{'  |  '.join(d['xien2'])}</code>\n"
        f"⛓ <b>Xiên 3:</b> <code>{'  |  '.join(d['xien3'])}</code>\n\n"
        f"👑 <b>Chạm Đề:</b> <code>{' · '.join(d['cham'])}</code>  |  <b>Tổng:</b> <code>{' · '.join(d['tong'])}</code>\n"
        f"📍 <b>Đầu Đề:</b> <code>{' · '.join(d['dau'])}</code>  |  <b>Đuôi:</b> <code>{' · '.join(d['duoi'])}</code>\n"
        f"📋 <b>Dàn Đề 10 số:</b> <code>{' '.join(d['dan_de_10'])}</code>\n"
        f"🎲 <b>3 Càng ĐB:</b> <code>{' · '.join(d['cang_3'])}</code>\n"
        f"🔥 <b>Kép bằng:</b> <code>{' · '.join(d['kep_top'])}</code>\n"
        f"🧲 <b>Lô Gan:</b> <code>{gan_txt}</code>\n\n"
        "<i>Dữ liệu thật api.383.im · Chỉ mang tính tham khảo.</i>"
    )
    kb = ui.markup([
        [
            ui.btn("Miền Bắc", "xs:mb", style=ui.GREEN if rk == "mb" else None),
            ui.btn("Miền Trung", "xs:mt", style=ui.GREEN if rk == "mt" else None),
            ui.btn("Miền Nam", "xs:mn", style=ui.GREEN if rk == "mn" else None),
        ],
        [
            ui.btn("🔄 Cập nhật mới", f"xs:refresh:{rk}", style=ui.BLUE),
            ui.btn("🏠 Menu", "menu:home"),
        ],
    ])
    return text, kb


# ==============================================================================
# ADMIN WEB CLONER (HTML + CSS + IMAGES + JS + AI DESIGN REPORT -> ZIP)
# ==============================================================================
def _is_safe_public_url(url: str) -> tuple[bool, str]:
    import ipaddress
    import socket
    from urllib.parse import urlparse

    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Chỉ hỗ trợ link bắt đầu bằng http:// hoặc https://"
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        return False, "Không hỗ trợ địa chỉ nội bộ."
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_s = info[4][0]
            ip_obj = ipaddress.ip_address(ip_s)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                return False, "Không hỗ trợ địa chỉ IP nội bộ."
    except Exception:
        return False, "Không phân giải được tên miền."
    return True, ""


def _guess_ext_from_url_and_ct(url: str, content_type: str, default: str = ".bin") -> str:
    import mimetypes
    from urllib.parse import urlparse

    path = urlparse(url).path
    if "." in path.rsplit("/", 1)[-1]:
        ext = "." + path.rsplit(".", 1)[-1].lower()
        if 2 <= len(ext) <= 6 and ext[1:].isalnum():
            return ext
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct:
        guessed = mimetypes.guess_extension(ct)
        if guessed:
            return guessed
    return default


def clone_website_to_zip(
    url: str,
    *,
    max_assets: int = 120,
    max_single_bytes: int = 3 * 1024 * 1024,
    max_total_bytes: int = 18 * 1024 * 1024,
) -> tuple[bytes, dict[str, Any]]:
    import hashlib
    import io
    import re
    import zipfile
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from urllib.parse import urljoin, urlparse
    import requests as _req

    url = str(url or "").strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    ok_url, err_url = _is_safe_public_url(url)
    if not ok_url:
        raise ValueError(err_url)

    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    sess = _req.Session()
    sess.headers.update({
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    })

    r = sess.get(url, timeout=15, allow_redirects=True)
    if r.status_code == 403 and url.startswith("http://"):
        alt_url = "https://" + url[7:]
        try:
            r_https = sess.get(alt_url, timeout=15, allow_redirects=True)
            if r_https.status_code < 400:
                r = r_https
        except Exception:
            pass
    if r.status_code == 403:
        raise ValueError(
            "Trang web này chặn truy cập tự động (403 Forbidden / Cloudflare hoặc WAF chặn IP máy chủ Render)."
        )
    r.raise_for_status()
    base_url = r.url
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding or "utf-8"
    raw_html = r.text

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.I | re.S)
    page_title = re.sub(r"\s+", " ", title_m.group(1)).strip()[:120] if title_m else urlparse(base_url).netloc

    css_urls: list[str] = []
    img_urls: list[str] = []
    js_urls: list[str] = []

    def _add(lst: list[str], raw_ref: str) -> None:
        ref = str(raw_ref or "").strip().strip("'\"")
        if not ref or ref.startswith(("data:", "javascript:", "mailto:", "tel:", "#")):
            return
        full = urljoin(base_url, ref)
        if full.startswith(("http://", "https://")) and full not in lst:
            lst.append(full)

    # Extract stylesheets, icons, images, posters, scripts
    for m in re.finditer(r"<link\b([^>]*)>", raw_html, re.I):
        attrs = m.group(1)
        href_m = re.search(r"""href\s*=\s*["']([^"']+)["']""", attrs, re.I)
        if not href_m:
            continue
        href = href_m.group(1)
        if re.search(r"""rel\s*=\s*["'][^"']*stylesheet[^"']*["']""", attrs, re.I):
            _add(css_urls, href)
        elif re.search(r"""rel\s*=\s*["'][^"']*(?:icon|apple-touch-icon)[^"']*["']""", attrs, re.I):
            _add(img_urls, href)

    for m in re.finditer(r"""<(?:img|source)\b[^>]*(?:src|data-src)\s*=\s*["']([^"']+)["']""", raw_html, re.I):
        _add(img_urls, m.group(1))
    for m in re.finditer(r"""<video\b[^>]*poster\s*=\s*["']([^"']+)["']""", raw_html, re.I):
        _add(img_urls, m.group(1))
    for m in re.finditer(r"""srcset\s*=\s*["']([^"']+)["']""", raw_html, re.I):
        for part in m.group(1).split(","):
            tok = part.strip().split()[0] if part.strip() else ""
            _add(img_urls, tok)
    for m in re.finditer(r"""<script\b[^>]*src\s*=\s*["']([^"']+)["']""", raw_html, re.I):
        _add(js_urls, m.group(1))

    # Inline style url(...)
    for m in re.finditer(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", raw_html, re.I):
        u_ref = m.group(1).strip()
        if any(ext in u_ref.lower() for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".ico")):
            _add(img_urls, u_ref)

    url_to_local: dict[str, str] = {}
    asset_bytes: dict[str, bytes] = {}
    total_size = len(raw_html.encode("utf-8"))
    counts = {"css": 0, "img": 0, "js": 0, "font": 0}

    def _download(target_url: str, kind: str) -> tuple[str, str, bytes | None]:
        try:
            resp = sess.get(target_url, timeout=10)
            if resp.status_code != 200:
                return target_url, kind, None
            raw = resp.content
            if not raw or len(raw) > max_single_bytes:
                return target_url, kind, None
            ct = resp.headers.get("Content-Type", "")
            ext = _guess_ext_from_url_and_ct(
                target_url, ct, ".css" if kind == "css" else (".js" if kind == "js" else ".png")
            )
            h = hashlib.md5(target_url.encode("utf-8")).hexdigest()[:10]
            rel = f"assets/{kind}/{kind}_{h}{ext}"
            return target_url, rel, raw
        except Exception:
            return target_url, kind, None

    jobs: list[tuple[str, str]] = []
    for u in css_urls[:25]:
        jobs.append((u, "css"))
    for u in img_urls[:70]:
        jobs.append((u, "img"))
    for u in js_urls[:25]:
        jobs.append((u, "js"))
    jobs = jobs[:max_assets]

    fetched_css_texts: dict[str, tuple[str, str]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_download, u, k) for u, k in jobs]
        for fut in as_completed(futs):
            t_url, rel, raw = fut.result()
            if raw is None or not rel.startswith("assets/"):
                continue
            if total_size + len(raw) > max_total_bytes:
                continue
            url_to_local[t_url] = rel
            asset_bytes[rel] = raw
            total_size += len(raw)
            kind = rel.split("/", 2)[1]
            counts[kind] = counts.get(kind, 0) + 1
            if kind == "css":
                try:
                    fetched_css_texts[t_url] = (rel, raw.decode("utf-8", errors="ignore"))
                except Exception:
                    pass

    # Also grab images/fonts referenced inside downloaded CSS files
    css_sub_jobs: list[tuple[str, str]] = []
    for c_url, (_rel, c_txt) in fetched_css_texts.items():
        for m in re.finditer(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", c_txt, re.I):
            ref = m.group(1).strip()
            if not ref or ref.startswith(("data:", "#")):
                continue
            full = urljoin(c_url, ref)
            if full in url_to_local or not full.startswith(("http://", "https://")):
                continue
            low = full.lower()
            if any(e in low for e in (".woff2", ".woff", ".ttf", ".otf")):
                css_sub_jobs.append((full, "font"))
            else:
                css_sub_jobs.append((full, "img"))
    if css_sub_jobs and len(url_to_local) < max_assets:
        seen_sub = set()
        uniq_sub = []
        for u, k in css_sub_jobs:
            if u not in seen_sub:
                seen_sub.add(u)
                uniq_sub.append((u, k))
        uniq_sub = uniq_sub[: max(0, max_assets - len(url_to_local))]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_download, u, k) for u, k in uniq_sub]
            for fut in as_completed(futs):
                t_url, rel, raw = fut.result()
                if raw is None or not rel.startswith("assets/"):
                    continue
                if total_size + len(raw) > max_total_bytes:
                    continue
                url_to_local[t_url] = rel
                asset_bytes[rel] = raw
                total_size += len(raw)
                kind = rel.split("/", 2)[1]
                counts[kind] = counts.get(kind, 0) + 1

    # Rewrite url(...) inside CSS files to relative paths
    all_css_combined = ""
    for c_url, (rel, c_txt) in fetched_css_texts.items():
        def _repl_css(m: Any) -> str:
            ref = m.group(1).strip().strip("'\"")
            if not ref or ref.startswith(("data:", "#")):
                return m.group(0)
            full = urljoin(c_url, ref)
            loc = url_to_local.get(full)
            if loc:
                return f'url("../../{loc}")'
            return m.group(0)

        rewritten = re.sub(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", _repl_css, c_txt, flags=re.I)
        asset_bytes[rel] = rewritten.encode("utf-8")
        all_css_combined += "\n" + rewritten[:20000]

    # Extract design palette & fonts
    hex_colors = re.findall(r"#[0-9a-fA-F]{6}\b", raw_html + all_css_combined)
    color_freq: dict[str, int] = {}
    for hx in hex_colors:
        k = hx.lower()
        color_freq[k] = color_freq.get(k, 0) + 1
    top_colors = [c for c, _ in sorted(color_freq.items(), key=lambda x: -x[1])[:12]]
    fonts = list(dict.fromkeys(
        f.strip().strip("'\"")[:40]
        for m in re.findall(r"font-family\s*:\s*([^;}{]+)", all_css_combined + raw_html, re.I)
        for f in m.split(",")[:1]
        if f.strip()
    ))[:8]

    # Rewrite HTML links to local relative paths
    out_html = raw_html
    for orig_url, loc in sorted(url_to_local.items(), key=lambda x: -len(x[0])):
        out_html = out_html.replace(orig_url, loc)
    def _repl_rel_attr(m: Any) -> str:
        prefix, val, quote = m.group(1), m.group(2), m.group(3)
        if val.startswith(("http://", "https://", "data:", "javascript:", "mailto:", "tel:", "#", "assets/")):
            return m.group(0)
        full = urljoin(base_url, val)
        loc = url_to_local.get(full)
        if loc:
            return f"{prefix}{loc}{quote}"
        return m.group(0)

    out_html = re.sub(
        r"""((?:href|src|data-src|poster)\s*=\s*["'])([^"']+)(["'])""",
        _repl_rel_attr,
        out_html,
        flags=re.I,
    )

    # Extract DOM structure, CSS variables, text outlines & asset inventory for rich Markdown report
    def _clean_text(s: str, limit: int = 80) -> str:
        txt = re.sub(r"<[^>]+>", " ", s)
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt[:limit]

    dom_tags = ["header", "nav", "main", "section", "article", "aside", "footer", "form", "button", "input", "a", "img", "svg", "table", "ul", "ol", "h1", "h2", "h3"]
    dom_counts = {t: len(re.findall(rf"<{t}\b", raw_html, re.I)) for t in dom_tags}
    meta_desc_m = re.search(r"<meta[^>]+name=[\x27\"]description[\x27\"][^>]+content=[\x27\"]([^\x27\"]+)[\x27\"]", raw_html, re.I)
    meta_desc = _clean_text(meta_desc_m.group(1), 220) if meta_desc_m else ""

    headings: list[str] = []
    for hm in re.finditer(r"<(h[1-3])\b[^>]*>(.*?)</\1>", raw_html, re.I | re.S):
        ht = _clean_text(hm.group(2), 90)
        if ht:
            headings.append(f"- `{hm.group(1).upper()}`: {ht}")
        if len(headings) >= 25:
            break

    btn_labels: list[str] = []
    for bm in re.finditer(r"<button\b[^>]*>(.*?)</button>", raw_html, re.I | re.S):
        bt = _clean_text(bm.group(1), 50)
        if bt and bt not in btn_labels:
            btn_labels.append(bt)
        if len(btn_labels) >= 18:
            break

    nav_links: list[str] = []
    for am in re.finditer(r"<a\b[^>]*>(.*?)</a>", raw_html, re.I | re.S):
        at = _clean_text(am.group(1), 40)
        if at and at not in nav_links:
            nav_links.append(at)
        if len(nav_links) >= 20:
            break

    css_vars: list[str] = []
    for vm in re.finditer(r"(--[a-zA-Z0-9_-]{2,40})\s*:\s*([^;}{\n]{1,60})", all_css_combined):
        entry = f"`{vm.group(1)}: {vm.group(2).strip()}`"
        if entry not in css_vars:
            css_vars.append(entry)
        if len(css_vars) >= 30:
            break

    # Build asset inventory tables grouped by folder
    def _asset_table(prefix: str, title: str) -> str:
        rows = sorted(
            [(rel, len(data)) for rel, data in asset_bytes.items() if rel.startswith(prefix)],
            key=lambda x: -x[1],
        )
        if not rows:
            return ""
        lines = [f"### {title} ({len(rows)} file)", "", "| File | Kích thước |", "| --- | ---: |"]
        for rel, sz in rows[:40]:
            lines.append(f"| `{rel}` | {sz / 1024:.1f} KB |")
        if len(rows) > 40:
            lines.append(f"| *...và {len(rows) - 40} file khác* | — |")
        return "\n".join(lines)

    asset_sections = [
        _asset_table("assets/css/", "Stylesheet (CSS)"),
        _asset_table("assets/img/", "Hình ảnh (IMG)"),
        _asset_table("assets/js/", "Script (JS)"),
        _asset_table("assets/font/", "Font chữ"),
    ]
    asset_md = "\n\n".join(s for s in asset_sections if s) or "_Không tải được tài nguyên phụ nào._"

    color_md = (
        "\n".join(f"- `{c}` (xuất hiện **{color_freq[c]}** lần)" for c in top_colors)
        if top_colors
        else "_Chưa phát hiện mã màu Hex rõ ràng._"
    )
    dom_md = " | ".join(f"`<{k}>`: **{v}**" for k, v in dom_counts.items() if v > 0) or "_Không rõ_"
    headings_md = "\n".join(headings) if headings else "_Không phát hiện thẻ `<h1>`–`<h3>`._"
    btns_md = ", ".join(f"`{b}`" for b in btn_labels) if btn_labels else "_Không rõ_"
    links_md = ", ".join(f"`{l}`" for l in nav_links) if nav_links else "_Không rõ_"
    vars_md = "\n".join(f"- {v}" for v in css_vars) if css_vars else "_Không phát hiện biến CSS `:root`._"
    html_kb = len(raw_html.encode("utf-8")) / 1024.0
    css_kb = len(all_css_combined.encode("utf-8")) / 1024.0

    # Call AI for detailed design & rebuild blueprint (if AI_API_KEY configured)
    ai_used = False
    ai_section = ""
    if config.AI_API_KEY and config.AI_API_BASE:
        try:
            prompt = (
                f"Bạn là Senior UI/UX Engineer. Hãy phân tích chi tiết bằng tiếng Việt giao diện website sau để lập trình viên hoặc AI khác có thể dựng lại chính xác 1:1.\n\n"
                f"## Thông tin trang\n"
                f"- Title: {page_title}\n"
                f"- URL: {base_url}\n"
                f"- Meta description: {meta_desc or 'N/A'}\n"
                f"- HTML size: {html_kb:.1f} KB | CSS gộp: {css_kb:.1f} KB\n"
                f"- Tài nguyên: CSS={counts['css']}, Ảnh={counts['img']}, JS={counts['js']}, Font={counts['font']}\n"
                f"- Màu Hex chính (theo tần suất): {', '.join(f'{c}({color_freq[c]})' for c in top_colors)}\n"
                f"- Font chữ: {', '.join(fonts) if fonts else 'Mặc định'}\n"
                f"- DOM counts: {dom_md}\n"
                f"- Headings:\n{headings_md}\n"
                f"- Nút bấm phát hiện: {btns_md}\n"
                f"- Liên kết menu/trang: {links_md}\n"
                f"- Biến CSS:\n{vars_md}\n\n"
                f"## Trích đoạn HTML (8.000 ký tự đầu)\n```html\n{raw_html[:8000]}\n```\n\n"
                f"## Trích đoạn CSS (5.000 ký tự đầu)\n```css\n{all_css_combined[:5000]}\n```\n\n"
                f"Hãy viết báo cáo Markdown chi tiết gồm đúng 5 mục:\n"
                f"1. **Tổng quan kiến trúc & bố cục** (mô tả từng phần từ header tới footer, luồng đọc, dạng trang landing/app/game/dashboard)\n"
                f"2. **Design Tokens đề xuất** (vai trò từng màu nền/surface/primary/accent/text/border, typography, spacing, border-radius, shadow)\n"
                f"3. **Danh sách Component chính** (tên, vị trí, trạng thái hover/active nếu thấy, dữ liệu hiển thị)\n"
                f"4. **Responsive & Hành vi tương tác** (breakpoint, grid/flex, form, modal, animation/JS cần lưu ý)\n"
                f"5. **Lộ trình dựng lại sạch** (cấu trúc thư mục, thứ tự code HTML/CSS/JS hoặc React/Tailwind, các lưu ý tránh lỗi CORS/SPA)"
            )
            ai_resp = _req.post(
                config.AI_API_BASE.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {config.AI_API_KEY}", "Content-Type": "application/json"},
                json={
                    "model": getattr(config, "AI_MODEL", "claude-sonnet-4-6") or "claude-sonnet-4-6",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 1800,
                    "temperature": 0.25,
                },
                timeout=35,
            )
            if ai_resp.status_code == 200:
                ai_txt = (
                    (ai_resp.json().get("choices") or [{}])[0]
                    .get("message", {})
                    .get("content", "")
                    .strip()
                )
                if ai_txt:
                    ai_section = f"\n---\n\n## 6. Phân tích & Blueprint dựng lại từ AI\n\n{ai_txt}\n"
                    ai_used = True
        except Exception:
            pass

    report = (
        f"# Báo cáo phân tích & tài liệu giao diện: {page_title}\n\n"
        f"- **URL gốc:** {base_url}\n"
        f"- **Mô tả (meta):** {meta_desc or 'Không có'}\n"
        f"- **Kích thước:** HTML gốc `{html_kb:.1f} KB` | CSS gộp `{css_kb:.1f} KB`\n"
        f"- **Tài nguyên đã tải:** CSS: **{counts['css']}** | Ảnh: **{counts['img']}** | JS: **{counts['js']}** | Font: **{counts['font']}**\n"
        f"- **Font chữ phát hiện:** {', '.join(f'`{f}`' for f in fonts) if fonts else 'Mặc định trình duyệt'}\n\n"
        f"## 1. Cấu trúc DOM & Nội dung chính\n\n"
        f"- **Số lượng thẻ:** {dom_md}\n\n"
        f"### Tiêu đề (H1–H3)\n{headings_md}\n\n"
        f"### Nút bấm (Button)\n{btns_md}\n\n"
        f"### Liên kết điều hướng (A)\n{links_md}\n\n"
        f"## 2. Bảng màu & Design Tokens\n\n"
        f"### Màu Hex phổ biến\n{color_md}\n\n"
        f"### Biến CSS (`--custom-property`)\n{vars_md}\n\n"
        f"## 3. Danh mục tài nguyên trong file ZIP\n\n"
        f"{asset_md}\n\n"
        f"## 4. Hướng dẫn xem & dựng lại\n\n"
        f"- Mở `index.html` để xem bản giao diện offline (đã đổi đường dẫn ảnh/CSS/font sang thư mục `assets/`).\n"
        f"- Dùng `raw_original.html` để đối chiếu mã nguồn gốc khi cần.\n"
        f"- Nếu trang là SPA (React/Vue/Next.js), một số nội dung động chỉ render sau khi chạy JS trên server gốc.\n"
        f"{ai_section}"
    )

    # Build final ZIP
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", out_html.encode("utf-8"))
        zf.writestr("raw_original.html", raw_html.encode("utf-8"))
        zf.writestr("ai_design_report.md", report.encode("utf-8"))
        for rel, content in asset_bytes.items():
            zf.writestr(rel, content)

    zip_bytes = zbuf.getvalue()
    meta = {
        "title": page_title,
        "url": base_url,
        "counts": counts,
        "ai_used": ai_used,
        "size_bytes": len(zip_bytes),
        "colors": top_colors[:6],
    }
    return zip_bytes, meta
