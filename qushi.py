#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""趋势跟随·回调上车与吊灯止损（数据源：腾讯财经日K接口，仅用标准库，零第三方依赖）

与 zuanqian.py 的「横盘突破」互补：不等箱体形成，在已确认的趋势中趁回调上车，
用吊灯跟踪止损让利润奔跑，专吃大趋势。数据获取与指标计算复用 zuanqian 的公共函数。

策略规则（全部可参数化）:
  1. 趋势确认  EMA快 > EMA慢 且 收盘 > EMA慢（日线多头排列）
  2. 回调到位  最近 pull_age 根K线（含信号日）最低价触及 EMA快（允许 pull_tol% 容差），
              且较低点前 pull_look 根内最高收盘回撤至少 pull_min%（真回调，非贴线爬升）
  3. 企稳确认  信号日收阳、收盘站回 EMA快 且收盘高于昨收，且收盘距 EMA 不超过
              max_ext%（默认 5，避免把追高当回调企稳；0=不限制）
  4. 波动过滤  ATR占比超过 atr_max% 不做
  5. 入场      信号次日开盘价买入（计入滑点；一字涨停无法买入则顺延放弃）
  6. 初始止损  入场价 - stop_atr*ATR
  7. 跟踪止损  吊灯 = 入场后最高收盘 - trail_atr*ATR，只上移不下移
               （用截至昨日数据计算，避免未来函数）
  8. 离场      触发跟踪止损，或收盘跌破 EMA快（默认需连续 ema_exit_confirm 根且跌破
              幅度超过 ema_exit_buf%，避免单日毛刺把趋势单切碎；ema_exit_confirm=0
              关闭 EMA 离场，只留吊灯）；无固定止盈、无时间止损，让利润奔跑
  9. 资金管理  单笔风险 = 资金 * risk%，按止损距离反推股数（100股整数倍，不加杠杆）
 10. 成交约束  成交价计滑点；一字涨停无法买入/一字跌停无法卖出（顺延至下一日开盘）

用法:
  python qushi.py                    回测 src/ 全部自选股（汇总）
  python qushi.py 600030 万华化学     回测指定标的（含交易明细）
  python qushi.py 600030 --scan      只扫描最近信号，不回测
  python qushi.py --scan --csv 趋势信号.csv   扫描并导出CSV
  python qushi.py --csv 回测交易.csv  回测并导出逐笔明细
  python qushi.py --full             多标的时也输出完整交易明细
  python qushi.py --trail-atr 4 --stop-atr 3 --risk 0.5   调参

说明:
  - 趋势跟随胜率偏低（40%上下）靠大赢家盈利，评估看盈亏比与平均R，不要只看胜率；
  - 日K默认使用本地缓存 .kline_cache（1 小时有效，--no-cache 强制回源）；
  - 前复权日线数据来自腾讯公开接口；回测结果不代表未来收益，仅供学习研究。
