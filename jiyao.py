#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""会议纪要·趋势交易选股体系（四共振 + 标准K线 + 二次进场，仅标准库，零第三方依赖）

把会议纪要里的趋势交易规则落成一套可直接运行的选股指标，全部参数可调:

  一、标的筛选（四共振，缺一不可）
    1. 横盘 ≥ box_min 根日K（默认 40 根 ≈ 2 个月），箱体宽度 ≤ box_atr×ATR；
       箱体内部出现整根幅度 ≥ purify_atr×ATR 的大波动K线则该箱体作废（不纳入交易范围）
    2. 均线粘合: MA20 与长均线（MA60）收敛 ≤ glue_pct%
    3. 长均线方向: MA60 走平或上行（近 slope_lb 根不下行）
    4. ATR 摆动量: ATR(14)/收盘 在 atr_min% ~ atr_max% 区间内
    另外要求收盘站上 MA20（纪要：20日线=月线级别平均成本线，趋势方向核心参照）

  二、方向确立K线（标准K线突破）
    整根幅度 ≥ std_kline_atr×ATR（默认 2 倍 ATR）、阳线实体 ≥ body_atr×ATR、
    收盘位于箱体上沿外侧且未远离（≤ chase_atr×ATR，防追高）、收盘处于K线上部 60%、
    成交量 ≥ vol_mult×20 日均量

  三、进场时机（不参与第一根方向确立K线）
    突破确认后等待小级别调整（收盘不跌回箱体内、调整 ≤ reentry_max 根），
    收盘再次站上前高才触发「二次进场」，止损 = 调整阶段最低点；
    无信号时不追不猜，空仓等待（单只品种一年仅 3~6 次符合要求的机会）

  四、持仓与止盈（扫描给出止盈位）
    达 tp1×R 平掉一半仓位（纪要口径：保证金盈利 50% 平半仓，按常见 10% 保证金
    折算约 2R，默认 tp1=2.0，可按自身杠杆调整）；剩余仓位止盈线 =（进场价+阶段最高价）/2，
    随新高上移、到价即走；不做日内 T

  五、资金管理与风控
    单只 ≤ max_pos_pct% 总资金（默认 10%）、同时持仓最多 max_pos 只（默认 4）、
    总仓位 ≤ max_total_pct%（默认 40%）；按止损距离反推股数（100 股整手）；
    单只上限下一手都买不起的标的直接放弃（门槛过高）；止损距离 > max_stop_pct% 放弃；
    同时持仓应选不同板块（输出含行业列）；A 股不做空，多空轧差条款不适用

三种选股结果（--mode 可筛）:
  二次进场      近 lookback 根K线内触发「二次进场」（次日开盘执行，卖出价均为参考）
  等待二次进场  已出现方向确立K线、正在调整，给出触发价（前高）与止损参考（调整低点）
  预备箱体      四共振 + 长箱体已成立、尚未突破，给出箱体上沿触发价（观察池）

