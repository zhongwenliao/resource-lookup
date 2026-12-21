#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""投降K线策略：恐慌出清后的均值回归（数据源：腾讯前复权日K，仅标准库，零第三方依赖）

策略思想（公开交易方法的程序化近似，仅供学习研究）:
  「投降K线」指下跌末端恐慌盘集中宣泄、筹码在低位换手的一根K线。它赚的是
  恐慌出清后的修复，不是趋势反转，因此规则强调「超跌 + 恐慌 + 承接确认 + 快进快出」:

  1. 超跌前提  距近20日最高价回撤 >= drop_pct，或连续下跌 >= down_days 日
  2. 恐慌形态  dump（放量大阴线）: 跌幅 <= -big_drop 且收盘位于振幅下部
               shadow（放量长下影）: 下影线 >= 振幅*shadow_min 且收盘位于振幅上半部
  3. 放量      成交量 >= vol_mult * 20日均量
  4. 位置      盘中创近20日新低（恐慌宣泄）
  5. 确认      T+1 不破 T 日最低价，且收盘高于 T 日收盘（避免接飞刀）
  6. 入场      T+1 确认通过后，T+2 开盘买入；开盘涨停/跌停买不进则跳过
  7. 止损      min(T最低, T+1最低) - stop_buffer*ATR；距离过窄按 min_stop_atr*ATR 放宽，
               距离超过 max_stop_pct 放弃
  8. 止盈      达到 tp1*R 减半仓并将止损上移到成本；剩余在 tp2*R 或时间止损离场
  9. 过滤      trend_ma > 0 时要求收盘 >= 该均线（只做长期趋势仍在的急跌）
  10. 资金管理 单笔风险 = 资金 * risk%，按止损距离反推股数（100股整数倍，不加杠杆）

用法:
  python touxiang.py                    回测 src/ 全部自选股（汇总）
  python touxiang.py 600030 万华化学     回测指定标的（含交易明细）
  python touxiang.py 600030 --scan      只扫描最近信号，不回测
  python touxiang.py --scan --csv 投降信号.csv   扫描并导出止损止盈位
  python touxiang.py --full             多标的时也输出完整交易明细
  python touxiang.py --panic-mode dump  只统计放量大阴线（shadow 为长下影，both 为两种）
  python touxiang.py --trend-ma 120     只做收盘在 ma120 上方的急跌
  python touxiang.py --vol-mult 2.5 --drop-pct 15 --tp1 1.5 --tp2 2.5   调参

说明:
  - 前复权日K来自腾讯公开接口；涨停/跌停开盘为近似判断（主板10%/双创20%/北交所30%）
  - 回测按 T+2 开盘成交，未考虑滑点；一字板买不进、跌停卖不出等实盘约束仅做近似处理
  - 回测结果不代表未来收益，仅供学习研究，不构成投资建议。
