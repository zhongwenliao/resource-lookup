#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""advice.py —— 持仓体检：按 src/*.md 笔记提炼的规则输出每日操作建议。

规则来源与口径（经用户确认统一）：
  优先级 S3 > S2 > S1 > B/H，命中即停，低级别信号列入"同时关注"。
  S3 破位离场：收盘跌破支撑位 → 卖出/止损离场（硬规则，最高优先级）。
      支撑位 = 笔记首行手工"风控（价位）"优先，否则近60日最低收盘价兜底；
      盘中破位、收盘收回 → 仅警惕（收盘确认原则，明日再破则离场）。
  S2 动能衰竭：MACD死叉 → 卖出；红柱连缩≥3日且柱值<本轮红柱峰值1/3 → 卖出；
      红柱连缩≥3日 → 警惕/减仓；绿柱连缩≥2日 → 止跌观察（下跌途中禁止补仓）。
  S1 资金/量能异动：成交量≥2×前20日均量 → 次日离场（放巨量第二天一定要走）；
      成交量≥1.5×前20日均量且当日跌幅>2%（放量长阴≈主卖占优）→ 次日减仓。
  B/H 买卖与持有：0轴上金叉 → 买入/加仓（零轴水上才是强势票）；
      0轴下金叉 → 仅按反弹对待，放量站上压力位才升级为趋势修复；
      红柱增大 → 持有（量能同步放大 → 可考虑加仓）；
      红柱缩小(<3日) → 持有关注；绿柱增大 → 观望（弱势未改）。

用法:
  python advice.py                  # 体检 src/ 全部自选股
  python advice.py 万华化学 600030   # 体检指定标的（名称需在 stocks.json 有映射）
  python advice.py --backtest       # 历史信号统计：各信号触发后5日涨跌（验证方向）
  python advice.py --sim            # 状态机回测：金叉入场+规则离场 vs 一直持有