用法（默认命令: 全市场过滤并自动导出 jiyao_候选.csv；只扫自选股加 --watchlist）:
  python jiyao.py                          默认: 全市场过滤选股 + 自动导出 jiyao_候选.csv
  python jiyao.py --watchlist              只检查自选股（src/*.md 经 stocks.json 映射，秒级）
  python jiyao.py 600030 万华化学            只检查指定标的
  python jiyao.py --mode entry --top 20    只看二次进场触发，显示前 20
  python jiyao.py --csv 候选.csv             指定导出文件名（utf-8-sig，Excel 可直接打开）
  python jiyao.py --min-cap 50 --max-cap 500 --max-pe 60   预筛中等规模、非高估标的

  # 回测验证（历史逐笔成交，输出胜率/平均R/盈亏比/最大回撤）
  python jiyao.py --watchlist --backtest             自选股回测汇总
  python jiyao.py --backtest                         全市场回测
  python jiyao.py 000088 --backtest                  单标的回测（含逐笔明细）
  python jiyao.py --watchlist --backtest --full --csv 回测交易.csv   逐笔明细+导出
  python jiyao.py --watchlist --backtest --glue-pct 8 --box-atr 5 --atr-min 0.5 --std-kline-atr 1.5 --reentry-max 15   放宽参数看样本

  # 组合级回测（隐含 --backtest；共享资金池、最多4只、总仓≤40%、同行业互斥、单只≤10%）
  python jiyao.py --watchlist --portfolio
  python jiyao.py --watchlist --portfolio --days 600 --csv 组合回测.csv

  # 持仓跟踪（按规则提示今日动作：止损/减半/中值止盈线）
  python jiyao.py --add-holding 600309:1000:66.65:64.0:化工    录入持仓（代码:股数:成本:止损[:行业]）
  python jiyao.py --holdings                                   查看持仓今日动作提示
  python jiyao.py --del-holding 600309                         移出持仓

  # 5分钟补充扫描（纪要：日线不达标时的大阴线破位，非核心模式；默认全市场）
  python jiyao.py --watchlist --m5
  python jiyao.py 000088 --m5 --m5-body 0.8 --m5-look 30

  # 基本面过滤（东财业绩报表：ROE/净利增速/营收增速；缺失字段自动放行）
  python jiyao.py --min-roe 5 --require-profit --min-profit-yoy 0 --min-rev-yoy 0

说明:
  - 日K为腾讯前复权数据（多域名自动切换）；默认使用本地缓存 .kline_cache（1小时有效，
    --no-cache 强制回源）；单只失败只跳过不中断整批任务；
  - 备用列表（腾讯）无行业/市盈率字段，此时行业显示 -，--max-pe 自动跳过；
  - 基本面: 东财数据中心业绩报表（多域名），提供行业/ROE/营收与净利同比；接口不可用时
    自动跳过过滤并提示，不中断任务；
  - 趋势过滤 --ma-trend N（默认 0=关闭）: 要求长均线在 MA(N) 上方，对应纪要「不在下跌趋势
    抄底，只做上涨趋势回调」；数据不足自动放行；
  - 回测验证：--backtest 用本脚本自身规则（同一 signal_at/二次进场状态机/tp1减半+中值止盈线/
    单只≤10%仓位上限）在历史日K上逐笔成交，输出胜率/平均R/盈亏比/最大回撤与逐笔明细
    （--full 多标的完整明细、--csv 导出逐笔交易）；成交价计入滑点 --slippage，一字涨停
    无法买入/跌停无法卖出按优先股规则顺延并计数；交易笔数少于 --min-trades 时给出样本不足
    警示；--portfolio 为组合级回测（组合约束真正生效）；可用 --days 300~800 控制回测长度，
    用 --glue-pct/--box-atr/--atr-min/--std-kline-atr/--reentry-max 放宽容错看样本；
  - 5分钟补充: 大阴线实体 ≥ m5_body×5分钟ATR、跌破前 m5_look 根低点，止损=当根最高价，
    止损距离须在 m5_min_stop%~m5_max_stop% 内，达 m5_tp×R 后改用 5分钟 MA10 跟踪离场；
    5分钟K线为不复权价格，需要盯盘，纪要明确仅作补充；
  - 持仓记录保存在 jiyao_holdings.json（手动维护/命令行录入），只读取不自动改写；
  - 规则为会议纪要的程序化近似，结果不代表未来收益，仅供学习研究，不构成投资建议。
"""
import argparse
import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from screener import (CLIST_HOSTS, FS_A, FS_BJ, fetch_universe_tencent, http_json,
                      num, to_symbol, trunc)
from zuanqian import (BOLD, DIM, RED, RESET, atr_series, enable_ansi,
                      fetch_kline, load_config, monthly_returns, pad, paint,
                      print_monthly, print_yearly, reentry_scan_state,
                      reentry_update, resolve_targets, sma_series, watchlist,
                      yearly_stats)

CLIST_PATH = ("{host}/api/qt/clist/get"
              "?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f6&fs={fs}"
              "&fields=f2,f3,f6,f9,f12,f13,f14,f20,f21,f23,f100"
              "&ut=bd1d9ddb04089700cf9c27f6f7426281")
# 东财数据中心·业绩报表（ROE/营收增速/净利增速/毛利率/所属行业；与行情接口域名独立，多域名切换）
FIN_HOSTS = ("https://datacenter.eastmoney.com",
             "https://datacenter-web.eastmoney.com")
FIN_PATH = ("{host}/api/data/v1/get?reportName=RPT_LICO_FN_CPD&columns="
            "SECURITY_CODE,REPORTDATE,PARENT_NETPROFIT,WEIGHTAVG_ROE,SJLTZ,YSTZ,"
            "XSMLL,BOARD_NAME&pageNumber={pn}&pageSize=500"
            "&sortColumns=SECURITY_CODE&sortTypes=1&filter={flt}")
MIN_BARS = 160
STATUS_LABEL = {"entry": "二次进场", "wait": "等待二次进场", "box": "预备箱体"}
KLINE_CACHE = Path(__file__).resolve().parent / ".kline_cache"   # 本地K线缓存（已 gitignore）
KLINE_CACHE_TTL = 3600                                           # 缓存有效期（秒）
HOLDINGS_FILE = Path(__file__).resolve().parent / "jiyao_holdings.json"
DEFAULT_CSV = Path(__file__).resolve().parent / "jiyao_候选.csv"   # 默认导出结果


# ---------------------------------------------------------------- 全市场列表

def fetch_universe(include_bj):
    """全市场快照列表（东财 clist，多主机自动切换；含市盈率/市净率/总市值/流通市值）。"""
    fs = FS_A + ("," + FS_BJ if include_bj else "")
    quoted = urllib.parse.quote(fs, safe=",")

    def page(pn):
        errs = []
        for host in CLIST_HOSTS:
            try:
                data = http_json(CLIST_PATH.format(host=host, pn=pn, fs=quoted),
                                 timeout=8, retries=0).get("data") or {}
                diff = data.get("diff") or []
                if isinstance(diff, dict):
                    diff = list(diff.values())
                return int(data.get("total") or 0), diff
            except (OSError, ValueError) as e:
                errs.append(str(e))
        raise OSError(" / ".join(dict.fromkeys(errs)) or "全部主机无响应")

    total, rows = page(1)
    if total > len(rows):
        pages = (total + 99) // 100
        with ThreadPoolExecutor(max_workers=8) as ex:
            for fut in as_completed([ex.submit(page, pn) for pn in range(2, pages + 1)]):
                try:
                    rows.extend(fut.result()[1])
                except (OSError, ValueError):
                    continue
    out, seen = [], set()
    for r in rows:
        code = str(r.get("f12") or "")
        if not code or code in seen:
            continue
        seen.add(code)
        out.append({
            "code": code,
            "name": str(r.get("f14") or "").strip(),
            "symbol": to_symbol(code, r.get("f13")),
            "industry": str(r.get("f100") or "-"),
            "price": num(r.get("f2")),
            "chg": num(r.get("f3")),
            "amount": num(r.get("f6")),
            "float_mv": num(r.get("f21")),
            "total_mv": num(r.get("f20")),
            "pe": num(r.get("f9")),
            "pb": num(r.get("f23")),
        })
    return out


def fetch_universe_any(include_bj):
    """优先东财列表（含行业/PE）；不可用时切换腾讯备用列表（行业显示 -、无PE）。"""
    try:
        u = fetch_universe(include_bj)
        if u:
            return u, True
    except (OSError, ValueError) as e:
        print(DIM + f"东财列表不可用（{e}），切换腾讯备用列表 ..." + RESET)
    u = fetch_universe_tencent()
    for it in u:
        it.setdefault("pe", None)
        it.setdefault("pb", None)
        it.setdefault("total_mv", None)
    return u, False


def base_filter(u, p):
    """快照预筛: 剔除 ST/退市/次新，按价格/成交额/市值/市盈率/涨幅过滤（缺失字段放行）。"""
    name = u["name"]
    if "ST" in name.upper() or "退" in name:
        return False
    if name[:1] in ("N", "C"):                      # 上市初期标记
        return False
    price = u["price"]
    if price is not None:
        if price < p.min_price:
            return False
        if p.max_price and price > p.max_price:
            return False
    if p.min_amount and u["amount"] is not None and u["amount"] < p.min_amount * 1e4:
        return False
    if u["float_mv"] is not None:
        if p.min_cap and u["float_mv"] < p.min_cap * 1e8:
            return False
        if p.max_cap and u["float_mv"] > p.max_cap * 1e8:
            return False
    if p.max_pe and u.get("pe") is not None:
        pe = u["pe"]
        if pe <= 0 or pe > p.max_pe:                # 亏损或高估剔除（无PE数据时跳过）
            return False
    if p.min_chg and u["chg"] is not None and u["chg"] < p.min_chg:
        return False
    return True


# ---------------------------------------------------------------- 指标与箱体

def _sma_series_or_none(values, n):
    """长周期均线：数据不足 n 根时整列返回 None（用于可选的超长均线趋势过滤）。"""
    if len(values) < n:
        return [None] * len(values)
    return sma_series(values, n)


def compute_indicators(bars, p):
    closes = [b["close"] for b in bars]
    ind = {
        "ma20": sma_series(closes, 20),
        "ma_long": sma_series(closes, p.ma_long),
        "atr": atr_series(bars, 14),
        "vol_ma": sma_series([b["vol"] for b in bars], 20),
    }
    if p.ma_trend:
        ind["ma_trend"] = _sma_series_or_none(closes, p.ma_trend)
    return ind


def find_box(bars, atr, j, p):
    """在信号K线 j 之前寻找横盘箱体，返回 (box_high, box_low, L) 或 None（最长有效箱体）。

    与 zuanqian.find_box 同语义：箱体宽度 ≤ box_atr×ATR，purify_atr>0 时箱体内部
    出现整根幅度 ≥ purify_atr×ATR 的大波动K线则该箱体作废。因宽度与净化条件都随 L
    单调变严，自 box_min 向前逐根扩展、一旦失效即停，复杂度 O(box_max)，适合全市场扫描。
    """
    if not atr or j < p.box_min:
        return None
    limit = p.box_atr * atr
    purge = p.purify_atr * atr if p.purify_atr > 0 else None
    bh, bl, best = -1e18, 1e18, None
    for L in range(1, min(p.box_max, j) + 1):
        b = bars[j - L]
        if b["high"] > bh:
            bh = b["high"]
        if b["low"] < bl:
            bl = b["low"]
        if bh - bl > limit:
            break                               # 再向前箱体只会更宽
        if purge and (b["high"] - b["low"]) >= purge:
            break                               # 大波动K线进入箱体，更长箱体一并作废
        if L >= p.box_min:
            best = (bh, bl, L)
    return best


def _resonance(bars, ind, j, p):
    """四共振前置条件（均线粘合/长均线方向/ATR摆动量）+ 收盘站上MA20。
    返回 (atr, None) 或 (None, 未通过原因)。"""
    b = bars[j]
    m20 = ind["ma20"][j]
    ml = ind["ma_long"][j]
    if m20 is None or ml is None or j < p.slope_lb or ind["ma_long"][j - p.slope_lb] is None:
        return None, "指标未就绪"
    atr = ind["atr"][j]
    if not atr:
        return None, "指标未就绪"
    if b["close"] <= m20:
        return None, "收盘未站上MA20"
    if ml < ind["ma_long"][j - p.slope_lb]:
        return None, "长均线方向向下"
    # 趋势过滤（纪要：不在下跌趋势抄底，只做上涨趋势回调）：长均线须位于超长均线上方
    if p.ma_trend:
        mt = ind["ma_trend"][j]
        if mt is not None and ml < mt:
            return None, "长均线在超长均线下方（非上涨趋势）"
    lo_ma, hi_ma = min(m20, ml), max(m20, ml)
    if (hi_ma - lo_ma) / lo_ma * 100 > p.glue_pct:
        return None, "均线未粘合"
    atr_pct = atr / b["close"] * 100
    if atr_pct > p.atr_max:
        return None, "波动过大（不做）"
    if atr_pct < p.atr_min:
        return None, "波动过小（无能量）"
    return atr, None


def signal_at(bars, ind, j, p):
    """第 j 根K线是否构成纪要口径的「方向确立K线」（标准K线突破）。返回 (信号, 原因)。"""
    b = bars[j]
    atr, reason = _resonance(bars, ind, j, p)
    if reason:
        return None, reason
    rng = b["high"] - b["low"]
    if rng < p.std_kline_atr * atr:
        return None, f"非标准K线（整根幅度<{p.std_kline_atr:g}×ATR）"
    if b["close"] - b["open"] < p.body_atr * atr:
        return None, "阳线实体不足"
    if rng > 0 and (b["close"] - b["low"]) / rng < 0.6:
        return None, "收盘偏弱"
    vma = ind["vol_ma"][j]
    if vma and b["vol"] < p.vol_mult * vma:
        return None, "量能不足"
    box = find_box(bars, atr, j, p)
    if not box:
        return None, f"无有效横盘箱体（≥{p.box_min}根）"
    bh, bl, L = box
    if b["close"] <= bh:
        return None, "未突破箱体上沿"
    if b["close"] - bh > p.chase_atr * atr:
        return None, "突破过远（防追高）"
    return {"box_high": bh, "box_low": bl, "L": L, "atr": atr}, None


def box_ready(bars, ind, j, p):
    """预备箱体: 四共振 + 长箱体成立、尚未突破、收盘距箱体上沿 ≤ watch_dist%。
    返回 (明细, None) 或 (None, 未通过原因)。"""
    b = bars[j]
    atr, reason = _resonance(bars, ind, j, p)
    if reason:
        return None, reason
    box = find_box(bars, atr, j, p)
    if not box:
        return None, f"无有效横盘箱体（≥{p.box_min}根）"
    bh, bl, L = box
    if b["close"] > bh:
        return None, "已突破箱体上沿（非预备箱体）"
    if b["close"] < bl:
        return None, "收盘跌破箱体下沿"
    dist_pct = (bh - b["close"]) / b["close"] * 100
    if dist_pct > p.watch_dist:
        return None, f"距箱体上沿超过{p.watch_dist:g}%"
    return {"atr": atr, "box_low": bl, "box_high": bh, "L": L,
            "dist_pct": dist_pct}, None


# ---------------------------------------------------------------- 选股判定

def cache_path(symbol, count):
    return KLINE_CACHE / f"{symbol}_{count}.json"


def cached_fetch_kline(symbol, count, use_cache=True):
    """带本地缓存的日K（前复权）：当天已缓存且未过期直接读磁盘，避免全市场重拉触发限流。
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


def fetch_kline_retry(symbol, count, retries=2, use_cache=True):
    last: BaseException = OSError(f"K线拉取失败: {symbol}")
    for attempt in range(retries + 1):
        try:
            return cached_fetch_kline(symbol, count, use_cache=use_cache)
        except (OSError, ValueError) as e:
            last = e
            time.sleep(0.6 * (attempt + 1))
    raise last


# ---------------------------------------------------------------- 基本面（业绩报表）

def latest_report_period():
    """最新已披露报告期（东财 RPT_LICO_FN_CPD 最大 REPORTDATE）。"""
    flt = urllib.parse.quote("(REPORTDATE>='2000-01-01')")
    for host in FIN_HOSTS:
        url = (FIN_PATH.format(host=host, pn=1, flt=flt)
               .replace("sortColumns=SECURITY_CODE&sortTypes=1",
                        "sortColumns=REPORTDATE&sortTypes=-1"))
        try:
            data = http_json(url, timeout=10, retries=0)
        except (OSError, ValueError):
            continue
        rows = (data.get("result") or {}).get("data") or []
        if rows:
            return str(rows[0].get("REPORTDATE") or "")[:10]
    return ""


def fetch_fundamentals(period=None):
    """全市场业绩报表: code -> {period, roe, rev_yoy, profit_yoy, gross, profit, industry}。
    多页顺序拉取（每页 500 条，约 12 页），失败回退备用域名；整表失败返回 {}。"""
    if not period:
        period = latest_report_period()
    if not period:
        return {}
    flt = urllib.parse.quote(f"(REPORTDATE='{period}')")
    # 先取总数
    total = 0
    host_ok = ""
    for host in FIN_HOSTS:
        try:
            d = http_json(FIN_PATH.format(host=host, pn=1, flt=flt),
                          timeout=10, retries=0)
            if d.get("success") or d.get("result"):
                total = int((d.get("result") or {}).get("count") or 0)
                host_ok = host
                break
        except (OSError, ValueError):
            continue
    if not host_ok or total <= 0:
        return {}

    def page(pn):
        for host in (host_ok,) + tuple(h for h in FIN_HOSTS if h != host_ok):
            try:
                d = http_json(FIN_PATH.format(host=host, pn=pn, flt=flt),
                              timeout=10, retries=0)
                return (d.get("result") or {}).get("data") or []
            except (OSError, ValueError):
                continue
        return []

    pages = (total + 499) // 500
    rows = []
    if pages <= 1:
        rows = page(1)
    else:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for fut in as_completed([ex.submit(page, pn)
                                     for pn in range(1, pages + 1)]):
                try:
                    rows.extend(fut.result())
                except (OSError, ValueError):
                    continue
    out = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")
        if not code or code in out:
            continue
        profit = num(r.get("PARENT_NETPROFIT"))
        out[code] = {
            "period": str(r.get("REPORTDATE") or "")[:10],
            "roe": num(r.get("WEIGHTAVG_ROE")),
            "rev_yoy": num(r.get("YSTZ")),
            "profit_yoy": num(r.get("SJLTZ")),
            "gross": num(r.get("XSMLL")),
            "profit": profit,
            "industry": str(r.get("BOARD_NAME") or "").strip(),
        }
    return out


def fin_filter(fin, p):
    """基本面硬过滤: 单季净利润为负、ROE 为负或低于下限、营收/净利增速低于下限剔除。
    返回 (通过?, 原因)。缺失字段放行（数据不可用时不做误杀）。"""
    if not fin:
        return True, ""
    if p.min_roe:
        roe = fin.get("roe")
        if roe is not None and roe < p.min_roe:
            return False, "ROE过低"
    profit = fin.get("profit")
    if p.require_profit and profit is not None and profit <= 0:
        return False, "亏损"
    if p.min_profit_yoy:
        v = fin.get("profit_yoy")
        if v is not None and v < p.min_profit_yoy:
            return False, "净利增速过低"
    if p.min_rev_yoy:
        v = fin.get("rev_yoy")
        if v is not None and v < p.min_rev_yoy:
            return False, "营收增速过低"
    return True, ""


# ---------------------------------------------------------------- 组合与持仓约束

def open_holdings():
    """读取手动维护的持仓记录（jiyao_holdings.json）。
    结构: {"positions": [{"symbol": "sh600309", "name": "万华化学", "shares": 1000,
                         "entry": 66.65, "stop": 64.0, "tp1_done": false,
                         "hi": 67.23, "entry_date": "2026-12-22", "industry": "化工"}]}
    文件不存在/损坏返回 []。"""
    if not HOLDINGS_FILE.exists():
        return []
    try:
        data = json.loads(HOLDINGS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("positions") if isinstance(data, dict) else data
    out = []
    for r in rows or []:
        try:
            if not r.get("symbol") or not r.get("shares"):
                continue
            out.append({
                "symbol": str(r["symbol"]).lower(),
                "name": str(r.get("name") or r["symbol"]),
                "shares": int(r["shares"]),
                "entry": float(r.get("entry") or 0),
                "stop": float(r.get("stop") or 0),
                "tp1_done": bool(r.get("tp1_done")),
                "hi": float(r.get("hi") or 0),
                "entry_date": str(r.get("entry_date") or ""),
                "industry": str(r.get("industry") or "-"),
            })
        except (TypeError, ValueError):
            continue
    return out


def holdings_state(capital):
    """持仓汇总: (持仓列表, 已用仓位占初始资金%, 占用行业集合)。"""
    rows = open_holdings()
    used, sectors = 0.0, set()
    for h in rows:
        if h["entry"]:
            used += h["shares"] * h["entry"]
        if h["industry"] and h["industry"] != "-":
            sectors.add(h["industry"])
    pct = used / capital * 100 if capital else 0.0
    return rows, pct, sectors


def holding_action(h, bars, p):
    """持仓单只按纪要规则给出今日动作提示，返回 (级别, 动作文本, 当前价, 盈亏%)。
    规则与回测一致: 破止损离场；未到 tp1×R 且触及 tp1 减半并把剩余止损上移成本；
    剩余仓位止盈线=(进场价+阶段最高价)/2，随新高上移，触及即走。"""
    if not bars:
        return ("risk", "无行情数据", None, None)
    b = bars[-1]
    close = b["close"]
    hi = max(h["hi"], b["high"]) if h else b["high"]
    mid = (h["entry"] + hi) / 2.0
    dist = max(h["entry"] - h["stop"], 1e-9)
    tp1 = h["entry"] + p.tp1 * dist
    chg = (close / h["entry"] - 1) * 100 if h["entry"] else None
    if h["stop"] and close <= h["stop"]:
        return ("stop", f"跌破止损 {h['stop']:.2f}，按规则离场", close, chg)
    if not h["tp1_done"] and close >= tp1:
        return ("tp1", f"达 {p.tp1:g}R 减半仓（{tp1:.2f}），剩余止损上移成本 {h['entry']:.2f}",
                close, chg)
    if h["tp1_done"] and close <= mid:
        return ("exit", f"触及中值止盈线 {mid:.2f}，剩余仓位离场", close, chg)
    if h["tp1_done"]:
        return ("hold", f"持有中（剩余仓），中值止盈线 {mid:.2f} 随新高上移", close, chg)
    return ("hold", f"持有中，止损 {h['stop']:.2f} / 止盈1 {tp1:.2f}", close, chg)


def portfolio_gate(rows, p, holdings, used_pct, sectors):
    """组合级约束提示: 基于手动持仓记录与本次命中行，返回备注文本列表。
    规则: 最多 max_pos 只、总仓位 ≤ max_total_pct% 初始资金、同行业不重复开仓
    （A 股不做空，多空轧差不适用）。"""
    notes = []
    if holdings:
        notes.append(f"当前持仓 {len(holdings)} 只（已用约 {used_pct:.1f}% 初始资金）")
        if len(holdings) >= p.max_pos:
            notes.append(f"已达最多持仓 {p.max_pos} 只上限：新信号只观察，不新开仓")
        elif p.max_total_pct > 0 and used_pct >= p.max_total_pct:
            notes.append(f"总仓位已达 {p.max_total_pct:g}% 上限：平仓释放的仓位不额外加仓，只做替换")
    if sectors:
        hit_sec = sorted({(it.get("industry") or "-") for it, dd in rows
                          if dd.get("action") == "entry"} & sectors)
        if hit_sec:
            notes.append("同行业已有持仓，避免叠加（" + "、".join(hit_sec) + "）")
    return notes


def write_holdings(rows):
    """写回持仓记录 jiyao_holdings.json（保留其它字段，utf-8 缩进 2）。"""
    try:
        HOLDINGS_FILE.write_text(json.dumps({"positions": rows}, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
    except OSError as e:
        print(RED + f"持仓文件写入失败: {e}" + RESET)
        return False
    return True


def add_holding(spec):
    """按命令行录入/更新一条持仓: 代码:股数:成本:止损[:行业]。
    同代码已存在则覆盖（保留 tp1_done/hi 等字段）。"""
    parts = [x.strip() for x in spec.split(":") if x.strip()]
    if len(parts) < 4:
        print("格式: --add-holding 代码:股数:成本:止损[:行业]，如 600309:1000:66.65:64.0:化工")
        return False
    try:
        symbol = parts[0].lower()
        if len(symbol) == 6 and symbol.isdigit():
            symbol = ("sh" if symbol[0] in "569" else "sz") + symbol
        shares, entry, stop = int(parts[1]), float(parts[2]), float(parts[3])
        industry = parts[4] if len(parts) > 4 else "-"
    except ValueError:
        print("数值格式有误: 股数需为整数，成本/止损需为数字")
        return False
    config = load_config()
    code2name = {v: k for k, v in config.items()}
    rows = open_holdings()
    found = False
    for h in rows:
        if h["symbol"] == symbol:
            h.update({"shares": shares, "entry": entry, "stop": stop,
                      "industry": industry, "name": code2name.get(symbol[2:], h["name"])})
            found = True
            break
    if not found:
        rows.append({"symbol": symbol, "name": code2name.get(symbol[2:], symbol),
                     "shares": shares, "entry": entry, "stop": stop,
                     "tp1_done": False, "hi": 0.0, "entry_date": "",
                     "industry": industry})
    if write_holdings(rows):
        print(f"已{'更新' if found else '录入'}持仓: {symbol} {shares}股 成本 {entry} 止损 {stop}")
    return True


def del_holding(token):
    """删除一条持仓（按带前缀代码或 6 位代码）。"""
    symbol = token.strip().lower()
    if len(symbol) == 6 and symbol.isdigit():
        symbol = ("sh" if symbol[0] in "569" else "sz") + symbol
    rows = open_holdings()
    kept = [h for h in rows if h["symbol"] != symbol]
    if len(kept) == len(rows):
        print(f"未找到持仓: {symbol}")
        return False
    if write_holdings(kept):
        print(f"已移出持仓: {symbol}")
    return True


def print_holdings_report(p, use_cache=True):
    """持仓跟踪模式：逐只按规则提示今日动作。返回退出码。"""
    rows = open_holdings()
    if not rows:
        print("未找到持仓记录 jiyao_holdings.json，先按 --add-holding 添加或手工创建。")
        return 1
    print(BOLD + "持仓跟踪（到价止损不犹豫 · 达 tp1 减半 · 中值止盈线到价即走）" + RESET)
    header = ("名称", "代码", "持仓", "成本", "现价", "盈亏%", "级别", "今日动作")
    widths = [10, 9, 8, 8, 8, 7, 6, 46]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    for h in rows:
        try:
            bars = fetch_kline_retry(h["symbol"], 30, use_cache=use_cache)
        except (OSError, ValueError) as e:
            print(DIM + f"{h['name']} {h['symbol']} 行情失败: {e}" + RESET)
            continue
        lv, text, close, chg = holding_action(h, bars, p)
        tag = {"stop": RED + "止损" + RESET, "tp1": BOLD + "减半" + RESET,
               "exit": RED + "离场" + RESET, "hold": DIM + "持有" + RESET}.get(lv, lv)
        cells = [
            pad(h["name"], widths[0]), pad(h["symbol"], widths[1]),
            pad(str(h["shares"]), widths[2], "right"),
            pad(f"{h['entry']:.2f}", widths[3], "right") if h["entry"] else pad("-", widths[3]),
            pad(f"{close:.2f}" if close else "-", widths[4], "right"),
            pad(f"{chg:+.1f}" if chg is not None else "-", widths[5], "right"),
            tag, pad(text, widths[7]),
        ]
        print(" ".join(cells[:7]) + " " + cells[7])
    used = sum(h["shares"] * h["entry"] for h in rows) / p.capital * 100 if p.capital else 0.0
    print(DIM + f"─" * 70 + RESET)
    summary = (f"持仓 {len(rows)} 只 · 已用仓位约 {used:.1f}% 初始资金"
               f"（上限 {p.max_pos_pct:g}%/只 · {p.max_pos} 只 · 总仓 {p.max_total_pct:g}%）")
    print(summary)
    if len(rows) > p.max_pos:
        print(RED + f"持仓超过 {p.max_pos} 只上限，请按规则减仓至上限内" + RESET)
    print(DIM + "仅供学习研究，不构成投资建议" + RESET)
    return 0


def position_size(entry, dist, p):
    """纪要资金管理: 单笔风险 risk% 与单只上限 max_pos_pct% 取小，100 股整手。
    返回 (建议股数, 仓位占比%)。"""
    if entry <= 0 or dist <= 0:
        return 0, 0.0
    by_risk = int(p.capital * p.risk / 100 / dist / 100) * 100
    if p.max_pos_pct > 0:
        by_cap = int(p.capital * p.max_pos_pct / 100 / entry / 100) * 100
        shares = min(by_risk, by_cap)
    else:
        shares = by_risk
    if shares < 0:
        shares = 0
    return shares, shares * entry / p.capital * 100


def entry_payload(bars, ind, j0, t, stop_r, sig, p):
    """二次进场触发（第 t 根收盘确认）→ 次日开盘进场参考。
    返回 payload；止损无效或距离超过上限返回 None。"""
    n = len(bars)
    last = bars[-1]
    entry = bars[t + 1]["open"] if t + 1 < n else last["close"]
    atr_t = ind["atr"][t] or ind["atr"][-1] or 0.0
    stop = stop_r
    dist = entry - stop
    floor = p.min_stop_atr * atr_t
    if dist < floor:
        dist = floor
        stop = entry - dist
    if dist <= 0 or dist / entry > p.max_stop_pct / 100:
        return None
    shares, pct = position_size(entry, dist, p)
    return {
        "action": "entry", "status": STATUS_LABEL["entry"],
        "date": last["date"], "signal_date": bars[j0]["date"],
        "trigger_date": bars[t]["date"],
        "close": last["close"], "atr_pct": (ind["atr"][-1] or 0.0) / last["close"] * 100,
        "box_low": sig["box_low"], "box_high": sig["box_high"], "L": sig["L"],
        "trigger": entry, "stop": stop, "dist_pct": dist / entry * 100,
        "tp1": entry + p.tp1 * dist, "shares": shares, "pct": pct,
        "note": "调整结束·再突破进场",
        "detail": (f"方向确立@{bars[j0]['date']}，{bars[t]['date']}收盘再次突破前高；"
                   f"次日开盘参考进场，止损=调整阶段最低点{stop_r:.2f}；"
                   f"达{p.tp1:g}R减半仓，剩余仓位止盈线=(进场价+阶段最高价)/2"),
        "sort": (0, -int(bars[t]["date"].replace("-", "")), 0),
    }


def wait_payload(bars, ind, j0, sig, trigger, stop_ref, p):
    """已出现方向确立K线、调整中：给出触发价（前高）与止损参考（调整低点）。"""
    n = len(bars)
    last = bars[-1]
    close = last["close"]
    age = max(0, n - 1 - j0 - 1)
    stop, dd, tp1, shares, pct = None, None, None, 0, 0.0
    if trigger and stop_ref is not None:
        dist = trigger - stop_ref
        if dist > 0 and dist / trigger <= p.max_stop_pct / 100:
            stop = stop_ref
            dd = dist / trigger * 100
            tp1 = trigger + p.tp1 * dist
            shares, pct = position_size(trigger, dist, p)
    stop_s = (f"，止损参考=调整低点{stop_ref:.2f}" if stop_ref is not None
              else "，止损待调整低点形成")
    return {
        "action": "wait", "status": STATUS_LABEL["wait"],
        "date": last["date"], "signal_date": bars[j0]["date"], "trigger_date": "",
        "close": close, "atr_pct": (ind["atr"][-1] or 0.0) / close * 100,
        "box_low": sig["box_low"], "box_high": sig["box_high"], "L": sig["L"],
        "trigger": trigger, "stop": stop, "dist_pct": dd, "tp1": tp1,
        "shares": shares, "pct": pct,
        "note": "调整中·等再突破",
        "detail": (f"方向确立@{bars[j0]['date']}，已调整{age}根；收盘站上前高"
                   f"{trigger:.2f}触发二次进场{stop_s}"),
        "sort": (1, (trigger - close) / close * 100 if trigger else 999.0, 0),
    }


def box_payload(bars, ind, j, w, p):
    """预备箱体明细。"""
    b = bars[j]
    return {
        "action": "box", "status": STATUS_LABEL["box"],
        "date": b["date"], "signal_date": "", "trigger_date": "",
        "close": b["close"], "atr_pct": (ind["atr"][j] or 0.0) / b["close"] * 100,
        "box_low": w["box_low"], "box_high": w["box_high"], "L": w["L"],
        "trigger": w["box_high"], "stop": None, "dist_pct": w["dist_pct"],
        "tp1": None, "shares": 0, "pct": 0.0,
        "note": "四共振·待突破",
        "detail": (f"四共振+横盘{w['L']}根；收盘站上箱体上沿{w['box_high']:.2f}且为"
                   f"≥{p.std_kline_atr:g}×ATR标准K线时视为方向确立，之后等调整再突破进场"),
        "sort": (2, w["dist_pct"], 0),
    }


def eval_one(item, p, klines):
    """工作线程: 拉K线并判定状态。返回 (kind, item, payload)。"""
    try:
        bars = fetch_kline_retry(item["symbol"], klines, use_cache=not p.no_cache)
    except (OSError, ValueError) as e:
        return ("fail", item, str(e))
    if len(bars) < MIN_BARS:
        return ("short", item, None)
    ind = compute_indicators(bars, p)
    n = len(bars)

    # 1) 回看最近窗口，找最近一根方向确立K线
    win = max(p.reentry_max + 8, 12)
    j0, sig0 = None, None
    for j in range(n - 1, max(70, n - win) - 1, -1):
        sig, _ = signal_at(bars, ind, j, p)
        if sig:
            j0, sig0 = j, sig
            break
    if j0 is not None:
        state, t, stop_r, hi_r, adj_r = reentry_scan_state(bars, p, j0, sig0["box_high"])
        if state == "triggered" and (n - 1 - t) < p.lookback:
            d = entry_payload(bars, ind, j0, t, stop_r, sig0, p)
            if d is None:
                return ("wide", item, None)
            if d["shares"] < 100:
                return ("lot", item, None)
            return ("entry", item, d)
        if state == "waiting":
            return ("wait", item, wait_payload(bars, ind, j0, sig0, hi_r, adj_r, p))

    # 2) 无在途信号 → 看最新一根是否为预备箱体
    w, reason = box_ready(bars, ind, n - 1, p)
    if w:
        return ("box", item, box_payload(bars, ind, n - 1, w, p))
    return ("none", item, reason)


# ---------------------------------------------------------------- 回测（历史逐段验证）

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
    """买入成交价: 次日开盘 + 滑点；涨停一字无法买入返回 None。"""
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



def _is_etf(symbol):
    """ETF（代码 15/51 开头）免印花税。"""
    return symbol[2:].startswith(("15", "51"))


def _sell_fee(symbol, sh, price, p):
    """卖出费用: 佣金（最低5元）+ 股票印花税（ETF 免）。"""
    fee = max(5.0, sh * price * p.commission)
    if not _is_etf(symbol):
        fee += sh * price * p.stamp
    return fee


def _buy_fee(sh, price, p):
    """买入费用: 佣金（最低5元）。"""
    return max(5.0, sh * price * p.commission)

def step_position(pos, b, pc, symbol, p, sell):
    """对单只持仓在当根K线做一次止盈止损判定（T+1 之后的任意根）。
    sell(price, shares, reason) 由调用方负责记腿/扣费。
    返回 (是否全部平仓, 本次因跌停无法卖出顺延次数)。"""
    blocked = 0
    if pos.get("exit_pending"):
        if is_limit_locked(b, pc, symbol, "down"):
            return False, 1                      # 继续跌停封死，顺延
        sell(_exit_exec_price(b["open"], pc, symbol, p), pos["shares"], pos["exit_pending"])
        pos["exit_pending"] = None
        return True, blocked
    if b["open"] <= pos["stop"]:
        if is_limit_locked(b, pc, symbol, "down"):
            pos["exit_pending"] = "止损(跳空)"
            return False, 1
        sell(_exit_exec_price(b["open"], pc, symbol, p), pos["shares"], "止损(跳空)")
        return True, blocked
    if b["low"] <= pos["stop"]:
        if is_limit_locked(b, pc, symbol, "down"):
            pos["exit_pending"] = "保本止损" if pos["tp1_done"] else "止损"
            return False, 1
        sell(_exit_exec_price(pos["stop"], pc, symbol, p), pos["shares"],
             "保本止损" if pos["tp1_done"] else "止损")
        return True, blocked
    if pos["shares"] <= 0:
        return True, blocked
    if not pos["tp1_done"] and b["high"] >= pos["tp1"]:
        half = (pos["shares"] // 2) // 100 * 100
        if half >= 100 and pos["shares"] - half >= 100:
            sell(_exit_exec_price(pos["tp1"], pc, symbol, p), half, f"止盈{p.tp1:g}R减半")
            pos["stop"] = max(pos["stop"], pos["entry"])
            pos["tp1_done"] = True
        else:
            sell(_exit_exec_price(pos["tp1"], pc, symbol, p), pos["shares"],
                 f"止盈{p.tp1:g}R")
            return True, blocked
    if pos["shares"] <= 0:
        return True, blocked
    mid = (pos["entry"] + pos["hi"]) / 2.0      # 中值止盈线，随新高上移
    if pos["tp1_done"] and b["low"] <= mid:
        base = mid if b["high"] >= mid else b["open"]
        if is_limit_locked(b, pc, symbol, "down"):
            pos["exit_pending"] = "中值止盈线"
            return False, 1
        sell(_exit_exec_price(base, pc, symbol, p), pos["shares"], "中值止盈线")
        return True, blocked
    if pos["tp1_done"] and b["low"] <= pos["stop"]:
        if is_limit_locked(b, pc, symbol, "down"):
            pos["exit_pending"] = "保本止损"
            return False, 1
        sell(_exit_exec_price(pos["stop"], pc, symbol, p), pos["shares"], "保本止损")
        return True, blocked
    return False, blocked


def run_backtest(symbol, bars, ind, p, warm):
    """按 jiyao 自身规则做历史回测（单持仓、共享资金、T+1、不加杠杆）。

    规则与扫描口径一致：
      方向确立K线(标准K线突破) → 不参与第一根，等调整结束、收盘再突破前高
      （跌回箱体或调整超 reentry_max 根作废）→ 次日开盘进场，止损=调整段最低点
      → 达 tp1×R 减半仓并把剩余仓位止损上移到成本 → 剩余仓位止盈线=(进场价+阶段最高价)/2，
        随新高上移、触及即走（纪要中值止盈线）；不做日内 T

    增强（可信度）: 成交价计入滑点 slippage；一字涨停无法买入/跌停无法卖出时
    当日不成交（跌停顺延至下一日开盘，仍跌停继续顺延）。
    返回 (trades, equity_curve, skipped, info)，info 含 blocked_buy/blocked_sell。
    """
    n = len(bars)
    cash = float(p.capital)
    pos = None
    pend = None
    pending_buy = None
    trades = []
    equity = []
    skipped = 0
    last_exit = -10 ** 9
    warm = max(warm, 70)
    blocked_buy = 0
    blocked_sell = 0

    def pc_of(i):
        return bars[i - 1]["close"] if i > 0 else 0.0

    def sell(i, sh, price, reason):
        nonlocal cash
        fee = _sell_fee(symbol, sh, price, p)
        cash += sh * price - fee
        pos["legs"].append((bars[i]["date"], price, sh, reason, fee))
        pos["shares"] -= sh

    def close_trade(i):
        nonlocal pos, last_exit
        sell_net = sum(pr * sh - fee for _, pr, sh, _, fee in pos["legs"])
        cost = pos["shares0"] * pos["entry"] + pos["buy_fee"]
        pnl = sell_net - cost
        trades.append({
            "symbol": symbol, "entry_date": pos["entry_date"],
            "exit_date": pos["legs"][-1][0], "entry": pos["entry"],
            "exit": pos["legs"][-1][1], "shares": pos["shares0"], "pnl": pnl,
            "r": pnl / (pos["shares0"] * pos["dist"]) if pos["dist"] > 0 else 0.0,
            "bars": i - pos["entry_bar"],
            "note": "；".join(lg[3] for lg in pos["legs"]),
        })
        pos = None
        last_exit = i

    for i in range(warm, n):
        b = bars[i]
        pc = pc_of(i)
        # 0) 昨日触发二次进场 → 今开成交（买入当根不计入持仓管理）
        if pending_buy is not None and pending_buy["bar"] == i and pos is None:
            entry = _entry_exec_price(b, pc, symbol, p)
            if entry is None:                      # 一字涨停买不到 → 放弃本次
                pending_buy = None
                skipped += 1
                blocked_buy += 1
            else:
                stop = pending_buy["stop"]
                atr_t = pending_buy["atr"] or 0.0
                dist = entry - stop
                floor = p.min_stop_atr * atr_t
                if dist < floor:
                    dist = floor
                    stop = entry - dist
                if dist <= 0 or dist / entry > p.max_stop_pct / 100:
                    skipped += 1
                else:
                    shares, _ = position_size(entry, dist, p)
                    if shares < 100:
                        skipped += 1
                    else:
                        cost = shares * entry
                        fee = _buy_fee(shares, entry, p)
                        cash -= cost + fee
                        pos = {
                            "entry_bar": i, "entry_date": b["date"],
                            "entry": entry, "stop": stop, "dist": dist,
                            "shares0": shares, "shares": shares,
                            "tp1": entry + p.tp1 * dist, "tp1_done": False,
                            "buy_fee": fee, "legs": [], "hi": 0.0,
                            "exit_pending": None,
                        }
                pending_buy = None

        # 1) 持仓管理（T+1：买入当根不动作，次日起可止损/止盈）
        if pos is not None and i > pos["entry_bar"]:
            exited, blk = step_position(
                pos, b, pc, symbol, p,
                lambda px, sh, why: sell(i, sh, px, why))
            blocked_sell += blk
            if exited:
                close_trade(i)

        # 2) 推进二次进场等待状态（昨日及更早的方向确立K线 → 调整 → 再突破）
        if pos is None and pend is not None and i > pend["bo_bar"]:
            pend, trig = reentry_update(pend, i, b, p)
            if pend is not None and trig:
                atr_t = ind["atr"][i] or ind["atr"][pend["bo_bar"]] or ind["atr"][-1] or 0.0
                pending_buy = {"bar": i + 1, "stop": pend["stop"], "atr": atr_t}
                pend = None

        # 3) 昨日收盘出现方向确立K线 → 建立等待状态
        if pos is None and pend is None and pending_buy is None:
            j = i - 1
            if j >= warm and i - last_exit > p.cooldown:
                sig, _ = signal_at(bars, ind, j, p)
                if sig:
                    pend = {"bo_bar": j, "hi": bars[j]["high"],
                            "box_high": sig["box_high"], "adj_low": None}

        # 4) 阶段最高价在收盘后更新
        if pos is not None:
            pos["hi"] = max(pos["hi"], b["high"])
        equity.append(cash + (pos["shares"] * b["close"] if pos else 0.0))

    if pos:                                   # 数据结束强制平仓
        i = n - 1
        sell(i, pos["shares"], bars[i]["close"], "回测结束平仓")
        close_trade(i)
        equity[-1] = cash
    info = {"blocked_buy": blocked_buy, "blocked_sell": blocked_sell}
    return trades, equity, skipped, info


def summarize_trades(trades, equity, bars, warm, p, skipped, info=None):
    """回测汇总，字段与 zuanqian.summarize 对齐，便于复用其打印函数。
    info 可带 blocked_buy/blocked_sell（涨跌停无法成交次数）。"""
    eq = equity or [p.capital]
    final = eq[-1]
    peak, max_dd = -1.0, 0.0
    for v in eq:
        peak = max(peak, v)
        if peak > 0:
            max_dd = min(max_dd, (v / peak - 1) * 100)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    bench = (bars[-1]["close"] / bars[warm]["close"] - 1) * 100 if len(bars) > warm else 0.0
    dates = [b["date"] for b in bars[warm:]]
    r_vals = [t["r"] for t in trades]
    avg_win = sum(t["r"] for t in wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(t["r"] for t in losses) / len(losses)) if losses else 0.0
    info = info or {}
    return {
        "trades": trades, "final": final,
        "total_ret": (final / p.capital - 1) * 100, "max_dd": max_dd,
        "n": len(trades),
        "win_rate": len(wins) / len(trades) * 100 if trades else 0.0,
        "avg_r": sum(r_vals) / len(r_vals) if r_vals else 0.0,
        "pf": gw / gl if gl > 0 else float("inf"),
        "avg_win_r": avg_win, "avg_loss_r": avg_loss,
        "bench": bench, "skipped": skipped,
        "blocked_buy": info.get("blocked_buy", 0),
        "blocked_sell": info.get("blocked_sell", 0),
        "start_date": bars[warm]["date"] if len(bars) > warm else "-",
        "end_date": bars[-1]["date"] if bars else "-",
        "bars": max(0, len(bars) - warm),
        "yearly": yearly_stats(trades),
        "monthly": monthly_returns(dates, eq, p.capital),
    }


def sample_warning(st, p):
    """样本量提示: 交易笔数过少时给出不可信警示，返回提示文本或空串。"""
    n = st.get("n", 0)
    if n == 0:
        return "区间内 0 笔成交，参数过严或样本不足，无法评估胜率"
    if n < p.min_trades:
        need = max(0, p.min_trades - n)
        return f"样本仅有 {n} 笔（< {p.min_trades} 笔），胜率/平均R 统计上不可信，建议放宽参数或拉长 --days 再补至少 {need} 笔"
    return ""


def backtest_symbol(name, symbol, p):
    """拉取历史日K并回测单只标的，返回 (name, symbol, st) 或 None。"""
    try:
        bars = fetch_kline_retry(symbol, min(p.days, 800), use_cache=not p.no_cache)
    except (OSError, ValueError) as e:
        print(DIM + f"{name} {symbol} 获取失败: {e}" + RESET)
        return None
    warm = max(p.ma_long + 20, 70)
    if len(bars) < warm + 30:
        print(DIM + f"{name} {symbol} 数据不足（{len(bars)}根），跳过" + RESET)
        return None
    ind = compute_indicators(bars, p)
    trades, eq, skipped, info = run_backtest(symbol, bars, ind, p, warm)
    return name, symbol, summarize_trades(trades, eq, bars, warm, p, skipped, info)



def _print_trade_table(trades, with_name=False):
    """打印逐笔交易明细表（单标的 10 列；组合级多一列名称）。"""
    if with_name:
        header = ("#", "名称", "买入日", "卖出日", "买入价", "卖出价", "股数",
                  "净盈亏", "R", "天", "出场")
        widths = [4, 10, 11, 11, 9, 9, 7, 11, 7, 4, 24]
    else:
        header = ("#", "买入日", "卖出日", "买入价", "卖出价", "股数",
                  "净盈亏", "R", "天", "出场")
        widths = [4, 11, 11, 9, 9, 7, 11, 7, 4, 26]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    off = 1 if with_name else 0
    for k, t in enumerate(trades, 1):
        cells = [pad(str(k), widths[0])]
        if with_name:
            cells.append(pad(str(t.get("name", "")), widths[1]))
        cells += [
            pad(t["entry_date"], widths[1 + off]),
            pad(t["exit_date"], widths[2 + off]),
            pad(f"{t['entry']:.2f}", widths[3 + off], "right"),
            pad(f"{t['exit']:.2f}", widths[4 + off], "right"),
            pad(str(t["shares"]), widths[5 + off], "right"),
            pad(f"{t['pnl']:+,.0f}", widths[6 + off], "right"),
            pad(f"{t['r']:+.2f}", widths[7 + off], "right"),
            pad(str(t["bars"]), widths[8 + off], "right"),
            pad(t["note"], widths[9 + off]),
        ]
        cells[6 + off] = paint(t["pnl"], cells[6 + off])
        cells[7 + off] = paint(t["r"], cells[7 + off])
        print(" ".join(cells))

def print_backtest_detail(name, symbol, st, p):
    """单标的回测报告（复用 zuanqian 的分年度/月度块）。"""
    print(f"\n{BOLD}{name} {symbol}{RESET}  {DIM}{st['start_date']} ~ {st['end_date']}"
          f"（{st['bars']}根K线）{RESET}")
    print("─" * 66)
    eq_s = paint(st["total_ret"], f"{st['final']:,.0f}（{st['total_ret']:+.2f}%）")
    bench_s = paint(st["bench"], f"{st['bench']:+.2f}%")
    print(f"期末权益    {eq_s}   基准买入持有: {bench_s}")
    print(f"最大回撤    {st['max_dd']:.2f}%")
    pf = f"{st['pf']:.2f}" if st["pf"] != float("inf") else "∞"
    print(f"交易次数    {st['n']}   胜率 {st['win_rate']:.1f}%   平均R {st['avg_r']:+.2f}   "
          f"盈亏比 {pf}（均盈 {st['avg_win_r']:+.2f}R / 均亏 -{st['avg_loss_r']:.2f}R）")
    if st["skipped"] or st.get("blocked_buy") or st.get("blocked_sell"):
        print(DIM + f"跳过信号    {st['skipped']} 个（止损过宽/资金不足一手）"
                    + (f" · 一字涨停无法买入 {st['blocked_buy']} 次" if st.get("blocked_buy") else "")
                    + (f" · 跌停无法卖出顺延 {st['blocked_sell']} 次" if st.get("blocked_sell") else "")
                    + RESET)
    warn = sample_warning(st, p)
    if warn:
        print((RED if not st["trades"] else "") + f"⚠ {warn}" + RESET)
    if not st["trades"]:
        print(DIM + "区间内无成交信号" + RESET)
        return
    _print_trade_table(st["trades"])
    print_yearly(st["yearly"])
    print_monthly(st["monthly"])


def print_backtest_summary(results, p):
    """多标的回测汇总 + 全样本合计胜率。"""
    print(BOLD + f"\n会议纪要趋势回测汇总（tp1={p.tp1:g}R减半 · 中值止盈线 · 单笔风险{p.risk:g}% · "
          f"单只≤{p.max_pos_pct:g}%）" + RESET)
    header = ("名称", "代码", "交易", "胜率", "平均R", "盈亏比", "总收益", "回撤", "基准")
    widths = [10, 9, 4, 5, 7, 6, 8, 7, 8]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    all_trades = []
    for name, sym, st in results:
        all_trades += st["trades"]
        pf = f"{st['pf']:.2f}" if st["pf"] != float("inf") else "∞"
        row = [
            pad(name, widths[0]), pad(sym, widths[1]),
            pad(str(st["n"]), widths[2], "right"),
            pad(f"{st['win_rate']:.0f}%", widths[3], "right"),
            pad(f"{st['avg_r']:+.2f}", widths[4], "right"),
            pad(pf, widths[5], "right"),
            pad(f"{st['total_ret']:+.1f}%", widths[6], "right"),
            pad(f"{st['max_dd']:.1f}%", widths[7], "right"),
            pad(f"{st['bench']:+.1f}%", widths[8], "right"),
        ]
        row[6] = paint(st["total_ret"], row[6])
        print(" ".join(row))
    if len(results) > 1:
        wins = [t for t in all_trades if t["pnl"] > 0]
        losses = [t for t in all_trades if t["pnl"] <= 0]
        gw = sum(t["pnl"] for t in wins)
        gl = -sum(t["pnl"] for t in losses)
        avg = lambda xs: sum(xs) / len(xs) if xs else 0.0
        avg_win = avg([t["r"] for t in wins])
        avg_loss = abs(avg([t["r"] for t in losses]))
        payoff = avg_win / avg_loss if avg_loss > 0 else float("inf")
        pf = gw / gl if gl > 0 else float("inf")
        wr = len(wins) / len(all_trades) * 100 if all_trades else 0.0
        pf_s = "∞" if pf == float("inf") else f"{pf:.2f}"
        payoff_s = "∞" if payoff == float("inf") else f"{payoff:.2f}"
        print(f"\n{BOLD}全部样本合计{RESET}: 交易 {len(all_trades)} 笔 · "
              f"胜率 {wr:.1f}% · 平均R {avg([t['r'] for t in all_trades]):+.2f} · "
              f"盈亏比 {pf_s}")
        print(DIM + f"  均盈 {avg_win:+.2f}R / 均亏 -{avg_loss:.2f}R · "
              f"均盈/均亏 {payoff_s}（价格口径，未加杠杆）" + RESET)


def save_backtest_csv(path, results):
    """回测逐笔交易导出 CSV（utf-8-sig）。兼容单标的与组合级结果
    （组合级交易自带 name/symbol，单标的沿用结果元组）。"""
    rows = []
    for name, sym, st in results:
        for t in st["trades"]:
            tname = t.get("name") or name
            tsym = t.get("symbol") or sym
            code = tsym[2:] if len(tsym) > 2 else tsym
            exit_s = (f"{t['exit']:.3f}" if code.startswith(("15", "51"))
                      else f"{t['exit']:.2f}")
            rows.append([tname, code, t["entry_date"], t["exit_date"],
                         f"{t['entry']:.2f}", exit_s,
                         t["shares"], f"{t['pnl']:+.0f}", f"{t['r']:+.2f}",
                         t["bars"], t["note"]])
    if not rows:
        print("没有可导出的交易")
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["名称", "代码", "买入日", "卖出日", "买入价", "卖出价",
                    "股数", "净盈亏", "R", "天数", "出场"])
        w.writerows(rows)
    print(f"\n已导出 {len(rows)} 笔交易 → {path}")


# ---------------------------------------------------------------- 组合级回测

def fetch_pdata(items, p):
    """并行拉取多标的日K + 指标，返回 (pdata, failed)。
    pdata: [(name, symbol, bars, ind, industry)], 只保留数据足够的标的。"""
    def work(item):
        try:
            bars = fetch_kline_retry(item["symbol"], min(p.days, 800),
                                     use_cache=not p.no_cache)
        except (OSError, ValueError) as e:
            return None, f"{item['name']} {item['symbol']}: {e}"
        if len(bars) < max(p.ma_long + 20, 70) + 30:
            return None, f"{item['name']} 数据不足（{len(bars)}根）"
        return (item["name"], item["symbol"], bars,
                compute_indicators(bars, p), item.get("industry") or "-"), ""

    pdata, failed = [], []
    workers = max(1, min(p.workers, 32))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(work, it) for it in items]
        for fut in as_completed(futs):
            try:
                row, err = fut.result()
            except Exception as e:          # 单只异常不中断整批
                failed.append(str(e)[:80])
                continue
            if row:
                pdata.append(row)
            elif err:
                failed.append(err)
    return pdata, failed


def run_portfolio_backtest(pdata, p):
    """组合级回测: 全部标的共享一个资金池、并行持仓（每标的最多 1 笔）。
    纪要组合约束在此生效: 最多同时持仓 max_pos 只、总仓位 ≤ max_total_pct% 初始资金、
    同行业互斥（行业已知且已有持仓则跳过）、单只 ≤ max_pos_pct% 且单笔风险 risk%；
    每日先处理持仓退出释放资金，再处理入场；T+1、滑点/涨跌停同单只回测口径。
    pdata: [(name, symbol, bars, ind, industry)]
    返回 (trades, equity_curve, info)。"""
    date_index = {sym: {b["date"]: i for i, b in enumerate(bars)}
                  for _, sym, bars, _, _ in pdata}
    all_dates = sorted(set().union(*(date_index[sym].keys()
                                     for _, sym, _, _, _ in pdata)))
    warm = max(p.ma_long + 20, 70)
    cash = float(p.capital)
    positions = {}        # sym -> 持仓
    pendings = {}         # sym -> 二次进场等待状态
    pending_buys = {}     # sym -> 次日开盘待买
    last_exit = {}        # sym -> 最近平仓 bar
    trades, equity = [], []
    blocked_buy = blocked_sell = 0
    max_conc = 0
    conc_sum = util_sum = 0.0
    days = 0

    def mark_equity():
        return cash + sum(pos["shares"] * pos["last_close"] for pos in positions.values())

    def sell(sym, pos, date, sh, price, reason):
        nonlocal cash
        fee = _sell_fee(sym, sh, price, p)
        cash += sh * price - fee
        pos["legs"].append((date, price, sh, reason, fee))
        pos["shares"] -= sh

    def close_pos(sym, pos, i):
        sell_net = sum(pr * sh - fee for _, pr, sh, _, fee in pos["legs"])
        cost = pos["shares0"] * pos["entry"] + pos["buy_fee"]
        pnl = sell_net - cost
        trades.append({
            "name": pos["name"], "symbol": sym,
            "entry_date": pos["entry_date"], "exit_date": pos["legs"][-1][0],
            "entry": pos["entry"], "exit": pos["legs"][-1][1],
            "shares": pos["shares0"], "pnl": pnl,
            "r": pnl / (pos["shares0"] * pos["dist"]) if pos["dist"] > 0 else 0.0,
            "bars": i - pos["entry_idx"],
            "note": "；".join(lg[3] for lg in pos["legs"]),
        })
        last_exit[sym] = i
        del positions[sym]

    for d in all_dates:
        # 1) 持仓退出
        for name, sym, bars, ind, industry in pdata:
            pos = positions.get(sym)
            if pos is None:
                continue
            idx = date_index[sym].get(d)
            if idx is None:
                continue                       # 停牌沿用昨收
            b = bars[idx]
            pos["last_close"] = b["close"]
            pos["exit_idx"] = idx
            if idx <= pos["entry_idx"]:        # T+1
                continue
            pc = bars[idx - 1]["close"] if idx > 0 else 0.0
            exited, blk = step_position(
                pos, b, pc, sym, p,
                lambda px, sh, why, _sym=sym, _pos=pos, _d=d: sell(_sym, _pos, _d, sh, px, why))
            blocked_sell += blk
            if exited:
                close_pos(sym, pos, idx)
        for _, sym, bars, _, _ in pdata:
            pos = positions.get(sym)
            if pos is not None and pos.get("exit_idx") is not None:
                idx = pos["exit_idx"]
                pos["hi"] = max(pos["hi"], bars[idx]["high"])   # 阶段最高价收盘后更新

        # 2) 入场: 先处理昨收触发的二次进场 → 今开买入
        for name, sym, bars, ind, industry in pdata:
            if sym in positions:
                continue
            idx = date_index[sym].get(d)
            if idx is None:
                continue
            b = bars[idx]
            pc = bars[idx - 1]["close"] if idx > 0 else 0.0
            pb = pending_buys.get(sym)
            if pb is not None and pb["bar"] == idx:
                entry = _entry_exec_price(b, pc, sym, p)
                if entry is None:
                    pending_buys.pop(sym, None)
                    blocked_buy += 1
                    continue
                if len(positions) >= p.max_pos:
                    pending_buys.pop(sym, None)     # 无空位，放弃
                    continue
                if industry and industry != "-" and any(
                        pp["industry"] == industry for pp in positions.values()):
                    pending_buys.pop(sym, None)     # 同行业已有持仓
                    continue
                stop = pb["stop"]
                dist = entry - stop
                floor = p.min_stop_atr * (pb["atr"] or 0.0)
                if dist < floor:
                    dist, stop = floor, entry - floor
                if dist <= 0 or dist / entry > p.max_stop_pct / 100:
                    pending_buys.pop(sym, None)
                    continue
                equity_now = mark_equity()
                by_risk = int(equity_now * p.risk / 100 / dist / 100) * 100
                shares = by_risk
                if p.max_pos_pct > 0:
                    shares = min(shares, int(p.capital * p.max_pos_pct / 100 / entry / 100) * 100)
                if shares * entry > cash:
                    shares = int(cash / entry / 100) * 100
                if p.max_total_pct > 0:              # 总仓位上限按初始资金计
                    held = sum(pp["shares"] * pp["last_close"] for pp in positions.values())
                    room = p.capital * p.max_total_pct / 100 - held
                    if shares * entry > room:
                        shares = int(room / entry / 100) * 100 if room > 0 else 0
                if shares < 100:
                    pending_buys.pop(sym, None)
                    continue
                cost = shares * entry
                fee = _buy_fee(shares, entry, p)
                cash -= cost + fee
                positions[sym] = {
                    "name": name, "symbol": sym, "entry_idx": idx, "entry_date": b["date"],
                    "entry": entry, "stop": stop, "dist": dist,
                    "shares0": shares, "shares": shares,
                    "tp1": entry + p.tp1 * dist, "tp1_done": False,
                    "buy_fee": fee, "legs": [], "hi": b["high"], "exit_pending": None,
                    "last_close": b["close"], "exit_idx": idx, "industry": industry,
                }
                max_conc = max(max_conc, len(positions))
                pending_buys.pop(sym, None)
                continue
            # 推进二次进场：先看昨日收盘方向确立K线，再推进等待状态
            if sym in pendings:
                pend = pendings[sym]
                if idx > pend["bo_bar"]:
                    pend, trig = reentry_update(pend, idx, b, p)
                    if pend is None:
                        pendings.pop(sym, None)
                    else:
                        pendings[sym] = pend
                        if trig:
                            atr_t = (ind["atr"][idx] or ind["atr"][pend["bo_bar"]]
                                     or ind["atr"][-1] or 0.0)
                            pending_buys[sym] = {"bar": idx + 1, "stop": pend["stop"],
                                                 "atr": atr_t}
                            pendings.pop(sym, None)
                continue
            j = idx - 1
            if j < warm or idx - last_exit.get(sym, -10 ** 9) <= p.cooldown:
                continue
            sig, _ = signal_at(bars, ind, j, p)
            if sig:
                pendings[sym] = {"bo_bar": j, "hi": bars[j]["high"],
                                 "box_high": sig["box_high"], "adj_low": None}

        eq = mark_equity()
        equity.append(eq)
        conc_sum += len(positions)
        if eq > 0:
            util_sum += (eq - cash) / eq
        days += 1

    for sym, pos in list(positions.items()):
        i = pos["exit_idx"]
        sell(sym, pos, pos["entry_date"], pos["shares"], pos["last_close"], "回测结束平仓")
        sell_net = sum(pr * sh - fee for _, pr, sh, _, fee in pos["legs"])
        cost = pos["shares0"] * pos["entry"] + pos["buy_fee"]
        pnl = sell_net - cost
        trades.append({
            "name": pos["name"], "symbol": sym,
            "entry_date": pos["entry_date"], "exit_date": pos["legs"][-1][0],
            "entry": pos["entry"], "exit": pos["legs"][-1][1],
            "shares": pos["shares0"], "pnl": pnl,
            "r": pnl / (pos["shares0"] * pos["dist"]) if pos["dist"] > 0 else 0.0,
            "bars": i - pos["entry_idx"],
            "note": "；".join(lg[3] for lg in pos["legs"]),
        })
    if equity:
        equity[-1] = cash
    info = {
        "blocked_buy": blocked_buy, "blocked_sell": blocked_sell,
        "max_conc": max_conc, "avg_conc": conc_sum / days if days else 0.0,
        "avg_util": util_sum / days if days else 0.0,
        "start_date": all_dates[0] if all_dates else "-",
        "end_date": all_dates[-1] if all_dates else "-",
        "bars": days, "dates": all_dates,
    }
    return trades, equity, info


def summarize_portfolio_backtest(trades, equity, info, p, pdata):
    """组合级回测汇总，字段与 print_backtest_detail 兼容。"""
    eq = equity or [p.capital]
    final = eq[-1]
    peak, max_dd = -1.0, 0.0
    for v in eq:
        peak = max(peak, v)
        if peak > 0:
            max_dd = min(max_dd, (v / peak - 1) * 100)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    warm = max(p.ma_long + 20, 70)
    rets = [bars[-1]["close"] / bars[warm]["close"] - 1
            for _, _, bars, _, _ in pdata if len(bars) > warm]
    bench = sum(rets) / len(rets) * 100 if rets else 0.0
    avg_r = sum(t["r"] for t in trades) / len(trades) if trades else 0.0
    return {
        "trades": trades, "final": final,
        "total_ret": (final / p.capital - 1) * 100, "max_dd": max_dd,
        "n": len(trades),
        "win_rate": len(wins) / len(trades) * 100 if trades else 0.0,
        "avg_r": avg_r,
        "pf": gw / gl if gl > 0 else float("inf"),
        "avg_win_r": sum(t["r"] for t in wins) / len(wins) if wins else 0.0,
        "avg_loss_r": abs(sum(t["r"] for t in losses) / len(losses)) if losses else 0.0,
        "bench": bench,
        "skipped": 0,
        "blocked_buy": info.get("blocked_buy", 0),
        "blocked_sell": info.get("blocked_sell", 0),
        "start_date": info.get("start_date", "-"),
        "end_date": info.get("end_date", "-"),
        "bars": info.get("bars", 0),
        "yearly": yearly_stats(trades),
        "monthly": monthly_returns(info.get("dates", []), eq, p.capital),
        "info": info,
    }


def print_portfolio_backtest(st, p, n_syms):
    """组合级回测报告。"""
    info = st["info"]
    print(f"\n{BOLD}组合级回测（共享资金池 · 最多 {p.max_pos} 只 · 总仓≤{p.max_total_pct:g}% · "
          f"单只≤{p.max_pos_pct:g}% · 同行业互斥）{RESET}")
    print(f"{DIM}{st['start_date']} ~ {st['end_date']}（{st['bars']}个交易日 · {n_syms} 只标的）{RESET}")
    print("─" * 66)
    eq_s = paint(st["total_ret"], f"{st['final']:,.0f}（{st['total_ret']:+.2f}%）")
    bench_s = paint(st["bench"], f"{st['bench']:+.2f}%")
    print(f"期末权益    {eq_s}   基准（等权平均买入持有）: {bench_s}")
    print(f"最大回撤    {st['max_dd']:.2f}%   平均持仓 {info['avg_conc']:.1f} 只（峰值 {info['max_conc']}）"
          f"   平均仓位 {info['avg_util'] * 100:.1f}%")
    pf = f"{st['pf']:.2f}" if st["pf"] != float("inf") else "∞"
    print(f"交易次数    {st['n']}   胜率 {st['win_rate']:.1f}%   平均R {st['avg_r']:+.2f}   "
          f"盈亏比 {pf}（均盈 {st['avg_win_r']:+.2f}R / 均亏 -{st['avg_loss_r']:.2f}R）")
    if st.get("blocked_buy") or st.get("blocked_sell"):
        print(DIM + f"一字涨停无法买入 {st['blocked_buy']} 次 · "
                    f"跌停无法卖出顺延 {st['blocked_sell']} 次" + RESET)
    warn = sample_warning(st, p)
    if warn:
        print((RED if not st["trades"] else "") + f"⚠ {warn}" + RESET)
    if not st["trades"]:
        print(DIM + "区间内无成交信号" + RESET)
        return
    _print_trade_table(st["trades"], with_name=True)
    print_yearly(st["yearly"])
    print_monthly(st["monthly"])


# ---------------------------------------------------------------- 5分钟补充（纪要：小级别破位）

def fetch_m5(symbol, count=320):
    """腾讯5分钟K线（不复权），多域名切换；返回 [{date, time, open, close, high, low, vol}]。"""
    urls = ("https://web.ifzq.gtimg.cn/appstock/app/kline/mkline?param={},m5,,{}",
            "https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={},m5,,{}",
            "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/kline/mkline?param={},m5,,{}")
    data = None
    for tpl in urls:
        try:
            req = urllib.request.Request(tpl.format(symbol, min(count, 800)),
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            break
        except (OSError, ValueError):
            continue
    if data is None:
        raise OSError(f"5分钟K线接口不可用: {symbol}")
    node = (data.get("data") or {}).get(symbol) or {}
    bars = []
    for r in node.get("m5") or []:
        try:
            bars.append({
                "date": f"{r[0][:4]}-{r[0][4:6]}-{r[0][6:8]}",
                "time": f"{r[0][8:10]}:{r[0][10:12]}",
                "open": float(r[1]), "close": float(r[2]),
                "high": float(r[3]), "low": float(r[4]),
                "vol": float(r[5]) if len(r) > 5 and r[5] else 0.0,
            })
        except (ValueError, IndexError, TypeError):
            continue
    if not bars:
        raise OSError(f"5分钟K线为空: {symbol}")
    return bars


def m5_breakout(m5, p):
    """5分钟级别补充信号（纪要）: 日线未达标但5分钟大阴线破位。
    判定: 当根5分钟K线为阴线且实体 ≥ m5-body×20根5分钟ATR、跌破近 m5-look 根
    5分钟最低价（破位），且收盘仍在破位价下方；给出进场价=收盘、初始止损=
    当根最高价，达到 m5-tp 倍 R 后改用 5分钟 MA10 跟踪离场。
    返回 {date, time, entry, stop, tp, ma10} 或 None。"""
    if len(m5) < max(p.m5_look + 20, 30):
        return None
    closes = [b["close"] for b in m5]
    atr5 = atr_series(m5, 14)
    ma10 = sma_series(closes, 10)
    cur = m5[-1]
    a = atr5[-1]
    if not a:
        return None
    rng = cur["high"] - cur["low"]
    body = cur["open"] - cur["close"]
    if body <= 0 or body < p.m5_body * a:
        return None
    if rng <= 0 or (cur["high"] - cur["close"]) / rng < 0.6:
        return None
    prev_low = min(b["low"] for b in m5[-1 - p.m5_look:-1])
    if cur["close"] > prev_low:
        return None                                # 未破位
    stop = cur["high"]
    dist = stop - cur["close"]
    if dist <= 0:
        return None
    dist_pct = dist / cur["close"] * 100
    if dist_pct < p.m5_min_stop or dist_pct > p.m5_max_stop:
        return None          # 破位K线过窄/过宽，不构成可执行信号
    return {"date": cur["date"], "time": cur["time"], "entry": cur["close"],
            "stop": stop, "tp": cur["close"] + p.m5_tp * dist,
            "ma10": ma10[-1], "atr": a,
            "bar_low": prev_low}


def run_m5_scan(items, p):
    """5分钟补充扫描: 逐只检查是否出现大阴线破位，输出明细。"""
    print(BOLD + f"5分钟补充扫描（大阴线破位：实体≥{p.m5_body:g}×ATR5、跌破前{p.m5_look}根低点、"
          f"止损距离 {p.m5_min_stop:g}~{p.m5_max_stop:g}%；目标 {p.m5_tp:g}R 后按 MA10 跟踪）" + RESET)
    header = ("名称", "代码", "时间", "收盘", "破位价", "止损", "R%", "初始目标", "MA10", "备注")
    widths = [10, 9, 6, 8, 8, 8, 5, 8, 8, 18]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    hits = 0
    for it in items:
        try:
            m5 = fetch_m5(it["symbol"])
        except (OSError, ValueError) as e:
            print(DIM + f"{it['name']} {it['symbol']} 失败: {e}" + RESET)
            continue
        sig = m5_breakout(m5, p)
        if not sig:
            continue
        hits += 1
        cells = [
            pad(it["name"], widths[0]), pad(it["symbol"], widths[1]),
            pad(sig["time"], widths[2]),
            pad(f"{sig['entry']:.2f}", widths[3], "right"),
            pad(f"{sig['bar_low']:.2f}", widths[4], "right"),
            pad(f"{sig['stop']:.2f}", widths[5], "right"),
            pad(f"{(sig['stop'] - sig['entry']) / sig['entry'] * 100:.1f}", widths[6], "right"),
            pad(f"{sig['tp']:.2f}", widths[7], "right"),
            pad(f"{sig['ma10']:.2f}" if sig["ma10"] else "-", widths[8], "right"),
            pad("5分钟破位·非核心模式", widths[9]),
        ]
        print(" ".join(cells))
    print(DIM + "─" * 66 + RESET)
    print(f"命中 {hits} 只（需要盯盘，纪要建议仅作补充、不作核心模式）" if hits
          else "无 5 分钟破位信号")
    print(DIM + "提示: 5分钟K线为不复权价格；仅供学习研究，不构成投资建议。" + RESET)
    return 0


# ---------------------------------------------------------------- 输出

def fmt_price(symbol, v):
    """价格格式: 股票 2 位小数、ETF（代码 15/51 开头）3 位，与 stock.py 口径一致。"""
    if v is None:
        return "—"
    dec = 3 if symbol[2:].startswith(("15", "51")) else 2
    return f"{v:.{dec}f}"


def print_rows(rows, p):
    header = ("#", "名称", "代码", "行业", "状态", "收盘", "ATR%", "箱体", "根数",
              "触发/进场", "止损", "止损%", "止盈1", "股数", "仓位%", "备注")
    widths = [4, 10, 8, 8, 12, 7, 5, 15, 4, 8, 7, 5, 7, 7, 5, 16]
    aligns = ["left", "left", "left", "left", "left", "right", "right", "left",
              "right", "right", "right", "right", "right", "right", "right", "left"]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    for k, (item, d) in enumerate(rows, 1):
        sym = item["symbol"]
        st_cell = pad(d["status"], widths[4])
        if d["action"] == "entry":
            st_cell = RED + st_cell + RESET
        elif d["action"] == "box":
            st_cell = DIM + st_cell + RESET
        cells = [
            str(k),
            trunc(item["name"], 10),
            item["code"],
            trunc(item["industry"] or "-", 8),
            None,
            fmt_price(sym, d["close"]),
            f"{d['atr_pct']:.1f}",
            f"{fmt_price(sym, d['box_low'])}~{fmt_price(sym, d['box_high'])}",
            str(d["L"]),
            fmt_price(sym, d["trigger"]),
            fmt_price(sym, d["stop"]),
            f"{d['dist_pct']:.1f}" if d["dist_pct"] is not None else "—",
            fmt_price(sym, d["tp1"]),
            f"{d['shares']:,}" if d["shares"] >= 100 else "—",
            f"{d['pct']:.1f}" if d["shares"] >= 100 else "—",
            trunc(d["note"], 16),
        ]
        out = []
        for idx, (c, w, a) in enumerate(zip(cells, widths, aligns)):
            out.append(st_cell if idx == 4 else pad(c, w, a))
        print(" ".join(out))


def save_csv(path, rows, p):
    """导出选股结果 CSV（utf-8-sig）；无命中时也写出表头，便于确认已执行。"""
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "行业", "状态", "数据日期", "方向确立日", "触发日",
                    "收盘", "ATR%", "箱体低", "箱体高", "箱体根数", "触发/买入价",
                    "止损价", "止损距离%", "止盈1价", "建议股数", "仓位%", "备注"])
        for item, d in rows:
            sym = item["symbol"]
            w.writerow([item["code"], item["name"], item["industry"], d["status"],
                        d["date"], d["signal_date"], d["trigger_date"],
                        fmt_price(sym, d["close"]), f"{d['atr_pct']:.2f}",
                        fmt_price(sym, d["box_low"]), fmt_price(sym, d["box_high"]),
                        d["L"], fmt_price(sym, d["trigger"]), fmt_price(sym, d["stop"]),
                        f"{d['dist_pct']:.1f}" if d["dist_pct"] is not None else "",
                        fmt_price(sym, d["tp1"]),
                        d["shares"] if d["shares"] >= 100 else "",
                        f"{d['pct']:.1f}" if d["shares"] >= 100 else "",
                        d["detail"]])


# ---------------------------------------------------------------- 入口

def build_parser():
    ap = argparse.ArgumentParser(
        description="会议纪要·趋势交易选股体系（四共振 + 标准K线 + 二次进场）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("targets", nargs="*", help="只检查指定代码/名称（留空=默认全市场）")
    ap.add_argument("--watchlist", action="store_true",
                    help="只检查自选股（src/*.md 经 stocks.json 映射），忽略全市场列表")
    ap.add_argument("--all", action="store_true",
                    help="扫描全市场（默认行为，保留兼容）")
    ap.add_argument("--mode", choices=("all", "entry", "wait", "box"), default="all",
                    help="输出状态: all 全部 / entry 二次进场 / wait 等待二次进场 / box 预备箱体")
    ap.add_argument("--backtest", action="store_true",
                    help="回测模式: 默认全市场（加 --watchlist 自选股；给标的只测该标的）")
    ap.add_argument("--portfolio", action="store_true",
                    help="组合级回测（隐含 --backtest；共享资金池并行持仓）")
    ap.add_argument("--no-cache", action="store_true",
                    help="不使用本地K线缓存（默认缓存1小时，全市场扫描/回测加速）")
    ap.add_argument("--holdings", action="store_true",
                    help="持仓跟踪模式: 读取 jiyao_holdings.json，按规则提示今日动作")
    ap.add_argument("--m5", action="store_true",
                    help="5分钟补充扫描（默认全市场；加 --watchlist 自选股）")
    ap.add_argument("--add-holding", metavar="SPEC",
                    help="录入/更新持仓: 代码:股数:成本:止损[:行业]（写入 jiyao_holdings.json）")
    ap.add_argument("--del-holding", metavar="CODE", help="移出一条持仓（代码或 6 位数字）")
    ap.add_argument("--lookback", type=int, default=3,
                    help="二次进场信号回看最近几根K线")
    ap.add_argument("--full", action="store_true",
                    help="回测模式: 多标的时也输出每只完整交易明细")
    ap.add_argument("--top", type=int, default=40, help="最多显示多少行")
    ap.add_argument("--workers", type=int, default=12, help="并发线程数")
    ap.add_argument("--days", type=int, default=300, help="每只取多少根日K")
    ap.add_argument("--include-bj", action="store_true", help="全市场包含北交所")
    ap.add_argument("--csv", metavar="FILE",
                    help="结果导出 CSV（utf-8-sig；默认命令自动导出 jiyao_候选.csv）")
    g = ap.add_argument_group("预筛（全市场模式，缺失字段自动放行）")
    g.add_argument("--min-amount", type=float, default=2000, help="当日成交额下限（万元）")
    g.add_argument("--min-cap", type=float, default=30, help="流通市值下限（亿元，0=不限）")
    g.add_argument("--max-cap", type=float, default=0, help="流通市值上限（亿元，0=不限）")
    g.add_argument("--min-price", type=float, default=2.0, help="股价下限（元）")
    g.add_argument("--max-price", type=float, default=0, help="股价上限（元，0=不限）")
    g.add_argument("--max-pe", type=float, default=0,
                   help="市盈率(动)上限（0=不限；剔除亏损与高估，仅东财列表可用时生效）")
    g.add_argument("--min-chg", type=float, default=0,
                   help="当日涨幅下限%%（0=不限，设置后可大幅提速）")
    g2 = ap.add_argument_group("策略参数（纪要口径默认值）")
    g2.add_argument("--box-min", type=int, default=40, help="横盘箱体最短K线数（40≈2个月）")
    g2.add_argument("--box-max", type=int, default=120, help="横盘箱体最长K线数")
    g2.add_argument("--box-atr", type=float, default=3.0, help="箱体宽度上限 = 倍数×ATR")
    g2.add_argument("--std-kline-atr", type=float, default=2.0,
                    help="标准K线: 整根幅度下限 = 倍数×ATR")
    g2.add_argument("--purify-atr", type=float, default=2.0,
                    help="箱体净化: 箱体内整根幅度 ≥ 倍数×ATR 的大K线使箱体作废（0=不启用）")
    g2.add_argument("--body-atr", type=float, default=0.7, help="突破阳线实体下限 = 倍数×ATR")
    g2.add_argument("--vol-mult", type=float, default=1.2, help="突破量能下限 = 倍数×20日均量")
    g2.add_argument("--chase-atr", type=float, default=1.5, help="收盘超出箱体上沿多少倍ATR放弃")
    g2.add_argument("--ma-long", type=int, default=60, help="长均线周期（MA60 走平或上行）")
    g2.add_argument("--glue-pct", type=float, default=3.0,
                    help="均线粘合: (MA20 与长均线 max-min)/min ≤ N%%")
    g2.add_argument("--slope-lb", type=int, default=5, help="长均线方向比较的回看K线数")
    g2.add_argument("--atr-min", type=float, default=1.5, help="ATR摆动量下限%%（ATR/收盘）")
    g2.add_argument("--atr-max", type=float, default=6.0, help="ATR摆动量上限%%（超过不做）")
    g2.add_argument("--reentry-min", type=int, default=1,
                    help="二次进场: 突破后至少调整几根K线才可触发")
    g2.add_argument("--reentry-max", type=int, default=10,
                    help="二次进场: 调整超过几根K线作废")
    g2.add_argument("--watch-dist", type=float, default=5.0,
                    help="预备箱体: 收盘距箱体上沿上限%%")
    g2.add_argument("--ma-trend", type=int, default=0,
                    help="趋势过滤: 长均线须在 MA(trend) 上方（默认0=关闭，可设120；数据不足自动放行）")
    g2.add_argument("--m5-body", type=float, default=1.0,
                    help="5分钟补充: 大阴线实体下限 = 倍数×5分钟ATR")
    g2.add_argument("--m5-look", type=int, default=20,
                    help="5分钟补充: 跌破前多少根5分钟低点视为破位")
    g2.add_argument("--m5-tp", type=float, default=1.0,
                    help="5分钟补充: 初始目标 R 倍数（达到后改按 MA10 跟踪）")
    g2.add_argument("--m5-min-stop", type=float, default=0.5,
                    help="5分钟补充: 止损距离下限%%（破位K线过窄忽略）")
    g2.add_argument("--m5-max-stop", type=float, default=3.0,
                    help="5分钟补充: 止损距离上限%%（破位K线过宽忽略）")
    g3 = ap.add_argument_group("资金与风控")
    g3.add_argument("--capital", type=float, default=1_000_000, help="资金规模（元），用于建议股数")
    g3.add_argument("--risk", type=float, default=1.0, help="单笔风险占资金%%")
    g3.add_argument("--max-pos-pct", type=float, default=10.0,
                    help="单只最大开仓比例%%总资金（0=不限）")
    g3.add_argument("--max-pos", type=int, default=4, help="最多同时持仓只数（输出提示用）")
    g3.add_argument("--max-total-pct", type=float, default=40.0,
                    help="总仓位上限%%初始资金（输出提示用）")
    g3.add_argument("--tp1", type=float, default=2.0,
                    help="第一止盈R倍数（减半仓；纪要保证金盈利50%%≈2R，可按自身杠杆调整）")
    g3.add_argument("--commission", type=float, default=0.0003,
                    help="佣金率（回测用，双边，默认万3）")
    g3.add_argument("--stamp", type=float, default=0.0005,
                    help="印花税率（回测用，仅卖出，默认万5；ETF 建议 0）")
    g3.add_argument("--cooldown", type=int, default=3,
                    help="回测用: 平仓后冷却K线数（默认3）")
    g3.add_argument("--min-stop-atr", type=float, default=0.0,
                    help="最小止损距离 = 倍数×ATR（默认0=严格按调整低点）")
    g3.add_argument("--max-stop-pct", type=float, default=15.0,
                    help="止损距离占现价上限%%，超过放弃")
    g3.add_argument("--slippage", type=float, default=0.0005,
                    help="回测用: 单边滑点（默认万5）")
    g3.add_argument("--min-trades", type=int, default=20,
                    help="回测样本量下限: 少于该笔数给出样本不足警示")
    g4 = ap.add_argument_group("基本面过滤（东财业绩报表，缺失字段自动放行）")
    g4.add_argument("--min-roe", type=float, default=0.0,
                    help="加权ROE下限%%（0=不限；排除负ROE）")
    g4.add_argument("--require-profit", action="store_true",
                    help="要求最近报告期净利润为正（排除亏损）")
    g4.add_argument("--min-profit-yoy", type=float, default=0.0,
                    help="净利润同比增速下限%%（0=不限）")
    g4.add_argument("--min-rev-yoy", type=float, default=0.0,
                    help="营收同比增速下限%%（0=不限）")
    return ap


def _resolve_items(p):
    """解析标的集合: 指定标的 / 自选股（--watchlist）/ 全市场（默认）。
    返回 (items, scope)；全市场列表获取失败返回 (None, "")。"""
    if p.targets:
        config = load_config()
        items = []
        for name, sym in resolve_targets(p.targets, config):
            if not sym:
                print(f"未找到: {name}（可在 stocks.json 中补充代码映射）")
                continue
            items.append(_item(name, sym, "-"))
        return items, f"指定标的 {len(items)} 只"
    if p.watchlist:
        config = load_config()
        items = []
        for name, sym in watchlist(config):
            if not sym:
                print(DIM + f"跳过: {name}（stocks.json 无代码映射）" + RESET)
                continue
            items.append(_item(name, sym, "-"))
        return items, f"自选股 {len(items)} 只"
    print("拉取全市场列表（东财）...")
    try:
        universe, from_em = fetch_universe_any(p.include_bj)
    except (OSError, ValueError) as e:
        print(f"列表获取失败: {e}")
        print(DIM + "请检查网络/代理后重试；或用指定标的模式: python jiyao.py 600030" + RESET)
        return None, ""
    if not universe:
        print("列表为空，请稍后重试")
        return None, ""
    if not from_em:
        print(DIM + "备用列表无行业/市盈率字段（行业列显示 -，--max-pe 自动跳过）" + RESET)
    items = [u for u in universe if base_filter(u, p)]
    return items, f"全市场 {len(universe)} 只 → 预筛 {len(items)} 只"


def _item(name, sym, industry):
    """构造扫描条目（与全市场列表字段对齐，缺失字段为 None）。"""
    return {"code": sym[2:], "name": name, "symbol": sym, "industry": industry,
            "price": None, "chg": None, "amount": None, "float_mv": None,
            "pe": None}


def _apply_fin_filter(items, p, scope):
    """基本面过滤（ROE/净利增速/营收增速）；未传相关参数时原样返回。
    返回 (items, scope)；接口不可用时跳过过滤并提示。"""
    if not (p.min_roe > 0 or p.require_profit or p.min_profit_yoy > 0
            or p.min_rev_yoy > 0):
        return items, scope
    fins = fetch_fundamentals()
    if not fins:
        print(DIM + "基本面数据不可用（东财数据中心无响应），已跳过基本面过滤" + RESET)
        return items, scope
    kept = []
    matched = 0
    for it in items:
        f = fins.get(it["code"])
        ok, _ = fin_filter(f, p)
        if not ok:
            continue
        if f:
            it["industry"] = f.get("industry") or it.get("industry") or "-"
            it["fin"] = f
            matched += 1
        kept.append(it)
    print(DIM + f"基本面过滤 {len(items)} → {len(kept)} 只"
                f"（报告期 {next(iter(fins.values()), {}).get('period', '-')}，"
                f"匹配 {matched} 只）" + RESET)
    return kept, f"{scope} → 基本面过滤后 {len(kept)} 只"


def _run_backtest(items, p, scope):
    """回测模式入口: 组合级（--portfolio）或逐只汇总。返回退出码。"""
    print(BOLD + "会议纪要趋势回测（历史逐笔验证）" + RESET)
    print(f"{scope} · 取 {min(p.days, 800)} 根日K · "
          f"tp1={p.tp1:g}R减半 · 中值止盈线 · 单笔风险 {p.risk:g}% · "
          f"单只≤{p.max_pos_pct:g}% · 止损上限 {p.max_stop_pct:g}% · "
          f"滑点 {p.slippage * 10000:g}‱")
    if p.portfolio:
        pdata, failed = fetch_pdata(items, p)
        if failed:
            print(DIM + f"跳过 {len(failed)} 只（" + "；".join(failed[:3]) + "）" + RESET)
        if not pdata:
            print("没有可回测的数据")
            return 1
        trades, eq, info = run_portfolio_backtest(pdata, p)
        st = summarize_portfolio_backtest(trades, eq, info, p, pdata)
        print_portfolio_backtest(st, p, len(pdata))
        if p.csv:
            save_backtest_csv(p.csv, [("组合", "portfolio", st)])
    else:
        results = []
        for item in items:
            r = backtest_symbol(item["name"], item["symbol"], p)
            if r:
                results.append(r)
                if len(items) == 1 or p.full:
                    print_backtest_detail(r[0], r[1], r[2], p)
        if not results:
            print("没有可回测的数据")
            return 1
        if len(results) > 1:
            print_backtest_summary(results, p)
        if p.csv:
            save_backtest_csv(p.csv, results)
    print(DIM + "\n提示: 回测结果不代表未来收益，仅供学习研究，不构成投资建议。" + RESET)
    return 0


def _run_scan(items, p, scope, t0):
    """选股扫描入口（多线程逐只判定并输出）。返回退出码。"""
    counters = {"fail": 0, "short": 0, "wide": 0, "lot": 0}
    reasons = {}
    first_err = ""
    rows = []
    klines = max(MIN_BARS + 40, min(p.days, 800))
    done = 0
    workers = max(1, min(p.workers, 64))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(eval_one, it, p, klines) for it in items]
        for fut in as_completed(futs):
            kind, item, payload = fut.result()
            if kind in ("entry", "wait", "box"):
                rows.append((item, payload))
            elif kind in counters:
                counters[kind] += 1
                if kind == "fail" and not first_err:
                    first_err = str(payload or "")[:100]
            elif kind == "none":
                reasons[payload] = reasons.get(payload, 0) + 1
            done += 1
            if done % 25 == 0 or done == len(items):
                print(f"\r  检查进度 {done}/{len(items)}", end="", flush=True)
    print("\r" + " " * 44 + "\r", end="")

    stat = {"entry": 0, "wait": 0, "box": 0}
    for _, d in rows:
        stat[d["action"]] += 1
    if p.mode != "all":
        rows = [r for r in rows if r[1]["action"] == p.mode]
    rows.sort(key=lambda r: r[1]["sort"])
    hits = len(rows)
    all_rows = rows                      # CSV 导出全部命中，屏幕按 --top 截断
    rows = rows[: max(0, p.top)]

    extra = ""
    if counters["short"] or counters["fail"] or counters["wide"] or counters["lot"]:
        extra = (f"（数据不足 {counters['short']} · 失败 {counters['fail']}"
                 f" · 止损过宽剔除 {counters['wide']} · 门槛过高放弃 {counters['lot']}）")
        if first_err:
            extra += DIM + f" 首个错误: {first_err}" + RESET
        if counters["fail"] > len(items) * 0.2:
            extra += DIM + " 失败过多: 可能被数据源临时限流，建议降低 --workers 或稍后重试" + RESET
    print(BOLD + f"会议纪要趋势选股（横盘≥{p.box_min}根 ≤{p.box_atr:g}×ATR · "
          f"均线粘合≤{p.glue_pct:g}% · ATR {p.atr_min:g}~{p.atr_max:g}% · "
          f"标准K线≥{p.std_kline_atr:g}×ATR · 二次进场调整≤{p.reentry_max}根）" + RESET)
    print(f"{scope} {extra}")
    breakdown = (f"（二次进场 {stat['entry']} · 等待二次进场 {stat['wait']} · "
                 f"预备箱体 {stat['box']}）")
    print(f"命中 {hits} 只" + breakdown
          + (f"，显示前 {len(rows)} 只" if len(rows) < hits else ""))
    holdings, used_pct, sectors = holdings_state(p.capital)
    for note in portfolio_gate(rows, p, holdings, used_pct, sectors):
        print((RED if "上限" in note or "同行业" in note else DIM) + "  · " + note + RESET)
    if reasons:
        top_r = sorted(reasons.items(), key=lambda kv: -kv[1])[:4]
        print(DIM + "未命中主因: " + "、".join(f"{k} {v}" for k, v in top_r) + RESET)
    if not rows:
        print(DIM + "无命中。可放宽参数（--box-atr/--glue-pct/--atr-min/--std-kline-atr）"
                    "或用 --mode box 查看观察池。" + RESET)
    else:
        print()
        print_rows(rows, p)

    if p.csv:
        save_csv(p.csv, all_rows, p)
        print(f"\n已导出 {len(all_rows)} 行 → {p.csv}")
    print(f"\n用时 {time.time() - t0:.1f}s · 盘中运行时最后一根K线为实时快照，收盘前信号可能变化")
    print(DIM + f"提醒: 单只≤{p.max_pos_pct:g}%总资金 · 最多同时持仓 {p.max_pos} 只 · "
          f"总仓位≤{p.max_total_pct:g}% · 同批持仓选不同板块（见行业列）· "
          f"不参与第一根方向确立K线 · 到价止损不犹豫" + RESET)
    print(DIM + "提示: 规则为会议纪要的程序化近似；结果不代表未来收益，仅供学习研究，不构成投资建议。"
          + RESET)
    return 0


def main():
    enable_ansi()
    p = build_parser().parse_args()
    p.lookback = max(1, p.lookback)
    t0 = time.time()

    if p.add_holding:
        add_holding(p.add_holding)
        return 0
    if p.del_holding:
        del_holding(p.del_holding)
        return 0
    if p.holdings:
        return print_holdings_report(p, use_cache=not p.no_cache)

    # 默认命令: 无标的且未加 --watchlist 时扫描全市场；选股默认导出 CSV
    if p.portfolio:
        p.backtest = True
    if not p.targets and not p.watchlist and not p.backtest and not p.m5:
        p.csv = p.csv or str(DEFAULT_CSV)

    items, scope = _resolve_items(p)
    if items is None:
        return 1
    if not items:
        print("没有符合条件的标的（可放宽 --min-amount / --min-cap / --max-pe 等预筛条件）")
        return 1

    # 基本面过滤（纪要：中等规模、业绩稳定；业绩报表缺失字段自动放行）
    items, scope = _apply_fin_filter(items, p, scope)
    if not items:
        print("基本面过滤后无标的（可放宽 --min-roe / --min-profit-yoy / --min-rev-yoy）")
        return 1

    # 5分钟补充扫描（纪要：日线不达标时的破位补充，非核心模式）
    if p.m5:
        return run_m5_scan(items, p)
    # 回测模式：用历史日K逐笔验证本规则（胜率/平均R/盈亏比）
    if p.backtest:
        return _run_backtest(items, p, scope)
    return _run_scan(items, p, scope, t0)


if __name__ == "__main__":
    sys.exit(main())