"""
import argparse
import sys

from zuanqian import (BOLD, DIM, RED, RESET, atr_series, enable_ansi,
                      fetch_kline, fill_position, load_config, pad,
                      print_full_report, resolve_targets, sma_series, summarize,
                      watchlist, write_csv)

WARM = 130          # 预热K线数（覆盖 ma120 与 20 日窗口）
MIN_BARS = 30       # 扫描所需最少K线数
DEFAULT_DAYS = 600  # 默认回测/扫描取多少根日K


# ---------------------------------------------------------------- 指标计算

def compute_indicators(bars, p):
    """返回 dict：atr、vol_ma20、ma120、ma_trend（按 trend_ma 周期，0 时按 120）。"""
    closes = [b["close"] for b in bars]
    return {
        "atr": atr_series(bars, 14),
        "vol_ma20": sma_series([b["vol"] for b in bars], 20),
        "ma120": sma_series(closes, 120),
        "ma_trend": sma_series(closes, p.trend_ma or 120),
    }


# ---------------------------------------------------------------- 信号规则

def capitulation_signal(bars, ind, j, p):
    """判断第 j 根K线是否为投降K线。返回 (信号dict, 未触发原因)。"""
    if j < 20:
        return None, "数据不足"
    b, prev = bars[j], bars[j - 1]
    atr, vma = ind["atr"][j], ind["vol_ma20"][j]
    if not atr or not vma:
        return None, "指标不足"
    if p.trend_ma:
        mt = ind["ma_trend"][j]
        if mt is None or b["close"] < mt:
            return None, f"长期趋势过滤（低于ma{p.trend_ma}）"

    # 1) 超跌前提：距近20日最高价回撤够大，或连续下跌够多
    hi20 = max(x["high"] for x in bars[j - 19:j + 1])
    drawdown = (b["close"] / hi20 - 1) * 100 if hi20 else 0.0
    down_days = 0
    k = j
    while k > 0 and bars[k]["close"] < bars[k - 1]["close"]:
        down_days += 1
        k -= 1
    if drawdown > -p.drop_pct and down_days < p.down_days:
        return None, "未超跌"

    # 2) 恐慌形态：放量大阴线(dump) 或 放量长下影(shadow)
    rng = b["high"] - b["low"]
    if rng <= 0:
        return None, "无振幅"
    chg = (b["close"] / prev["close"] - 1) * 100
    lower = (min(b["open"], b["close"]) - b["low"]) / rng
    close_pos = (b["close"] - b["low"]) / rng
    modes = ("dump", "shadow") if p.panic_mode == "both" else (p.panic_mode,)
    hit = None
    if "dump" in modes and chg <= -p.big_drop and close_pos <= p.dump_close_pos:
        hit = "dump"
    if hit is None and "shadow" in modes and lower >= p.shadow_min \
            and close_pos >= p.shadow_close_pos:
        hit = "shadow"
    if hit is None:
        return None, "非恐慌形态"

    # 3) 放量
    vol_ratio = b["vol"] / vma
    if vol_ratio < p.vol_mult:
        return None, "量能不足"

    # 4) 盘中创近20日新低（与之前19根比较）
    prev_low = min(x["low"] for x in bars[j - 19:j])
    if b["low"] > prev_low:
        return None, "未创阶段新低"

    return {"mode": hit, "low": b["low"], "atr": atr, "chg": chg,
            "drawdown": drawdown, "vol_ratio": vol_ratio,
            "down_days": down_days}, None


def confirmed(bars, j, sig):
    """T+1 确认：不破 T 日最低价，且收盘高于 T 日收盘价。"""
    if j + 1 >= len(bars):
        return False
    nxt = bars[j + 1]
    return nxt["low"] >= sig["low"] and nxt["close"] > bars[j]["close"]


def limit_pct(symbol):
    """涨跌停幅度近似：双创20%，北交所30%，其余10%。"""
    code = symbol[2:] if symbol[:2] in ("sh", "sz", "bj") else symbol
    if code.startswith(("300", "301", "688")):
        return 0.195
    if symbol.startswith("bj") or code.startswith(("8", "4")):
        return 0.295
    return 0.095


def plan_levels(bars, j, sig, entry, p):
    """按 T/T+1 最低价与 ATR 计算止损价与止损距离。"""
    lows = [bars[j]["low"]]
    if j + 1 < len(bars):
        lows.append(bars[j + 1]["low"])
    stop = min(lows) - p.stop_buffer * sig["atr"]
    dist = entry - stop
    if dist < p.min_stop_atr * sig["atr"]:
        dist = p.min_stop_atr * sig["atr"]
        stop = entry - dist
    return stop, dist


# ---------------------------------------------------------------- 回测引擎

def run_backtest(symbol, bars, ind, p):
    """单标的、单持仓的规则化回测。返回 (trades, equity_curve, skipped)。"""
    cash = float(p.capital)
    pos = None
    trades = []
    equity_curve = []
    skipped = 0
    last_exit_bar = -10 ** 9
    n = len(bars)

    def close_trade(i, note):
        nonlocal cash, pos, last_exit_bar
        sell_net = sum(pr * sh - fee for _, pr, sh, _, fee in pos["legs"])
        cost_total = pos["shares0"] * pos["entry"] + pos["buy_fee"]
        pnl = sell_net - cost_total
        trades.append({
            "symbol": symbol,
            "entry_date": pos["entry_date"],
            "exit_date": pos["legs"][-1][0],
            "entry": pos["entry"],
            "exit": pos["legs"][-1][1],
            "shares": pos["shares0"],
            "pnl": pnl,
            "r": pnl / (pos["shares0"] * pos["dist"]) if pos["dist"] > 0 else 0.0,
            "bars": i - pos["entry_bar"],
            "stop": pos["stop"], "tp1": pos["tp1"], "tp2": pos["tp2"],
            "mode": pos["mode"], "note": note,
        })
        pos = None
        last_exit_bar = i

    def sell(i, sh, price, reason):
        nonlocal cash
        proceeds = sh * price
        fee = max(5.0, proceeds * p.commission) + proceeds * p.stamp
        cash += proceeds - fee
        pos["legs"].append((bars[i]["date"], price, sh, reason, fee))
        pos["shares"] -= sh

    for i in range(WARM, n):
        b = bars[i]
        if pos is None:
            j = i - 2  # 信号日 T = 买入日 T+2 往前两根
            if j >= 20 and i - last_exit_bar > p.cooldown:
                sig, _ = capitulation_signal(bars, ind, j, p)
                if sig and confirmed(bars, j, sig):
                    entry = b["open"]
                    lim = limit_pct(symbol)
                    prev_c = bars[j + 1]["close"]
                    if entry >= prev_c * (1 + lim) or entry <= prev_c * (1 - lim):
                        skipped += 1  # 涨停/跌停开盘买不进
                    else:
                        atr = sig["atr"]
                        stop, dist = plan_levels(bars, j, sig, entry, p)
                        if entry <= stop or dist / entry > p.max_stop_pct / 100:
                            skipped += 1  # 止损过宽，放弃
                        else:
                            shares = int(cash * p.risk / 100 / dist / 100) * 100
                            if shares * entry > cash:
                                shares = int(cash / entry / 100) * 100
                            if shares < 100:
                                skipped += 1  # 资金不足一手
                            else:
                                cost = shares * entry
                                fee = max(5.0, cost * p.commission)
                                cash -= cost + fee
                                pos = {
                                    "entry_bar": i, "entry_date": b["date"],
                                    "entry": entry, "stop": stop, "dist": dist,
                                    "shares0": shares, "shares": shares,
                                    "tp1": entry + p.tp1 * dist,
                                    "tp2": entry + p.tp2 * dist,
                                    "tp1_done": False, "buy_fee": fee,
                                    "legs": [], "mode": sig["mode"],
                                }
        elif i > pos["entry_bar"]:  # T+1：买入当根不动作
            exited = False
            if b["open"] <= pos["stop"]:
                sell(i, pos["shares"], b["open"], "止损(跳空)")
                exited = True
            elif b["low"] <= pos["stop"]:
                sell(i, pos["shares"], pos["stop"],
                     "保本止损" if pos["tp1_done"] else "止损")
                exited = True
            if not exited and pos["shares"] > 0:
                if not pos["tp1_done"] and b["high"] >= pos["tp1"]:
                    half = (pos["shares"] // 2) // 100 * 100
                    if half >= 100 and pos["shares"] - half >= 100:
                        sell(i, half, pos["tp1"], f"止盈{p.tp1:g}R减半")
                        pos["stop"] = max(pos["stop"], pos["entry"])
                        pos["tp1_done"] = True
                    else:
                        sell(i, pos["shares"], pos["tp1"], f"止盈{p.tp1:g}R")
                if pos["shares"] > 0 and pos["tp1_done"] and b["low"] <= pos["stop"]:
                    sell(i, pos["shares"], pos["stop"], "保本止损")
                elif pos["shares"] > 0 and pos["tp1_done"] and b["high"] >= pos["tp2"]:
                    sell(i, pos["shares"], pos["tp2"], f"止盈{p.tp2:g}R")
                elif pos["shares"] > 0 and i - pos["entry_bar"] >= p.max_hold:
                    sell(i, pos["shares"], b["close"], "时间止损")
            if pos and pos["shares"] <= 0:
                close_trade(i, "；".join(lg[3] for lg in pos["legs"]))
        equity_curve.append(cash + (pos["shares"] * b["close"] if pos else 0.0))

    if pos:  # 数据结束强制平仓，保证统计完整
        i = n - 1
        sell(i, pos["shares"], bars[i]["close"], "回测结束平仓")
        close_trade(i, "回测结束平仓")
        equity_curve[-1] = cash
    return trades, equity_curve, skipped


# ---------------------------------------------------------------- 输出

def trade_stats(trades):
    """交易子集的胜率/平均R/盈亏比/净盈亏。"""
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    return {
        "n": len(trades),
        "win_rate": len(wins) / len(trades) * 100 if trades else 0.0,
        "avg_r": sum(t["r"] for t in trades) / len(trades) if trades else 0.0,
        "pf": gw / gl if gl > 0 else float("inf"),
        "pnl": sum(t["pnl"] for t in trades),
    }


def print_mode_stats(trades):
    """按形态（放量大阴/长下影）分别打印统计。"""
    if not trades:
        return
    parts = []
    for mode, label in (("dump", "放量大阴"), ("shadow", "长下影")):
        ts = [t for t in trades if t.get("mode") == mode]
        if not ts:
            continue
        s = trade_stats(ts)
        pf = f"{s['pf']:.2f}" if s["pf"] != float("inf") else "∞"
        parts.append(f"{label} {s['n']}笔 胜率{s['win_rate']:.0f}% "
                     f"平均R{s['avg_r']:+.2f} 盈亏比{pf}")
    if parts:
        print(DIM + "  按形态: " + "；".join(parts) + RESET)


# ---------------------------------------------------------------- 信号扫描

def scan_symbol(name, symbol, p):
    """扫描最近3个交易日的投降K线信号，打印并返回一行结果（供CSV导出）。"""
    row = {"名称": name, "代码": symbol, "状态": "", "信号日": "", "形态": "",
           "收盘价": "", "跌幅%": "", "量比": "", "回撤%": "", "买入参考": "",
           "止损价": "", "止盈1价": "", "止盈2价": "", "止损距离%": "",
           "建议股数": "", "仓位%": "", "趋势": "", "ATR%": "", "说明": ""}
    try:
        bars = fetch_kline(symbol, p.days)
    except OSError as e:
        print(f"{pad(name, 10)} {pad(symbol, 9)} 获取失败: {e}")
        row["状态"], row["说明"] = "获取失败", str(e)
        return row
    if len(bars) < MIN_BARS:
        print(f"{pad(name, 10)} {pad(symbol, 9)} 数据不足（{len(bars)}根）")
        row["状态"], row["说明"] = "数据不足", f"仅{len(bars)}根K线"
        return row

    ind = compute_indicators(bars, p)
    n = len(bars)
    last = bars[-1]
    atr = ind["atr"][-1] or 0.0
    atr_pct = atr / last["close"] * 100 if atr else 0.0
    ma120 = ind["ma120"][-1]
    if ma120 is None:
        trend = "—"
    else:
        trend = "长期多头" if last["close"] >= ma120 else "长期弱势"
    close_s = f"{last['close']:.2f}"
    row.update({"信号日": last["date"], "收盘价": round(last["close"], 2),
                "趋势": trend, "ATR%": round(atr_pct, 1)})
    head = (f"{pad(name, 10)} {pad(symbol, 9)} {pad(close_s, 8, 'right')} "
            f"趋势:{trend:<6} ATR%:{atr_pct:.1f}  ")

    found = []
    for j in range(max(20, n - 3), n):
        sig, _ = capitulation_signal(bars, ind, j, p)
        if sig:
            found.append((j, sig))

    chosen = None
    for j, sig in reversed(found):
        if j == n - 1:
            chosen = (j, sig, "待确认")
            break
        if j == n - 2:
            chosen = (j, sig, "已确认待买" if confirmed(bars, j, sig) else "确认失败")
            break
    if chosen is None and found:
        j, sig = found[-1]
        chosen = (j, sig, "已过买点")

    if chosen is None:
        _, reason = capitulation_signal(bars, ind, n - 1, p)
        print(head + DIM + f"无信号（{reason}）" + RESET)
        row["状态"], row["说明"] = "无信号", reason
        return row

    j, sig, status = chosen
    mode_txt = "放量大阴" if sig["mode"] == "dump" else "长下影"
    date_txt = bars[j]["date"]
    row.update({"信号日": date_txt, "形态": mode_txt,
                "跌幅%": round(sig["chg"], 1), "量比": round(sig["vol_ratio"], 2),
                "回撤%": round(sig["drawdown"], 1)})

    if status == "确认失败":
        print(head + f"信号@{date_txt} {mode_txt} 跌幅{sig['chg']:+.1f}% "
                     f"量比{sig['vol_ratio']:.1f} " + DIM + "确认失败（T+1破低或未收高），放弃" + RESET)
        row["状态"], row["说明"] = status, "T+1未确认，放弃"
        return row

    if status == "待确认":
        entry = bars[j]["close"]
        note = "次日不破低点且收高后，再次日开盘买入"
    elif status == "已确认待买":
        entry = bars[-1]["close"]
        note = "T+1确认通过，次日开盘买入"
    else:  # 已过买点
        entry = bars[j + 2]["open"] if j + 2 < n else bars[-1]["close"]
        note = "买点已过，仅作复盘参考"

    stop, dist = plan_levels(bars, j, sig, entry, p)
    tp1, tp2 = entry + p.tp1 * dist, entry + p.tp2 * dist
    too_wide = dist / entry > p.max_stop_pct / 100 if entry > 0 else False
    color = RED if status in ("待确认", "已确认待买") else DIM
    print(head + color + f"{status}@{date_txt} {mode_txt} " + RESET
          + f"跌幅{sig['chg']:+.1f}% 量比{sig['vol_ratio']:.1f} 回撤{sig['drawdown']:.1f}% "
            f"参考{entry:.2f} → 止损 {stop:.2f} / 止盈1 {tp1:.2f} / 止盈2 {tp2:.2f}")
    row.update({"状态": status, "买入参考": round(entry, 2),
                "止损价": round(stop, 2), "止盈1价": round(tp1, 2),
                "止盈2价": round(tp2, 2),
                "止损距离%": round(dist / entry * 100, 1) if entry > 0 else "",
                "说明": note})
    fill_position(row, entry, dist, p)
    if too_wide:
        row["说明"] = f"止损距离超{p.max_stop_pct:g}%上限，按规则放弃"
    return row


# ---------------------------------------------------------------- 入口

def build_parser():
    ap = argparse.ArgumentParser(description="投降K线策略·恐慌出清后的均值回归（腾讯前复权日K）")
    ap.add_argument("targets", nargs="*", help="股票代码或名称，留空则回测 src/ 全部自选股")
    ap.add_argument("--scan", action="store_true", help="只扫描最近信号，不回测")
    ap.add_argument("--csv", metavar="FILE", help="扫描结果导出CSV（配合 --scan）")
    ap.add_argument("--full", action="store_true", help="多标的时也输出完整交易明细")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help="回测/扫描取多少根日K（默认600）")
    ap.add_argument("--panic-mode", choices=("both", "dump", "shadow"), default="both",
                    help="恐慌形态：both/dump(放量大阴)/shadow(长下影)（默认both）")
    ap.add_argument("--drop-pct", type=float, default=12.0,
                    help="距近20日最高价回撤下限%%（默认12）")
    ap.add_argument("--down-days", type=int, default=3, help="连续下跌天数下限（默认3）")
    ap.add_argument("--big-drop", type=float, default=4.0, help="放量大阴线跌幅下限%%（默认4）")
    ap.add_argument("--dump-close-pos", type=float, default=0.35,
                    help="大阴线收盘位置上限（0=最低,1=最高，默认0.35）")
    ap.add_argument("--shadow-min", type=float, default=0.45,
                    help="长下影线占振幅下限（默认0.45）")
    ap.add_argument("--shadow-close-pos", type=float, default=0.5,
                    help="长下影收盘位置下限（默认0.5）")
    ap.add_argument("--vol-mult", type=float, default=2.0,
                    help="放量倍数 = 成交量/20日均量（默认2.0）")
    ap.add_argument("--trend-ma", type=int, default=0,
                    help="长期趋势过滤均线周期（0=不过滤，如120/250）")
    ap.add_argument("--capital", type=float, default=1_000_000, help="初始资金（默认100万）")
    ap.add_argument("--risk", type=float, default=1.0, help="单笔风险占资金%%（默认1.0）")
    ap.add_argument("--commission", type=float, default=0.0003, help="佣金率（双边，默认万3）")
    ap.add_argument("--stamp", type=float, default=0.0005, help="印花税率（仅卖出，默认万5）")
    ap.add_argument("--tp1", type=float, default=1.5, help="第一止盈R倍数，减半仓（默认1.5）")
    ap.add_argument("--tp2", type=float, default=2.5, help="第二止盈R倍数（默认2.5）")
    ap.add_argument("--stop-buffer", type=float, default=0.3,
                    help="止损低于T/T+1最低价的ATR缓冲（默认0.3）")
    ap.add_argument("--min-stop-atr", type=float, default=1.0,
                    help="最小止损距离 = 倍数*ATR（默认1.0）")
    ap.add_argument("--max-stop-pct", type=float, default=8.0,
                    help="止损距离占现价上限%%（默认8）")
    ap.add_argument("--max-hold", type=int, default=10, help="最长持仓K线数（默认10）")
    ap.add_argument("--cooldown", type=int, default=5, help="平仓后冷却K线数（默认5）")
    return ap


def main():
    enable_ansi()
    p = build_parser().parse_args()
    config = load_config()

    if p.targets:
        targets = resolve_targets(p.targets, config)
    else:
        targets = watchlist(config)
    valid = [(n, s) for n, s in targets if s]
    for n, s in targets:
        if not s:
            print(DIM + f"未找到: {n}（可在 stocks.json 中补充代码映射）" + RESET)
    if not valid:
        print("没有可处理的标的")
        return 1

    if p.scan or p.csv:
        if not p.scan:
            print(DIM + "未指定 --scan，按信号扫描模式输出" + RESET)
        print(BOLD + "投降K线信号扫描（最近3个交易日）" + RESET)
        rows = []
        for name, sym in valid:
            r = scan_symbol(name, sym, p)
            if r:
                rows.append(r)
        if p.csv:
            write_csv(p.csv, rows)
        return 0

    results = []
    for name, sym in valid:
        try:
            bars = fetch_kline(sym, p.days)
        except OSError as e:
            print(DIM + f"{name} {sym} 获取失败: {e}" + RESET)
            continue
        if len(bars) < WARM + 30:
            print(DIM + f"{name} {sym} 数据不足（{len(bars)}根），跳过" + RESET)
            continue
        ind = compute_indicators(bars, p)
        trades, eq, skipped = run_backtest(sym, bars, ind, p)
        st = summarize(trades, eq, bars, WARM, p, skipped)
        results.append((name, sym, st))
        if len(results) == 1 or p.full:
            print_full_report(name, sym, st)
            print_mode_stats(st["trades"])

    if len(results) > 1:
        print(BOLD + "\n投降K线回测汇总（参数: "
              f"mode={p.panic_mode} drop={p.drop_pct:g}% vol={p.vol_mult:g} "
              f"tp={p.tp1:g}R/{p.tp2:g}R hold≤{p.max_hold}）" + RESET)
        header = ("名称", "代码", "交易", "胜率", "平均R", "盈亏比", "总收益", "回撤", "基准")
        widths = [10, 9, 4, 5, 7, 6, 8, 7, 8]
        print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
        for name, sym, st in results:
            print(DIM + " ".join([
                pad(name, widths[0]), pad(sym, widths[1]),
                pad(str(st["n"]), widths[2], "right"),
                pad(f"{st['win_rate']:.0f}%", widths[3], "right"),
                pad(f"{st['avg_r']:+.2f}", widths[4], "right"),
                pad(f"{st['pf']:.2f}" if st["pf"] != float("inf") else "∞",
                    widths[5], "right"),
                pad(f"{st['total_ret']:+.1f}%", widths[6], "right"),
                pad(f"{st['max_dd']:.1f}%", widths[7], "right"),
                pad(f"{st['bench']:+.1f}%", widths[8], "right"),
            ]) + RESET)
    elif not results:
        print("没有可回测的数据")
        return 1

    print(DIM + "\n提示: 投降K线赚的是恐慌出清后的修复，回测不代表未来收益，仅供学习研究。" + RESET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