口径：前复权日K（复用 zuanqian.fetch_kline）；MACD柱=2×(DIF-DEA)，EMA递推口径与
stock.py 追加到 src/*.md 的记录一致；均线为简单SMA（ma5/ma20/ma60）；
浮盈亏按前复权收盘与笔记成本价计算，标的除权期间仅供参考。

仅供学习研究，不构成投资建议。
"""

import argparse
import re
import sys
from pathlib import Path

from zuanqian import (BOLD, DIM, GREEN, RED, RESET, enable_ansi, fetch_kline,
                      guess_symbol, load_config, pad, paint, resolve_targets,
                      sma_series, watchlist)

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"

# ---- 笔记首行解析（与 stock.py 的 COST_RE 同口径） ----
COST_RE = re.compile(r"成本\s*[（(]\s*([\d.]+)")
RISK_RE = re.compile(r"(?:风控|止损位|离场位)\s*[（(]\s*([\d.]+)")

# ---- 规则参数（经用户确认统一） ----
SHRINK_ALERT = 3        # 红柱连续缩小多少日进入警戒
PEAK_FRAC = 1.0 / 3.0   # 红柱缩至本轮峰值的该比例以下，升级为卖出
GREEN_OBSERVE = 2       # 绿柱连续缩小多少日记"止跌观察"
VOL_HEAVY = 2.0         # 放巨量倍数（×前20日均量）→ 次日离场
VOL_YIN = 1.5           # 放量长阴倍数（×前20日均量）
YIN_PCT = -2.0          # 放量长阴的当日跌幅下限（%）
SUPPORT_WIN = 60        # 自动支撑位回看窗口（最低收盘价）
KLINE_COUNT = 260       # 体检取多少根日K
BT_COUNT = 800          # 回测取多少根日K
BT_HORIZON = 5          # 回测：信号后观察N日涨跌

# 动作 → (显示文本, 着色函数)。红涨绿跌：买入红、卖出绿加粗、持有暗色。
ACTIONS = {
    "sell":   ("卖出/离场", lambda s: f"{GREEN}{BOLD}{s}{RESET}"),
    "warn":   ("警惕/减仓", lambda s: f"{BOLD}{s}{RESET}"),
    "next":   ("次日离场", lambda s: f"{GREEN}{BOLD}{s}{RESET}"),
    "nextcut": ("次日减仓", lambda s: f"{BOLD}{s}{RESET}"),
    "buy":    ("买入/加仓", lambda s: f"{RED}{s}{RESET}"),
    "hold":   ("持有", lambda s: f"{DIM}{s}{RESET}"),
    "watch":  ("观察", lambda s: s),
    "wait":   ("观望", lambda s: s),
}
# 信号优先级（小者优先）
PRIORITY = {"sell": 0, "next": 1, "warn": 2, "nextcut": 3,
            "buy": 4, "hold": 5, "watch": 6, "wait": 7}


# ---------------------------------------------------------------- 指标计算

def ema_vals(values, n):
    """EMA 递推（与 stock.py._ema 同口径：首值起步，无预热期）。"""
    k = 2.0 / (n + 1)
    out, prev = [], None
    for v in values:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def compute_indicators(bars):
    """返回 dict：ma5/ma20/ma60、dif、dea、bar（MACD柱）、vol_ma20。"""
    closes = [b["close"] for b in bars]
    vols = [b["vol"] for b in bars]
    dif = [a - b for a, b in zip(ema_vals(closes, 12), ema_vals(closes, 26))]
    dea = ema_vals(dif, 9)
    bar = [2 * (d - e) for d, e in zip(dif, dea)]
    vol_ma20 = sma_series(vols, 20)
    return {"ma5": sma_series(closes, 5), "ma20": sma_series(closes, 20),
            "ma60": sma_series(closes, 60), "dif": dif, "dea": dea,
            "bar": bar, "vol_ma20": vol_ma20}


def fmt_bar(v):
    """MACD柱值显示：绝对值≥1保留2位，否则3位（与笔记观感一致）。"""
    return f"{v:.2f}" if abs(v) >= 1 else f"{v:.3f}"


def macd_state(ind, i):
    """第 i 日的 MACD 状态描述，如「0轴上红柱增大(0.75)」「金叉红柱首现(0.002)」。"""
    bar = ind["bar"][i]
    prev = ind["bar"][i - 1] if i > 0 else 0.0
    side = "0轴上" if ind["dif"][i] >= 0 else "0轴下"
    if bar > 0:
        if prev <= 0:
            return f"金叉红柱首现({fmt_bar(bar)})", "cross_up"
        trend = "增大" if bar > prev else ("缩小" if bar < prev else "持平")
        return f"{side}红柱{trend}({fmt_bar(bar)})", trend
    if bar < 0:
        if prev >= 0:
            return f"死叉绿柱首现({fmt_bar(bar)})", "cross_dn"
        trend = "缩小" if bar > prev else ("增大" if bar < prev else "持平")
        return f"{side}绿柱{trend}({fmt_bar(bar)})", trend
    return f"{side}柱持平(0.000)", "flat"


def red_peak(bar_seq, i):
    """本轮红柱段（最近一次金叉以来）的最大柱值。"""
    peak = 0.0
    j = i
    while j >= 0 and bar_seq[j] > 0:
        peak = max(peak, bar_seq[j])
        j -= 1
    return peak


def streak(bar_seq, i, rising):
    """连续同向天数：rising=True 数红柱逐日缩小（bar递减），False 数绿柱逐日缩小（bar递增）。"""
    n = 0
    j = i
    while j > 0:
        a, b = bar_seq[j], bar_seq[j - 1]
        if rising and a > 0 and a < b:
            n += 1
            j -= 1
        elif not rising and a < 0 and a > b:
            n += 1
            j -= 1
        else:
            break
    return n


# ---------------------------------------------------------------- 规则引擎

def support_of(bars, i, risk_price):
    """支撑位：手工风控价优先，否则截至前一日的近60日最低收盘价。"""
    if risk_price:
        return risk_price, "手工风控"
    lo = min(b["close"] for b in bars[max(0, i - SUPPORT_WIN):i])
    return lo, "近60日最低收盘"


def classify(bars, ind, i, risk_price):
    """对第 i 日套用规则，返回 (动作key, 信号类型, 依据)。无信号返回 (None, '', '')。"""
    bar = ind["bar"][i]
    close = bars[i]["close"]
    prev_close = bars[i - 1]["close"] if i > 0 else close
    pct = (close / prev_close - 1) * 100 if prev_close else 0.0
    vol = bars[i]["vol"]
    vol_ma = ind["vol_ma20"][i]
    vol_x = vol / vol_ma if vol_ma else 0.0
    state, trend = macd_state(ind, i)

    # ---- S3 破位离场（硬规则） ----
    support, src = support_of(bars, i, risk_price)
    if close < support:
        return "sell", "S3破位", f"收盘{close:.2f}跌破支撑{support:.2f}({src})，无条件离场"
    low = bars[i]["low"]
    if risk_price and low < support:
        return "warn", "S3盘中破位", (f"盘中破{support:.2f}收盘收回，按收盘确认原则再观察一日，"
                                      f"明日收盘仍破则离场")

    # ---- S2 动能衰竭 ----
    if trend == "cross_dn":
        return "sell", "S2死叉", f"MACD死叉{state}，动能转空"
    if bar > 0:
        dn = streak(ind["bar"], i, rising=True)
        peak = red_peak(ind["bar"], i)
        if dn >= SHRINK_ALERT and peak > 0 and bar < peak * PEAK_FRAC:
            return "sell", "S2动能衰竭", (f"红柱连缩{dn}日且{fmt_bar(bar)}不足本轮峰值"
                                          f"{fmt_bar(peak)}的1/3，动能耗尽")
        if dn >= SHRINK_ALERT:
            return "warn", "S2警戒", f"红柱连缩{dn}日({fmt_bar(bar)})，动能衰竭，警惕趋势走坏"

    # ---- S1 资金/量能异动 ----
    if vol_x >= VOL_HEAVY:
        return "next", "S1放巨量", f"成交量{vol_x:.1f}倍于20日均量，放巨量第二天一定要走"
    if vol_x >= VOL_YIN and pct <= YIN_PCT:
        return "nextcut", "S1放量长阴", f"放量长阴（{vol_x:.1f}倍量、跌{pct:.1f}%）≈主卖占优，次日减仓"

    # ---- B/H 买卖与持有 ----
    if trend == "cross_up":
        if ind["dif"][i] >= 0:
            return "buy", "B零轴上金叉", "0轴上金叉，强势票，买入/加仓"
        return "watch", "B水下金叉", "0轴下金叉仅按反弹对待，放量站上压力位才升级"
    if bar > 0:
        if trend == "增大":
            if vol_ma and vol > vol_ma * 1.104:
                return "buy", "B量价齐升", "红柱增大且量能放大，可考虑加仓"
            return "hold", "H红柱增大", "红柱增大，多头动能延续，持有"
        if trend == "持平":
            return "hold", "H红柱持平", "红柱持平，持有观察"
        dn = streak(ind["bar"], i, rising=True)
        return "hold", "H红柱缩小", f"红柱缩小{dn}日({fmt_bar(bar)})，持有但关注"
    if bar < 0:
        up = streak(ind["bar"], i, rising=False)
        if trend == "缩小" and up >= GREEN_OBSERVE:
            return "watch", "O绿柱收敛", f"绿柱连缩{up}日，止跌观察（下跌途中禁止补仓）"
        if trend == "缩小":
            return "wait", "H绿柱收敛", f"绿柱刚开始收敛({fmt_bar(bar)})，弱势未改，观望勿接"
        return "wait", "H绿柱增大", "绿柱增大，弱势未改，观望勿接"
    return "hold", "H持平", "MACD柱持平，持有观察"


def evaluate(bars, ind, risk_price):
    """最后一日的体检结果：主信号 + 关键价位。"""
    i = len(bars) - 1
    close = bars[i]["close"]
    prev_close = bars[i - 1]["close"] if i > 0 else close
    state, _ = macd_state(ind, i)
    main_sig = classify(bars, ind, i, risk_price)
    if main_sig[0] is None:
        main_sig = ("hold", "无信号", "")
    support, src = support_of(bars, i, risk_price)
    resist = None
    for ma in (ind["ma5"][i], ind["ma20"][i]):
        if ma and ma > close and (resist is None or ma < resist):
            resist = ma
    return {"state": state, "main": main_sig,
            "support": support, "support_src": src, "resist": resist,
            "pct": (close / prev_close - 1) * 100 if prev_close else 0.0}


# ---------------------------------------------------------------- 笔记解析

def parse_note_header(name):
    """从 src/<名称>.md 首行解析成本价与手工风控价，缺文件返回 (None, None)。"""
    md = SRC_DIR / f"{name}.md"
    if not md.is_file():
        return None, None
    try:
        lines = md.read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return None, None
    head = lines[0] if lines else ""
    cost = float(COST_RE.search(head).group(1)) if COST_RE.search(head) else None
    risk = float(RISK_RE.search(head).group(1)) if RISK_RE.search(head) else None
    return cost, risk


# ---------------------------------------------------------------- 输出

def render_row(name, close, res, cost):
    action_key, sig_type, reason = res["main"]
    label, colorize = ACTIONS[action_key]
    chg = f"{res['pct']:+.2f}%"
    if cost:
        pl = (close / cost - 1) * 100
        pl_s = paint(pl, f"{pl:+.1f}%")
    else:
        pl_s = "-"
    parts = [
        pad(name, 10),
        pad(f"{close:.2f}", 8, "right"),
        pad(paint(res["pct"], chg), 8, "right"),
        pad(pl_s, 8, "right"),
        pad(res["state"], 24),
        pad(colorize(label), 12),
        f"{sig_type} {reason}".strip(),
    ]
    print(" ".join(parts))
    if res["resist"] or res["support"]:
        tips = []
        if res["resist"]:
            tips.append(f"压力{res['resist']:.2f}")
        tips.append(f"支撑{res['support']:.2f}({res['support_src']})")
        print(f"{'':10} {'':8} {'':8} {'':8} {'':24} {'':12}{DIM}{'  '.join(tips)}{RESET}")


def run_check(targets, config):
    """逐标的体检并输出建议表。"""
    print(f"{BOLD}持仓体检（规则优先级 S3破位 > S2动能衰竭 > S1量能异动 > 持有类）{RESET}")
    print(f"{DIM}口径：前复权日K；MACD柱=2×(DIF-DEA)；仅供学习研究，不构成投资建议{RESET}")
    print("-" * 100)
    n_ok = 0
    for name, symbol in targets:
        if not symbol:
            print(f"{pad(name, 10)} {DIM}stocks.json 无代码映射，先运行 python stock.py 同步{RESET}")
            continue
        cost, risk = parse_note_header(name)
        try:
            bars = fetch_kline(symbol, KLINE_COUNT)
        except OSError as e:
            print(f"{pad(name, 10)} 获取失败: {e}")
            continue
        if len(bars) < 70:
            print(f"{pad(name, 10)} 数据不足（{len(bars)}根），跳过")
            continue
        ind = compute_indicators(bars)
        res = evaluate(bars, ind, risk)
        render_row(name, bars[-1]["close"], res, cost)
        n_ok += 1
    print("-" * 100)
    print(f"{DIM}共体检 {n_ok}/{len(targets)} 只；建议动作需人工确认后执行{RESET}")


# ---------------------------------------------------------------- 回测

def run_backtest(targets, horizon):
    """统计各信号历史触发次数与触发后N日涨跌，验证信号方向是否与笔记一致。"""
    print(f"{BOLD}信号回测：统计信号触发后{horizon}个交易日收盘涨跌（前复权）{RESET}")
    print(f"{DIM}卖出类信号后{horizon}日均值为负=方向正确；买入类为正=方向正确；"
          f"持有/观察类不做方向判定{RESET}")
    print("-" * 76)
    merged = {}
    for name, symbol in targets:
        if not symbol:
            continue
        _, risk = parse_note_header(name)
        try:
            bars = fetch_kline(symbol, BT_COUNT)
        except OSError:
            print(f"{pad(name, 10)} 获取失败，跳过")
            continue
        if len(bars) < 80:
            continue
        ind = compute_indicators(bars)
        for i in range(70, len(bars) - horizon):
            key, sig_type, _ = classify(bars, ind, i, risk)
            if key is None:
                continue
            ret = (bars[i + horizon]["close"] / bars[i]["close"] - 1) * 100
            st = merged.setdefault(sig_type, {"key": key, "n": 0, "sum": 0.0, "hit": 0})
            st["n"] += 1
            st["sum"] += ret
            if (key in ("sell", "next", "warn", "nextcut") and ret < 0) or \
               (key in ("buy",) and ret > 0):
                st["hit"] += 1
    if not merged:
        print("无信号触发记录")
        return
    directional = ("sell", "next", "warn", "nextcut", "buy")
    print(f"{pad('信号', 14)}{pad('方向', 10)}{pad('次数', 6, 'right')}"
          f"{pad(f'后{horizon}日均值', 12, 'right')}{pad('方向正确占比', 12, 'right')}")
    for sig_type, st in sorted(merged.items(), key=lambda kv: PRIORITY[kv[1]["key"]]):
        avg = st["sum"] / st["n"]
        rate = f"{st['hit'] / st['n'] * 100:.0f}%" if st["key"] in directional else "-"
        print(f"{pad(sig_type, 14)}{pad(ACTIONS[st['key']][0], 10)}"
              f"{pad(str(st['n']), 6, 'right')}{pad(paint(avg, f'{avg:+.2f}%'), 12, 'right')}"
              f"{pad(rate, 12, 'right')}")
    print("-" * 76)
    print(f"{DIM}回测为历史统计，不构成投资建议{RESET}")


# ---------------------------------------------------------------- 状态机回测

def max_drawdown(equity):
    """净值序列的最大回撤（%）：峰值到谷值的最大跌幅。"""
    peak, dd = equity[0], 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            dd = max(dd, 1 - v / peak)
    return dd * 100


def simulate_symbol(bars, ind, risk_price, cooldown, commission, stamp):
    """单票状态机回测：金叉入场、规则离场，对比一直持有。

    口径：第70日起，MACD柱由负转正（金叉）→ 次日开盘买入；
    卖出类信号（S3破位/S2死叉·动能衰竭/S1放巨量）收盘确认 → 次日开盘卖出；
    离场后 cooldown 日内不入场。净值按逐日收盘计算，佣金双边、印花税仅卖出。
    基准 = 同一首日开盘买入后一直持有到期末。
    """
    n = len(bars)
    first_entry = None
    for i in range(70, n - 1):
        if ind["bar"][i] > 0 and ind["bar"][i - 1] <= 0:
            first_entry = i + 1  # 次日开盘买入
            break
    if first_entry is None:
        return None
    base_px = bars[first_entry]["open"]
    if base_px <= 0:
        return None
    base_equity = [1.0] * first_entry + \
        [bars[i]["close"] / base_px for i in range(first_entry, n)]

    cash, shares, entry_px = 1.0, 0.0, 0.0
    equity = [1.0] * first_entry
    last_exit, pending, trades = -10**9, None, []
    for i in range(first_entry, n):
        if pending is not None:  # 执行前一日收盘挂起的动作（次日开盘成交）
            act, px = pending
            pending = None
            if act == "buy":
                shares = cash * (1 - commission) / px
                cash, entry_px = 0.0, px
            else:
                cash = shares * px * (1 - commission - stamp)
                shares = 0.0
                trades.append(px / entry_px - 1)
                last_exit = i
        equity.append(cash + shares * bars[i]["close"])
        if pending is None:
            if shares > 0:
                key, _, _ = classify(bars, ind, i, risk_price)
                if key in ("sell", "next") and i + 1 < n:
                    pending = ("sell", bars[i + 1]["open"])
            elif i - last_exit >= cooldown and i + 1 < n:
                if ind["bar"][i] > 0 and ind["bar"][i - 1] <= 0:
                    pending = ("buy", bars[i + 1]["open"])
    return {"trades": trades, "ret": equity[-1] - 1,
            "base_ret": base_equity[-1] - 1,
            "dd": max_drawdown(equity), "base_dd": max_drawdown(base_equity)}


def run_simulation(targets, cooldown, commission, stamp):
    """全部自选股的状态机回测汇总：规则离场 vs 一直持有。"""
    print(f"{BOLD}状态机回测：金叉入场（次日开盘）+ 规则离场（卖出信号次日开盘）vs 一直持有{RESET}")
    print(f"{DIM}口径：前复权日K；佣金{commission * 10000:.0f}‱双边、印花税{stamp * 10000:.0f}‱仅卖出；"
          f"离场后{cooldown}日冷却；回撤按逐日净值计算{RESET}")
    print("-" * 100)
    rows = []
    for name, symbol in targets:
        if not symbol:
            continue
        _, risk = parse_note_header(name)
        try:
            bars = fetch_kline(symbol, BT_COUNT)
        except OSError:
            print(f"{pad(name, 10)} 获取失败，跳过")
            continue
        if len(bars) < 90:
            continue
        ind = compute_indicators(bars)
        res = simulate_symbol(bars, ind, risk, cooldown, commission, stamp)
        if res:
            rows.append((name, res))
    if not rows:
        print("无可回测标的（回测期内无金叉入场点）")
        return
    print(f"{pad('标的', 10)}{pad('笔数', 4, 'right')}{pad('胜率', 6, 'right')}"
          f"{pad('策略收益', 10, 'right')}{pad('持有收益', 10, 'right')}"
          f"{pad('策略回撤', 9, 'right')}{pad('持有回撤', 9, 'right')}{pad('回撤改善', 9, 'right')}")
    agg = {"ret": 0.0, "base_ret": 0.0, "dd": 0.0, "base_dd": 0.0,
           "n": 0, "trades": 0, "wins": 0, "dd_better": 0}
    for name, r in rows:
        t = r["trades"]
        win = f"{sum(1 for x in t if x > 0) / len(t) * 100:.0f}%" if t else "-"
        agg["ret"] += r["ret"]; agg["base_ret"] += r["base_ret"]
        agg["dd"] += r["dd"]; agg["base_dd"] += r["base_dd"]
        agg["n"] += 1; agg["trades"] += len(t); agg["wins"] += sum(1 for x in t if x > 0)
        if r["dd"] < r["base_dd"]:
            agg["dd_better"] += 1
        improve = r["base_dd"] - r["dd"]
        print(f"{pad(name, 10)}{pad(str(len(t)), 4, 'right')}{pad(win, 6, 'right')}"
              f"{pad(paint(r['ret'], f'{r['ret'] * 100:+.1f}%'), 10, 'right')}"
              f"{pad(paint(r['base_ret'], f'{r['base_ret'] * 100:+.1f}%'), 10, 'right')}"
              f"{pad(f'{r['dd']:.1f}%', 9, 'right')}{pad(f'{r['base_dd']:.1f}%', 9, 'right')}"
              f"{pad(paint(improve, f'{improve:+.1f}'), 9, 'right')}")
    n = agg["n"]
    avg = lambda k: agg[k] / n
    win_all = f"{agg['wins'] / agg['trades'] * 100:.0f}%" if agg["trades"] else "-"
    print("-" * 100)
    print(f"{pad(f'汇总({n}只)', 10)}{pad(str(agg['trades']), 4, 'right')}{pad(win_all, 6, 'right')}"
          f"{pad(paint(avg('ret'), f'{avg('ret') * 100:+.1f}%'), 10, 'right')}"
          f"{pad(paint(avg('base_ret'), f'{avg('base_ret') * 100:+.1f}%'), 10, 'right')}"
          f"{pad(f'{avg('dd'):.1f}%', 9, 'right')}{pad(f'{avg('base_dd'):.1f}%', 9, 'right')}"
          f"{pad(f'{agg['dd_better']}/{n}只回撤改善', 14, 'right')}")
    print(f"{DIM}回测为历史统计，不构成投资建议{RESET}")


# ---------------------------------------------------------------- 入口

def build_parser():
    ap = argparse.ArgumentParser(
        description="持仓体检：按 src/*.md 笔记提炼的规则输出每日操作建议")
    ap.add_argument("targets", nargs="*", help="股票代码或名称，留空则体检 src/ 全部自选股")
    ap.add_argument("--backtest", action="store_true",
                    help="历史信号统计（信号触发后N日涨跌），不做当日体检")
    ap.add_argument("--horizon", type=int, default=BT_HORIZON,
                    help=f"回测观察窗口（交易日，默认{BT_HORIZON}）")
    ap.add_argument("--sim", action="store_true",
                    help="状态机回测：金叉入场+规则离场 vs 一直持有（比收益与最大回撤）")
    ap.add_argument("--cooldown", type=int, default=3, help="离场后再入场冷却日数（默认3）")
    ap.add_argument("--commission", type=float, default=0.0003, help="佣金率（双边，默认万3）")
    ap.add_argument("--stamp", type=float, default=0.0005, help="印花税率（仅卖出，默认万5）")
    return ap


def main():
    enable_ansi()
    args = build_parser().parse_args()
    config = load_config()
    if args.targets:
        targets = resolve_targets(args.targets, config)
    else:
        targets = watchlist(config)
    if not targets:
        print("src/ 下没有自选股笔记，或 stocks.json 缺少映射")
        sys.exit(1)
    if args.sim:
        run_simulation(targets, args.cooldown, args.commission, args.stamp)
    elif args.backtest:
        run_backtest(targets, args.horizon)
    else:
        run_check(targets, config)


if __name__ == "__main__":
    main()