"""
import argparse
import csv
import json
import sys
import time
from pathlib import Path

from zuanqian import (BOLD, DIM, RED, RESET, atr_series, ema_series, enable_ansi,
                      fetch_kline, fill_position, load_config, pad,
                      print_full_report, print_summary_row, resolve_targets,
                      sma_series, summarize, watchlist)

ROOT = Path(__file__).resolve().parent
KLINE_CACHE = ROOT / ".kline_cache"   # 本地K线缓存（已 gitignore）
KLINE_CACHE_TTL = 3600                # 缓存有效期（秒）


# ---------------------------------------------------------------- 数据缓存

def cache_path(symbol, count):
    return KLINE_CACHE / f"qushi_{symbol}_{count}.json"


def fetch_kline_cached(symbol, count, use_cache=True):
    """带本地缓存的日K（前复权）：缓存未过期直接读盘，避免全市场扫描反复拉接口。
    仅缓存成功结果；损坏/过期缓存自动回源刷新。"""
    path = cache_path(symbol, count)
    if use_cache and path.exists():
        try:
            obj = json.loads(path.read_text("utf-8"))
            if time.time() - obj.get("ts", 0) <= KLINE_CACHE_TTL and obj.get("bars"):
                return obj["bars"]
        except (OSError, ValueError, KeyError):
            pass
    bars = fetch_kline(symbol, count)
    if use_cache and bars:
        try:
            KLINE_CACHE.mkdir(exist_ok=True)
            path.write_text(json.dumps({"ts": time.time(), "symbol": symbol,
                                        "bars": bars}, ensure_ascii=False),
                            encoding="utf-8")
        except OSError:
            pass
    return bars


# ---------------------------------------------------------------- 指标计算

def compute_indicators(bars, p):
    closes = [b["close"] for b in bars]
    return {
        "ema": ema_series(closes, p.ema),
        "trend_ema": ema_series(closes, p.trend_ema),
        "atr": atr_series(bars, 14),
        "vol_ma": sma_series([b["vol"] for b in bars], 20),
    }


# ---------------------------------------------------------------- 信号规则

def check_signal(bars, ind, j, p):
    """判断第 j 根K线收盘是否触发回调企稳信号。返回 (信号dict, 未触发原因)。"""
    b = bars[j]
    ema = ind["ema"][j]
    tema = ind["trend_ema"][j]
    if ema is None or tema is None:
        return None, "指标未就绪"
    if not (ema > tema and b["close"] > tema):
        return None, "趋势未确认（非多头排列）"
    atr = ind["atr"][j]
    if not atr or atr / b["close"] > p.atr_max / 100:
        return None, "波动过大（不做）"
    lo = max(0, j - p.pull_age + 1)
    lowest = min(x["low"] for x in bars[lo:j + 1])
    if lowest > ema * (1 + p.pull_tol / 100):
        return None, "未回调到均线附近"
    hi_ref = max(x["close"] for x in bars[max(0, j - p.pull_look):j])
    if lowest > hi_ref * (1 - p.pull_min / 100):
        return None, "回调幅度不足"
    if b["close"] <= b["open"]:
        return None, "未企稳（非阳线）"
    if b["close"] < ema:
        return None, "收盘仍在均线下方"
    if p.max_ext and (b["close"] - ema) / ema * 100 > p.max_ext:
        return None, f"追高（收盘高于EMA{p.ema}超过{p.max_ext:g}%）"
    if j > 0 and b["close"] <= bars[j - 1]["close"]:
        return None, "收盘未回升"
    return {"pull_low": lowest}, None


# ---------------------------------------------------------------- 成交约束

def limit_pct(symbol):
    """涨跌停幅度: 创业板(30)/科创板(68) 20%，北交所 30%，其余 10%（ST 不单独区分）。"""
    code = symbol[2:]
    if code.startswith(("30", "68")):
        return 0.20
    if symbol.startswith("bj"):
        return 0.30
    return 0.10


def is_limit_locked(b, prev_close, symbol, direction):
    """一字板无法成交: direction='up' 涨停一字（今开=最高=最低且接近涨停），
    'down' 跌停一字。返回 True 表示当日无法成交。"""
    if not prev_close or prev_close <= 0:
        return False
    pct = limit_pct(symbol)
    lim = round(prev_close * (1 + (pct if direction == "up" else -pct)), 2)
    return (b["high"] == b["low"]
            and abs(b["close"] - lim) <= max(0.01, prev_close * 0.002))


def _entry_exec_price(b, prev_close, symbol, p):
    """买入成交价: 次日开盘 + 滑点；一字涨停无法买入返回 None。"""
    if is_limit_locked(b, prev_close, symbol, "up"):
        return None
    px = b["open"] * (1 + p.slippage)
    lim = round(prev_close * (1 + limit_pct(symbol)), 2) if prev_close else 0
    if lim and px > lim:
        px = lim
    return px


def _exit_exec_price(price, prev_close, symbol, p):
    """卖出成交价: 扣减滑点，且不低于当日跌停价（跌停一字由调用方顺延）。"""
    px = price * (1 - p.slippage)
    if prev_close:
        lim = round(prev_close * (1 - limit_pct(symbol)), 2)
        if px < lim:
            px = lim
    return px


# ---------------------------------------------------------------- 回测引擎

def run_backtest(symbol, bars, ind, p):
    """单标的、单持仓的趋势跟随回测。返回 (trades, equity_curve, skipped)。"""
    cash = float(p.capital)
    pos = None
    trades = []
    equity_curve = []
    skipped = 0
    blocked_buy = 0
    blocked_sell = 0
    last_exit_bar = -10 ** 9
    n = len(bars)
    warm = max(p.trend_ema + 10, 70)
    ema_below = 0          # 收盘跌破 EMA 的连续根数（ema_exit_confirm 用）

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
            "note": note,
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

    for i in range(warm, n):
        b = bars[i]
        pc = bars[i - 1]["close"] if i > 0 else 0.0
        if pos is None:
            j = i - 1  # 昨收触发信号 -> 今开入场
            if j >= warm and i - last_exit_bar > p.cooldown:
                sig, _ = check_signal(bars, ind, j, p)
                if sig:
                    atr = ind["atr"][j]
                    entry = _entry_exec_price(b, pc, symbol, p)
                    if entry is None:
                        blocked_buy += 1      # 一字涨停买不到 → 放弃本次
                    else:
                        stop = entry - p.stop_atr * atr
                        dist = entry - stop
                        if dist / entry > p.max_stop_pct / 100:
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
                                    "hi_close": entry,  # 入场后最高收盘（吊灯基准）
                                    "buy_fee": fee, "legs": [],
                                    "exit_pending": None,
                                }
                                ema_below = 0
        elif i > pos["entry_bar"]:  # T+1：买入当根不动作
            exited = False
            # 前一日跌停封死未卖出 → 今日开盘继续尝试（仍封死则继续顺延）
            if pos["exit_pending"]:
                if is_limit_locked(b, pc, symbol, "down"):
                    blocked_sell += 1
                else:
                    sell(i, pos["shares"], _exit_exec_price(b["open"], pc, symbol, p),
                         pos["exit_pending"])
                    pos["exit_pending"] = None
                    exited = True
            if not exited:
                atr_prev = ind["atr"][i - 1] or ind["atr"][i]
                if atr_prev:  # 吊灯止损：用截至昨日的最高收盘上移（避免未来函数）
                    pos["stop"] = max(pos["stop"], pos["hi_close"] - p.trail_atr * atr_prev)
                if b["open"] <= pos["stop"]:
                    if is_limit_locked(b, pc, symbol, "down"):
                        pos["exit_pending"] = "止损(跳空)"
                        blocked_sell += 1
                    else:
                        sell(i, pos["shares"], _exit_exec_price(b["open"], pc, symbol, p),
                             "止损(跳空)")
                        exited = True
                elif b["low"] <= pos["stop"]:
                    if is_limit_locked(b, pc, symbol, "down"):
                        pos["exit_pending"] = ("吊灯跟踪止损"
                                               if pos["stop"] > pos["entry"] else "止损")
                        blocked_sell += 1
                    else:
                        sell(i, pos["shares"], _exit_exec_price(pos["stop"], pc, symbol, p),
                             "吊灯跟踪止损" if pos["stop"] > pos["entry"] else "止损")
                        exited = True
            if not exited and pos["shares"] > 0:
                pos["hi_close"] = max(pos["hi_close"], b["close"])
                ema_i = ind["ema"][i]
                if ema_i is not None:
                    below = b["close"] < ema_i * (1 - p.ema_exit_buf / 100)
                    ema_below = ema_below + 1 if below else 0
                    if (p.ema_exit_confirm > 0
                            and ema_below >= p.ema_exit_confirm
                            and b["close"] < ema_i):
                        if is_limit_locked(b, pc, symbol, "down"):
                            pos["exit_pending"] = f"EMA{p.ema}跟踪离场"
                            blocked_sell += 1
                        else:
                            sell(i, pos["shares"],
                                 _exit_exec_price(b["close"], pc, symbol, p),
                                 f"EMA{p.ema}跟踪离场")
            if pos and pos["shares"] <= 0:
                close_trade(i, "；".join(lg[3] for lg in pos["legs"]))
        equity_curve.append(cash + (pos["shares"] * b["close"] if pos else 0.0))

    if pos:  # 数据结束强制平仓，保证统计完整
        i = n - 1
        sell(i, pos["shares"], bars[i]["close"], "回测结束平仓")
        close_trade(i, "回测结束平仓")
        equity_curve[-1] = cash
    return trades, equity_curve, skipped, blocked_buy, blocked_sell


# ---------------------------------------------------------------- 信号扫描

def scan_symbol(name, symbol, p):
    """扫描最近 lookback 个交易日的回调企稳信号，打印止损参考并返回一行结果（供CSV导出）。"""
    row = {"名称": name, "代码": symbol, "状态": "", "信号日": "", "收盘价": "",
           "触发价": "", "止损价": "", "止损距离%": "",
           "建议股数": "", "仓位%": "", "趋势": "", "ATR%": "", "说明": ""}
    try:
        bars = fetch_kline_cached(symbol, p.days, not p.no_cache)
    except OSError as e:
        print(f"{pad(name, 10)} {pad(symbol, 9)} 获取失败: {e}")
        row["状态"], row["说明"] = "获取失败", str(e)
        return row
    warm = max(p.trend_ema + 10, 70)
    if len(bars) < warm:
        print(f"{pad(name, 10)} {pad(symbol, 9)} 数据不足（{len(bars)}根）")
        row["状态"], row["说明"] = "数据不足", f"仅{len(bars)}根K线"
        return row
    ind = compute_indicators(bars, p)
    n = len(bars)
    last = bars[-1]
    atr = ind["atr"][-1] or 0.0
    ema = ind["ema"][-1]
    tema = ind["trend_ema"][-1]
    up = ema is not None and tema is not None and ema > tema and last["close"] > tema
    trend = "多头" if up else "空/震荡"
    atr_pct = atr / last["close"] * 100 if atr else 0.0
    row.update({"信号日": last["date"], "收盘价": round(last["close"], 2),
                "趋势": trend, "ATR%": round(atr_pct, 1)})
    close_s = f"{last['close']:.2f}"
    head = (f"{pad(name, 10)} {pad(symbol, 9)} {pad(close_s, 8, 'right')} "
            f"趋势:{trend:<5} ATR%:{atr_pct:.1f}  ")

    found = None
    for j in range(max(warm, n - max(1, p.lookback)), n):
        sig, _ = check_signal(bars, ind, j, p)
        if sig:
            found = (j, sig)

    if found:
        j, _ = found
        atr_j = ind["atr"][j]
        entry = bars[j + 1]["open"] if j + 1 < n else last["close"]  # 次日开盘买入
        stop = entry - p.stop_atr * atr_j
        dist = entry - stop
        print(head + f"{RED}信号@{bars[j]['date']}{RESET} "
                     f"买入参考{entry:.2f} → 初始止损 {stop:.2f} "
                     f"（吊灯{p.trail_atr:g}ATR跟踪，收盘跌破EMA{p.ema}离场）")
        row.update({"状态": "回调企稳", "信号日": bars[j]["date"], "触发价": round(entry, 2),
                    "止损价": round(stop, 2), "止损距离%": round(dist / entry * 100, 1),
                    "说明": f"吊灯{p.trail_atr:g}ATR跟踪，收盘跌破EMA{p.ema}离场"})
        if dist / entry > p.max_stop_pct / 100:
            row["说明"] = f"止损距离超{p.max_stop_pct:g}%上限，按规则放弃"
        else:
            fill_position(row, entry, dist, p)
    elif up and ema is not None:
        gap = (last["close"] - ema) / ema * 100
        tip = f"（现价高于均线{gap:+.1f}%）" if gap > p.pull_tol else ""
        print(head + DIM + f"趋势多头，等回调至EMA{p.ema}≈{ema:.2f}附近企稳{tip}" + RESET)
        row["状态"] = "等待回调"
        row["说明"] = f"EMA{p.ema}参考位{ema:.2f}，回调触及且收阳站回可关注"
    else:
        _, reason = check_signal(bars, ind, n - 1, p)
        print(head + DIM + f"无信号（{reason}）" + RESET)
        row["状态"], row["说明"] = "无信号", reason
    return row


# ---------------------------------------------------------------- CSV 导出

def write_rows_csv(path, rows, fieldnames=None):
    """导出 CSV（utf-8-sig 带 BOM，Excel 直接打开）；无数据时也写表头。"""
    if not rows and not fieldnames:
        print("没有可导出的数据")
        return
    fields = fieldnames or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"\n已导出 {len(rows)} 条 → {path}")


def trade_rows(results):
    """把回测结果展开为逐笔交易行（供 --csv 导出）。"""
    rows = []
    for name, sym, st in results:
        for k, t in enumerate(st["trades"], 1):
            rows.append({
                "名称": name, "代码": sym, "序号": k,
                "买入日": t["entry_date"], "卖出日": t["exit_date"],
                "买入价": round(t["entry"], 2), "卖出价": round(t["exit"], 2),
                "股数": t["shares"], "净盈亏": round(t["pnl"], 0),
                "R": round(t["r"], 2), "天": t["bars"], "出场": t["note"],
            })
    return rows


TRADE_FIELDS = ["名称", "代码", "序号", "买入日", "卖出日", "买入价", "卖出价",
                "股数", "净盈亏", "R", "天", "出场"]


# ---------------------------------------------------------------- 汇总

def print_portfolio_total(results):
    """多标的回测汇总：逐只明细行 + 合计行（等权资金、合计净盈亏/平均R/正收益占比）。"""
    if not results:
        return
    header = ("名称", "代码", "交易", "胜率", "平均R", "盈亏比", "总收益", "回撤", "基准")
    widths = [10, 9, 4, 5, 7, 6, 8, 7, 8]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    for name, sym, st in results:
        print_summary_row(name, sym, st)
    trades = [t for _, _, st in results for t in st["trades"]]
    n = len(trades)
    if not n:
        return
    wins = [t for t in trades if t["pnl"] > 0]
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in trades if t["pnl"] <= 0)
    avg_r = sum(t["r"] for t in trades) / n
    pf = f"{gw / gl:.2f}" if gl > 0 else "∞"
    pos_ratio = sum(1 for _, _, st in results if st["total_ret"] > 0) / len(results) * 100
    total_pnl = sum(t["pnl"] for t in trades)
    print(DIM + "─" * 76 + RESET)
    print(f"合计  {len(results)} 只 · {n} 笔 · 胜率 {len(wins) / n * 100:.1f}% · "
          f"平均R {avg_r:+.2f} · 盈亏比 {pf} · "
          f"净盈亏 {total_pnl:+,.0f} · 正收益标的 {pos_ratio:.0f}%")


# ---------------------------------------------------------------- 入口

def build_parser():
    ap = argparse.ArgumentParser(description="趋势跟随·回调上车与吊灯止损（腾讯日K数据）")
    ap.add_argument("targets", nargs="*", help="股票代码或名称，留空则回测 src/ 全部自选股")
    ap.add_argument("--scan", action="store_true",
                    help="只扫描最近信号，不回测（默认自选股，加 --all 全市场）")
    ap.add_argument("--watchlist", action="store_true",
                    help="只检查自选股（src/*.md 经 stocks.json 映射，默认行为，保留兼容）")
    ap.add_argument("--all", action="store_true",
                    help="扫描/回测全市场（东财列表→腾讯备用，预筛后多线程）")
    ap.add_argument("--full", action="store_true", help="多标的时也输出完整交易明细")
    ap.add_argument("--csv", metavar="FILE", help="结果导出CSV（扫描=信号，回测=逐笔明细）")
    ap.add_argument("--no-cache", action="store_true", help="不使用本地K线缓存（默认缓存1小时）")
    ap.add_argument("--days", type=int, default=600, help="回测/扫描取多少根日K（默认600）")
    ap.add_argument("--capital", type=float, default=1_000_000, help="初始资金（默认100万）")
    ap.add_argument("--risk", type=float, default=1.0, help="单笔风险占资金%%（默认1.0）")
    ap.add_argument("--commission", type=float, default=0.0003, help="佣金率（双边，默认万3）")
    ap.add_argument("--stamp", type=float, default=0.0005, help="印花税率（仅卖出，默认万5）")
    ap.add_argument("--slippage", type=float, default=0.0005, help="单边滑点（默认万5）")
    ap.add_argument("--ema", type=int, default=20, help="回调参考/跟踪离场EMA周期（默认20）")
    ap.add_argument("--trend-ema", type=int, default=60, help="趋势确认EMA周期（默认60）")
    ap.add_argument("--pull-age", type=int, default=5, help="回调发生在最近几根K线内（默认5）")
    ap.add_argument("--pull-tol", type=float, default=1.0, help="回调触及EMA的容差%%（默认1.0）")
    ap.add_argument("--pull-look", type=int, default=20, help="回调参照的高点回看窗口（默认20）")
    ap.add_argument("--pull-min", type=float, default=1.5, help="低点较高点回撤下限%%（默认1.5）")
    ap.add_argument("--max-ext", type=float, default=5.0,
                    help="信号日收盘距EMA上限%%（默认5，防追高；0=不限制）")
    ap.add_argument("--stop-atr", type=float, default=2.5,
                    help="初始止损 = 入场价-倍数*ATR（默认2.5）")
    ap.add_argument("--trail-atr", type=float, default=3.0,
                    help="吊灯跟踪止损 = 最高收盘-倍数*ATR（默认3.0）")
    ap.add_argument("--ema-exit-confirm", type=int, default=2,
                    help="收盘跌破EMA连续几根才离场（默认2，防毛刺；0=关闭EMA离场只留吊灯）")
    ap.add_argument("--ema-exit-buf", type=float, default=1.0,
                    help="跌破EMA的缓冲%%（默认1.0，收盘低于EMA*(1-缓冲%%)才算跌破）")
    ap.add_argument("--atr-max", type=float, default=7.0, help="ATR占比上限%%，超过不做（默认7.0）")
    ap.add_argument("--max-stop-pct", type=float, default=15.0, help="止损距离占现价上限%%（默认15）")
    ap.add_argument("--cooldown", type=int, default=3, help="平仓后冷却K线数（默认3）")
    ap.add_argument("--lookback", type=int, default=3, help="扫描最近几个交易日的信号（默认3）")
    ap.add_argument("--workers", type=int, default=12, help="全市场扫描并发线程数（默认12）")
    ap.add_argument("--include-bj", action="store_true", help="全市场包含北交所")
    g = ap.add_argument_group("全市场预筛（缺失字段自动放行）")
    g.add_argument("--min-amount", type=float, default=2000, help="当日成交额下限（万元）")
    g.add_argument("--min-cap", type=float, default=30, help="流通市值下限（亿元，0=不限）")
    g.add_argument("--max-cap", type=float, default=0, help="流通市值上限（亿元，0=不限）")
    g.add_argument("--min-price", type=float, default=2.0, help="股价下限（元）")
    g.add_argument("--max-price", type=float, default=0, help="股价上限（元，0=不限）")
    g.add_argument("--max-pe", type=float, default=0,
                   help="市盈率(动)上限（0=不限；仅东财列表可用时生效）")
    g.add_argument("--min-chg", type=float, default=0, help="当日涨幅下限%%（0=不限）")
    return ap


def _resolve_items(p, config):
    """解析标的集合: 指定标的 / 自选股（--watchlist）/ 全市场（默认）。"""
    if p.targets:
        items = []
        for name, sym in resolve_targets(p.targets, config):
            if not sym:
                print(DIM + f"未找到: {name}（可在 stocks.json 中补充代码映射）" + RESET)
                continue
            items.append((name, sym))
        return items
    if p.all:
        return _universe_items(p)
    items = []
    for name, sym in watchlist(config):
        if not sym:
            print(DIM + f"跳过: {name}（stocks.json 无代码映射）" + RESET)
            continue
        items.append((name, sym))
    return items


def _universe_items(p):
    """全市场预筛标的（复用 screener 的列表拉取与预筛规则；东财不可用切腾讯备用）。"""
    from screener import base_filter, fetch_universe, fetch_universe_tencent
    print("拉取全市场列表（东财）...")
    try:
        universe, from_em = fetch_universe(p.include_bj), True
    except (OSError, ValueError) as e:
        print(DIM + f"东财列表不可用（{e}），切换腾讯备用列表 ..." + RESET)
        universe, from_em = fetch_universe_tencent(), False
    if not from_em:
        print(DIM + "备用列表无行业/市盈率字段（--max-pe 自动跳过）" + RESET)
    items = [(u["name"], u["symbol"]) for u in universe if base_filter(u, p)]
    print(f"全市场 {len(universe)} 只 → 预筛 {len(items)} 只")
    return items


def _run_scan(items, p):
    """信号扫描（多线程拉日K），打印并返回行列表。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    print(BOLD + f"趋势跟随信号扫描（最近{p.lookback}个交易日）" + RESET)
    rows = [None] * len(items)
    with ThreadPoolExecutor(max_workers=max(1, p.workers)) as ex:
        futs = {ex.submit(scan_symbol, n, s, p): i for i, (n, s) in enumerate(items)}
        for fut in as_completed(futs):
            i = futs[fut]
            try:
                rows[i] = fut.result()
            except Exception as e:          # 单只失败不影响整批
                rows[i] = {"名称": items[i][0], "代码": items[i][1], "状态": "异常",
                           "说明": str(e)}
    rows = [r for r in rows if r]
    if p.csv:
        write_rows_csv(p.csv, rows, list(rows[0].keys()) if rows else None)
    return rows


def _run_backtest(items, p):
    """逐只回测并打印汇总；返回 (results, 失败数)。"""
    warm = max(p.trend_ema + 10, 70)
    results = []
    for name, sym in items:
        try:
            bars = fetch_kline_cached(sym, p.days, not p.no_cache)
        except OSError as e:
            print(DIM + f"{name} {sym} 获取失败: {e}" + RESET)
            continue
        if len(bars) < warm + 30:
            print(DIM + f"{name} {sym} 数据不足（{len(bars)}根），跳过" + RESET)
            continue
        ind = compute_indicators(bars, p)
        trades, eq, skipped, blocked_buy, blocked_sell = run_backtest(sym, bars, ind, p)
        st = summarize(trades, eq, bars, warm, p, skipped)
        st["blocked_buy"], st["blocked_sell"] = blocked_buy, blocked_sell
        results.append((name, sym, st))
        if len(results) == 1 or p.full:
            print_full_report(name, sym, st)

    if len(results) > 1:
        print(BOLD + "\n趋势跟随回测汇总（参数: "
              f"risk={p.risk:g}% ema={p.ema}/{p.trend_ema} "
              f"止损={p.stop_atr:g}ATR 吊灯={p.trail_atr:g}ATR "
              f"EMA离场={'关闭' if p.ema_exit_confirm <= 0 else f'连续{p.ema_exit_confirm}根/缓冲{p.ema_exit_buf:g}%'}"
              f" 追高上限={p.max_ext:g}%）" + RESET)
        print_portfolio_total(results)
        bb = sum(st["blocked_buy"] for _, _, st in results)
        bs = sum(st["blocked_sell"] for _, _, st in results)
        if bb or bs:
            print(DIM + f"成交约束: 一字涨停无法买入 {bb} 次 · 跌停无法卖出顺延 {bs} 次" + RESET)
    elif results:
        name, sym, st = results[0]
        if st.get("blocked_buy") or st.get("blocked_sell"):
            print(DIM + f"成交约束: 一字涨停无法买入 {st['blocked_buy']} 次 · "
                        f"跌停无法卖出顺延 {st['blocked_sell']} 次" + RESET)

    if p.csv:
        rows = trade_rows(results)
        write_rows_csv(p.csv, rows, TRADE_FIELDS)
    return results


def main():
    enable_ansi()
    p = build_parser().parse_args()
    config = load_config()
    items = _resolve_items(p, config)
    if not items:
        print("没有可处理的标的")
        return 1
    scope = f"共 {len(items)} 只"
    print(DIM + scope + RESET)

    if p.scan:
        _run_scan(items, p)
        return 0

    results = _run_backtest(items, p)
    if not results:
        print("没有可回测的数据")
        return 1
    print(DIM + "\n提示: 趋势跟随胜率偏低靠大赢家盈利；回测不代表未来收益，仅供学习研究。" + RESET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
