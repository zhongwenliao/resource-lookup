#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钻潜交易体系·全市场选股工具（东财股票列表 + 腾讯日K，仅标准库，零第三方依赖）

流程:
  1. 拉取全市场 A 股列表（东财 clist 多主机，失败自动切换腾讯备用列表）
  2. 预筛: 剔除 ST/退市/上市初期/停牌/低价，可按成交额、流通市值、当日涨幅提速
  3. 基本面过滤: 业绩不出现大幅下滑（净利/营收同比下限）+ 历史财报无造假
     （东财 F10 违规处理记录，剔除公司主体虚增/虚构/虚假记载等；缺失数据自动放行）
  4. 多线程逐只拉取日K，复用 zuanqian.py 的信号规则:
     日线EMA趋势 + 周线共振 + 横盘箱体 + 动能突破 + 量价配合 + ATR波动上限
  5. 输出信号表（箱体/止损/止盈/建议股数与仓位），可导出 CSV

两种模式:
  预备箱体（默认）  趋势与箱体已就绪、尚未突破的候选（触发价 = 箱体上沿）
  突破信号 --signal 最近 lookback 根K线内触发「钻潜突破」的股票

用法（默认命令: 全市场预备箱体 + 业绩/造假过滤 + 自动导出 screener_候选.csv）:
  python screener.py                            默认: 全市场预备箱体（最新一根）+ 自动导出 screener_候选.csv（前 --top 行）
  python screener.py --signal                   改为突破信号模式
  python screener.py 600030 万华化学            只检查指定标的（不自动导出，需加 --csv）
  python screener.py --lookback 3 --top 60      回看3天、显示前60名
  python screener.py --csv-all --csv 全部.csv   导出全部命中（不受 --top 截断）
  python screener.py --allow-fraud              关闭历史财报造假检查（默认开启）
  python screener.py --min-profit-yoy -30       放宽/收紧净利同比下限（默认 -50）

说明:
  - 盘中运行时最后一根K线为实时快照，收盘前信号可能变化，建议收盘后运行;
  - 建议股数以「信号日收盘 ≈ 次日开盘」估算，实际按次日开盘价计算;
  - 规则为公开「钻潜」思想的程序化近似，仅供学习研究，不构成投资建议。
"""
import argparse
import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from zuanqian import (BOLD, DIM, RESET, check_signal, compute_indicators,
                      enable_ansi, fetch_kline, find_box, load_config, open_url,
                      pad, paint, resolve_targets)

CLIST_PATH = ("{host}/api/qt/clist/get"
              "?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f6&fs={fs}"
              "&fields=f2,f3,f6,f9,f12,f13,f14,f21,f100"
              "&ut=bd1d9ddb04089700cf9c27f6f7426281")
CLIST_HOSTS = ("https://push2.eastmoney.com",       # 主源
               "https://push2delay.eastmoney.com",  # 延时行情镜像
               "http://push2.eastmoney.com",
               "http://push2delay.eastmoney.com")
TENCENT_RANK_API = ("https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"
                    "?board_code=aStock&sort_type=price&direct=down&offset={off}&count=100")
FS_A = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"   # 深主板/创业板/沪主板/科创板
FS_BJ = "m:0+t:81+s:2048"                    # 北交所
MIN_BARS = 120                               # 上市不足约半年的不参与
KLINE_CACHE = Path(__file__).resolve().parent / ".kline_cache"   # 本地K线缓存（已 gitignore）
KLINE_CACHE_TTL = 3600                                           # 缓存有效期（秒）
DEFAULT_CSV = Path(__file__).resolve().parent / "screener_候选.csv"   # 默认命令导出结果
# 东财数据中心·业绩报表（ROE/营收与净利同比）与公司全称（用于匹配违规处罚主体）
FUND_HOSTS = ("https://datacenter.eastmoney.com",
              "https://datacenter-web.eastmoney.com")
FUND_PATH = ("{host}/api/data/v1/get?reportName=RPT_LICO_FN_CPD&columns="
             "SECURITY_CODE,REPORTDATE,PARENT_NETPROFIT,WEIGHTAVG_ROE,SJLTZ,YSTZ,"
             "XSMLL,BOARD_NAME&pageNumber={pn}&pageSize=500"
             "&sortColumns=SECURITY_CODE&sortTypes=1&filter={flt}")
ORG_PATH = ("{host}/api/data/v1/get?reportName=RPT_F10_BASIC_ORGINFO&columns="
            "SECURITY_CODE,ORG_NAME&pageNumber={pn}&pageSize=500"
            "&sortColumns=SECURITY_CODE&sortTypes=1&filter={flt}")
F10_VIOLATION_API = ("https://emweb.securities.eastmoney.com/PC_HSF10/"
                     "CompanyBigNews/PageAjax?code={code}")
FRAUD_KEYWORDS = ("虚增", "虚构", "虚假记载", "财务造假", "欺诈发行", "虚列",
                  "编制虚假报表", "编制虚假财务")
NEG_FRAUD_RE = re.compile(r"(不存在|没有|无|不包含|不含|并未|不涉及|严禁|不得|禁止)"
                          r"[^。；;，,]{0,12}虚假记载")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


# ---------------------------------------------------------------- 全市场列表

def http_json(url, timeout=15, retries=2):
    last: BaseException = OSError(f"请求失败: {url}")
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with open_url(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (OSError, ValueError) as e:
            last = e
            time.sleep(0.4 * (attempt + 1))
    raise last


def num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def to_symbol(code, market):
    """东财代码 -> 腾讯带前缀代码。北交所: 4/8/92 开头。"""
    if code[:2] == "92" or code[:1] in ("4", "8"):
        return "bj" + code
    return ("sh" if market == 1 else "sz") + code


def fetch_universe(include_bj):
    """全市场快照列表（东财 clist，逐页多主机自动切换）。"""
    fs = FS_A + ("," + FS_BJ if include_bj else "")
    quoted = urllib.parse.quote(fs, safe=",")

    def page(pn):
        errs = []
        for host in CLIST_HOSTS:
            try:
                # 列表接口失败时快速切下一个主机（不再对每个主机做多次重试）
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
            "pe": num(r.get("f9")),
        })
    return out


def fetch_universe_tencent():
    """备用列表: 腾讯沪深A股排行接口（含价格/涨跌幅/成交额/流通市值，无行业）。"""
    out, seen, offset = [], set(), 0
    while True:
        data = http_json(TENCENT_RANK_API.format(off=offset), timeout=10).get("data") or {}
        lst = data.get("rank_list") or []
        if not lst:
            break
        for it in lst:
            full = str(it.get("code") or "")
            if len(full) <= 2:
                continue
            code = full[2:]
            if code in seen:
                continue
            seen.add(code)
            amount = num(it.get("turnover"))        # 万元
            ltsz = num(it.get("ltsz"))              # 亿元
            out.append({
                "code": code, "name": str(it.get("name") or "").strip(),
                "symbol": full, "industry": "-",
                "price": num(it.get("zxj")),
                "chg": num(it.get("zdf")),
                "amount": amount * 1e4 if amount is not None else None,
                "float_mv": ltsz * 1e8 if ltsz is not None else None,
                "pe": None,
            })
        offset += len(lst)
        if len(lst) < 100 or offset > 9000:
            break
    return out


def base_filter(u, p):
    """快照预筛: 剔除 ST/退市/上市初期/低价/低流动性（字段缺失时放行，交给K线阶段）。"""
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
        if getattr(p, "max_cap", 0) and u["float_mv"] > p.max_cap * 1e8:
            return False
    max_pe = getattr(p, "max_pe", 0)
    if max_pe and u.get("pe") is not None:
        pe = u["pe"]
        if pe <= 0 or pe > max_pe:                  # 亏损或高估剔除（无PE数据时跳过）
            return False
    if p.min_chg and u["chg"] is not None and u["chg"] < p.min_chg:
        return False
    return True


# ---------------------------------------------------------------- 基本面（业绩 + 历史违规）

def latest_perf_period():
    """最新已披露业绩报告期（东财 RPT_LICO_FN_CPD 最大 REPORTDATE）。"""
    for host in FUND_HOSTS:
        try:
            url = (FUND_PATH.format(host=host, pn=1, flt=urllib.parse.quote("(REPORTDATE>='2000-01-01')"))
                   .replace("sortColumns=SECURITY_CODE&sortTypes=1",
                            "sortColumns=REPORTDATE&sortTypes=-1"))
            d = http_json(url, timeout=10, retries=0)
            rows = (d.get("result") or {}).get("data") or []
            if rows:
                return str(rows[0].get("REPORTDATE") or "")[:10]
        except (OSError, ValueError):
            continue
    return ""


def _perf_row(r):
    return {
        "period": str(r.get("REPORTDATE") or "")[:10],
        "profit": num(r.get("PARENT_NETPROFIT")),
        "profit_yoy": num(r.get("SJLTZ")),
        "rev_yoy": num(r.get("YSTZ")),
        "roe": num(r.get("WEIGHTAVG_ROE")),
    }


def fetch_perf_batch(codes, period=None):
    """批量查业绩报表（最新报告期）：code -> {period, profit, profit_yoy, rev_yoy, roe}。
    代码少时按代码集合查；代码多时按报告期整表拉取（多页并发）。失败抛 OSError。"""
    codes = [c for c in dict.fromkeys(codes) if c]
    if not codes:
        return {}
    if not period:
        period = latest_perf_period()
    if not period:
        raise OSError("无法获取最新业绩报告期")
    out = {}
    if len(codes) <= 300:                       # 小集合: 报告期 + 代码集合一次查完
        flt = urllib.parse.quote(f"(REPORTDATE='{period}')(SECURITY_CODE in ("
                                 + ",".join(f'"{c}"' for c in codes) + "))")
        last: BaseException = OSError("业绩报表请求失败")
        for host in FUND_HOSTS:
            try:
                d = http_json(FUND_PATH.format(host=host, pn=1, flt=flt), timeout=12, retries=0)
                if not (d.get("success") or d.get("result")):
                    continue
                for r in (d.get("result") or {}).get("data") or []:
                    code = str(r.get("SECURITY_CODE") or "")
                    if code in codes:
                        out[code] = _perf_row(r)
                return out
            except (OSError, ValueError) as e:
                last = e
        raise last
    # 大集合: 按报告期整表拉取（每页 500 条，多页并发），只保留需要的代码
    flt = urllib.parse.quote(f"(REPORTDATE='{period}')")
    want = set(codes)
    first = None
    for host in FUND_HOSTS:
        try:
            d = http_json(FUND_PATH.format(host=host, pn=1, flt=flt), timeout=12, retries=0)
            if d.get("success") or d.get("result"):
                first = (host, d)
                break
        except (OSError, ValueError):
            continue
    if not first:
        raise OSError("业绩报表请求失败")
    host, d = first
    res = d.get("result") or {}
    total = int(res.get("count") or 0)
    rows = list(res.get("data") or [])

    def page(pn):
        for h in (host,) + tuple(x for x in FUND_HOSTS if x != host):
            try:
                dd = http_json(FUND_PATH.format(host=h, pn=pn, flt=flt), timeout=12, retries=0)
                return (dd.get("result") or {}).get("data") or []
            except (OSError, ValueError):
                continue
        return []

    pages = (total + 499) // 500
    if pages > 1:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for fut in as_completed([ex.submit(page, pn) for pn in range(2, pages + 1)]):
                try:
                    rows.extend(fut.result())
                except (OSError, ValueError):
                    continue
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")
        if code in want:
            out[code] = _perf_row(r)
    return out


def fetch_org_names(codes):
    """批量查公司全称：code -> ORG_NAME（用于匹配违规处罚的主体是否为公司本身）。"""
    codes = [c for c in dict.fromkeys(codes) if c]
    if not codes:
        return {}
    flt = urllib.parse.quote("(SECURITY_CODE in (" + ",".join(f'"{c}"' for c in codes) + "))")
    for host in FUND_HOSTS:
        try:
            d = http_json(ORG_PATH.format(host=host, pn=1, flt=flt), timeout=12, retries=0)
            rows = (d.get("result") or {}).get("data") or []
            return {str(r.get("SECURITY_CODE")): str(r.get("ORG_NAME") or "").strip()
                    for r in rows if r.get("SECURITY_CODE")}
        except (OSError, ValueError):
            continue
    return {}


def perf_filter(perf, p):
    """业绩硬过滤: 亏损、净利/营收大幅下滑、ROE 过低剔除。
    返回 (通过?, 原因)。缺失字段放行（数据不可用时不做误杀）。"""
    if not perf:
        return True, ""
    profit = perf.get("profit")
    if p.require_profit and profit is not None and profit <= 0:
        return False, "亏损"
    min_yoy = getattr(p, "min_profit_yoy", 0.0)
    if min_yoy and perf.get("profit_yoy") is not None and perf["profit_yoy"] < min_yoy:
        return False, f"净利同比下滑（{perf['profit_yoy']:.1f}%）"
    min_rev = getattr(p, "min_rev_yoy", 0.0)
    if min_rev and perf.get("rev_yoy") is not None and perf["rev_yoy"] < min_rev:
        return False, f"营收同比下滑（{perf['rev_yoy']:.1f}%）"
    min_roe = getattr(p, "min_roe", 0.0)
    if min_roe and perf.get("roe") is not None and perf["roe"] < min_roe:
        return False, f"ROE过低（{perf['roe']:.1f}%）"
    return True, ""


def fetch_violations(symbol):
    """东财 F10 公司大事·违规处理记录（列表，按日期倒序；接口失败抛 OSError）。"""
    return http_json(F10_VIOLATION_API.format(code=symbol), timeout=12, retries=0).get("wgcl") or []


def _norm_org(s):
    """公司名归一化: 去掉“股份有限公司/有限责任公司/集团”等后缀，便于主体比对。"""
    s = str(s or "").strip()
    for suf in ("股份有限公司", "有限责任公司", "有限公司", "(集团)", "集团"):
        s = s.replace(suf, "")
    return s


def fraud_hits(records, org_name, short_name=""):
    """从违规记录中筛出「公司本身」涉及财务造假的条目（历史财报造假线索）。
    处罚对象须与公司主体一致（全称归一化后相等/互相包含），子公司或高管个人不算；
    剔除“没有虚假记载”等否定语境。返回 [(公告日期, 关键词, 处罚类型, 违规类型)]，按日期倒序。"""
    target = _norm_org(org_name) or str(short_name or "").strip()
    if len(target) < 4:
        return []
    hits = []
    for r in records or []:
        obj = _norm_org(r.get("PUNISH_OBJECT"))
        if not (obj and (obj == target or (len(obj) >= 4 and (obj in target or target in obj)))):
            continue                            # 处罚对象是个人或子公司，不算公司主体造假
        text = (str(r.get("VIOLATE_TYPE") or "") + "|" + str(r.get("VIOLATE_BEHAVIOUR") or ""))
        text = NEG_FRAUD_RE.sub("", text)
        kws = [k for k in FRAUD_KEYWORDS if k in text]
        if kws:
            hits.append((str(r.get("NOTICE_DATE") or "")[:10], kws,
                         str(r.get("PUNISH_TYPE") or ""), str(r.get("VIOLATE_TYPE") or "")))
    hits.sort(key=lambda x: x[0], reverse=True)
    return hits


def _apply_fundamental_filter(items, p, scope):
    """业绩与历史违规过滤：业绩（亏损/大幅下滑/ROE）+ 历史财报造假（F10 违规处理）。
    接口不可用时跳过对应过滤并提示，不误杀。返回 (items, scope)。"""
    need_perf = (p.require_profit or getattr(p, "min_profit_yoy", 0.0)
                 or getattr(p, "min_rev_yoy", 0.0) or getattr(p, "min_roe", 0.0))
    need_fraud = getattr(p, "no_fraud", False)
    if not (need_perf or need_fraud):
        return items, scope
    out = list(items)
    if need_perf:
        try:
            perf = fetch_perf_batch([it["code"] for it in out])
        except (OSError, ValueError):
            perf = None
        if not perf:
            print(DIM + "业绩数据不可用（东财数据中心无响应），已跳过业绩过滤" + RESET)
        else:
            reasons, kept = {}, []
            for it in out:
                ok, why = perf_filter(perf.get(it["code"]), p)
                if ok:
                    it["perf"] = perf.get(it["code"])
                    kept.append(it)
                else:
                    reasons[why] = reasons.get(why, 0) + 1
            period = next(iter(perf.values()), {}).get("period", "-")
            top = "、".join(f"{k} {v}" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])[:4])
            print(DIM + f"业绩过滤 {len(out)} → {len(kept)} 只（报告期 {period}"
                        + (f"；剔除: {top}" if top else "") + "）" + RESET)
            out = kept
    if need_fraud and out:
        try:
            orgs = fetch_org_names([it["code"] for it in out])
        except (OSError, ValueError):
            orgs = {}
        workers = max(1, min(getattr(p, "workers", 12), 16))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(fetch_violations, it["symbol"]): it for it in out}
            for fut in as_completed(futs):
                it = futs[fut]
                try:
                    recs = fut.result()
                except (OSError, ValueError):
                    it["fraud_fail"] = True
                    continue
                hits = fraud_hits(recs, orgs.get(it["code"], ""), it["name"])
                if hits:
                    it["fraud"] = hits
        hit_items = [it for it in out if it.get("fraud")]
        fail = sum(1 for it in out if it.get("fraud_fail"))
        if fail:
            print(DIM + f"违规记录拉取失败 {fail} 只，已放行（可稍后重试）" + RESET)
        if hit_items:
            names = "、".join(f"{it['name']}（{it['fraud'][0][0]}）" for it in hit_items[:6])
            print(DIM + f"历史财报造假剔除 {len(hit_items)} 只: {names}"
                        + (" 等" if len(hit_items) > 6 else "") + RESET)
        kept = [it for it in out if not it.get("fraud")]
        print(DIM + f"违规过滤 {len(out)} → {len(kept)} 只（F10 违规处理）" + RESET)
        out = kept
    return out, f"{scope} → 基本面过滤后 {len(out)} 只"


# ---------------------------------------------------------------- 逐只检查

def fetch_kline_cached(symbol, count, use_cache=True):
    """带本地缓存的日K（前复权）：缓存未过期直接读盘，避免全市场扫描反复拉接口。
    仅缓存成功结果；损坏/过期缓存自动回源刷新。"""
    path = KLINE_CACHE / f"screen_{symbol}_{count}.json"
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
            return fetch_kline_cached(symbol, count, use_cache)
        except (OSError, ValueError) as e:
            last = e
            time.sleep(0.6 * (attempt + 1))
    raise last


def signal_payload(bars, ind, hit, p):
    """信号明细; 止损过宽（体系放弃）返回 None。"""
    j, sig = hit
    atr = ind["atr"][j] or 0.0
    close = bars[j]["close"]
    if close <= 0:
        return None
    stop = sig["box_low"] - p.stop_buffer * atr
    dist = close - stop
    if dist < p.min_stop_atr * atr:
        dist = p.min_stop_atr * atr
        stop = close - dist
    if dist / close > p.max_stop_pct / 100:
        return None
    vma = ind["vol_ma"][j] or 0.0
    prev = bars[j - 1]["close"] if j else close
    return {
        "date": bars[j]["date"], "close": close,
        "chg": (close / prev - 1) * 100 if prev else 0.0,
        "atr_pct": atr / close * 100,
        "vol_ratio": bars[j]["vol"] / vma if vma else 0.0,
        "box_low": sig["box_low"], "box_high": sig["box_high"], "L": sig["L"],
        "stop": stop, "dist": dist,
        "tp1": close + p.tp1 * dist, "tp2": close + p.tp2 * dist,
    }


def watch_payload(bars, ind, j, p):
    """预备箱体明细; 距触发价过远返回 None。"""
    atr = ind["atr"][j] or 0.0
    box = find_box(bars, atr, j, p)
    if not box:
        return None
    bh, bl, L = box
    close = bars[j]["close"]
    if close <= 0:
        return None
    dist_pct = (bh - close) / close * 100
    if dist_pct > p.watch_dist:
        return None
    prev = bars[j - 1]["close"] if j else close
    return {
        "date": bars[j]["date"], "close": close,
        "chg": (close / prev - 1) * 100 if prev else 0.0,
        "atr_pct": atr / close * 100,
        "box_low": bl, "box_high": bh, "L": L,
        "trigger": bh, "dist_pct": dist_pct,
    }


def eval_one(item, p, klines):
    """工作线程: 拉K线并按模式判定。返回 (kind, item, payload)。
    kind: signal/watch/wide/short/fail/miss；miss 时 payload 为未命中主因。"""
    use_cache = not getattr(p, "no_cache", False)
    try:
        bars = fetch_kline_retry(item["symbol"], klines, use_cache=use_cache)
    except (OSError, ValueError) as e:
        return ("fail", item, str(e))
    if len(bars) < MIN_BARS:
        return ("short", item, None)
    ind = compute_indicators(bars, p)
    n = len(bars)

    if p.watch:  # 预备箱体：只看最新一根K线（回看会拿到已过时的箱体状态）
        j = n - 1
        sig, reason = check_signal(bars, ind, j, p)
        if sig:
            return ("miss", item, "已突破箱体上沿（用 --signal 模式）")
        if reason == "未突破箱体上沿":
            w = watch_payload(bars, ind, j, p)
            if w:
                return ("watch", item, w)
            return ("miss", item, f"距箱体上沿超过{p.watch_dist:g}%")
        return ("miss", item, reason or "未突破箱体上沿")

    hit, reason = None, ""
    for j in range(max(70, n - p.lookback), n):
        sig, r = check_signal(bars, ind, j, p)
        if sig:
            hit = (j, sig)
        else:
            reason = r
    if hit:
        d = signal_payload(bars, ind, hit, p)
        return ("signal" if d else "wide", item, d)
    return ("miss", item, reason)


def sizing(close, dist, p):
    """按单笔风险反推建议股数（100股整手），并按单只最大开仓比例截断。"""
    if dist <= 0 or close <= 0:
        return 0, 0.0
    shares = int(p.capital * p.risk / 100 / dist / 100) * 100
    if shares * close > p.capital:
        shares = int(p.capital / close / 100) * 100
    cap_pct = getattr(p, "max_pos_pct", 0.0)
    if cap_pct > 0:
        shares = min(shares, int(p.capital * cap_pct / 100 / close / 100) * 100)
    return shares, (shares * close / p.capital * 100 if shares else 0.0)


# ---------------------------------------------------------------- 输出

def trunc(s, width):
    out, w = "", 0
    for ch in s:
        cw = 2 if ord(ch) > 127 else 1
        if w + cw > width:
            break
        out += ch
        w += cw
    return out


def print_signals(rows, p):
    show_date = p.lookback > 1
    header = ["#", "名称", "代码", "行业"] + (["信号日"] if show_date else []) + [
        "收盘", "涨幅%", "ATR%", "量比", "箱体", "止损", "止盈1", "止盈2", "股数", "仓位%"]
    widths = [4, 10, 8, 9] + ([11] if show_date else []) + [
        8, 7, 6, 6, 17, 8, 8, 8, 9, 7]
    aligns = ["left"] * (4 + (1 if show_date else 0)) + [
        "right", "right", "right", "right", "left",
        "right", "right", "right", "right", "right"]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    tp2_on = p.tp2 < 999
    for k, (item, d) in enumerate(rows, 1):
        shares, pct = sizing(d["close"], d["dist"], p)
        cells = [str(k), trunc(item["name"], 10), item["code"], trunc(item["industry"], 9)]
        if show_date:
            cells.append(d["date"])
        cells += [
            f"{d['close']:.2f}",
            paint(d["chg"], f"{d['chg']:+.1f}"),
            f"{d['atr_pct']:.1f}",
            f"{d['vol_ratio']:.1f}",
            f"{d['box_low']:.2f}~{d['box_high']:.2f}",
            f"{d['stop']:.2f}",
            f"{d['tp1']:.2f}",
            f"{d['tp2']:.2f}" if tp2_on else "—",
            f"{shares:,}" if shares >= 100 else "—",
            f"{pct:.1f}" if shares >= 100 else "—",
        ]
        print(" ".join(pad(c, w, a) for c, w, a in zip(cells, widths, aligns)))


def print_watch(rows):
    header = ("#", "名称", "代码", "行业", "日期", "触发价", "距触发%", "收盘", "涨幅%", "ATR%", "箱体", "L")
    widths = [4, 10, 8, 9, 11, 8, 8, 8, 7, 6, 17, 4]
    aligns = ["left"] * 4 + ["left"] + ["right", "right", "right", "right", "right", "left", "right"]
    print(DIM + " ".join(pad(h, w) for h, w in zip(header, widths)) + RESET)
    for k, (item, d) in enumerate(rows, 1):
        cells = [
            str(k), trunc(item["name"], 10), item["code"], trunc(item["industry"], 9), d["date"],
            f"{d['trigger']:.2f}", f"{d['dist_pct']:.1f}", f"{d['close']:.2f}",
            paint(d["chg"], f"{d['chg']:+.1f}"), f"{d['atr_pct']:.1f}",
            f"{d['box_low']:.2f}~{d['box_high']:.2f}", str(d["L"]),
        ]
        print(" ".join(pad(c, w, a) for c, w, a in zip(cells, widths, aligns)))


def save_csv(path, kind, rows, p):
    """导出 CSV（utf-8-sig）；无命中时也写出表头，便于确认已执行。"""
    tp2_on = p.tp2 < 999
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if kind == "signal":
            w.writerow(["代码", "名称", "行业", "信号日", "收盘", "涨幅%", "ATR%", "量比",
                        "箱体低", "箱体高", "箱体K线数", "止损", "止盈1", "止盈2",
                        "建议股数", "仓位%"])
            for item, d in rows:
                shares, pct = sizing(d["close"], d["dist"], p)
                w.writerow([item["code"], item["name"], item["industry"], d["date"],
                            f"{d['close']:.2f}", f"{d['chg']:+.2f}", f"{d['atr_pct']:.2f}",
                            f"{d['vol_ratio']:.2f}", f"{d['box_low']:.2f}", f"{d['box_high']:.2f}",
                            d["L"], f"{d['stop']:.2f}", f"{d['tp1']:.2f}",
                            f"{d['tp2']:.2f}" if tp2_on else "",
                            shares if shares >= 100 else "",
                            f"{pct:.1f}" if shares >= 100 else ""])
        else:
            w.writerow(["代码", "名称", "行业", "日期", "收盘", "触发价", "距触发%",
                        "ATR%", "箱体低", "箱体高", "箱体K线数"])
            for item, d in rows:
                w.writerow([item["code"], item["name"], item["industry"], d["date"],
                            f"{d['close']:.2f}", f"{d['trigger']:.2f}", f"{d['dist_pct']:.1f}",
                            f"{d['atr_pct']:.2f}", f"{d['box_low']:.2f}", f"{d['box_high']:.2f}",
                            d["L"]])


# ---------------------------------------------------------------- 入口

def build_parser():
    ap = argparse.ArgumentParser(
        description="钻潜交易体系·全市场选股工具（东财列表 + 腾讯日K）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("targets", nargs="*", help="只检查指定代码/名称（留空=全市场扫描）")
    ap.add_argument("--watch", action="store_true",
                    help="预备箱体模式: 只列未突破候选（默认行为，保留兼容）")
    ap.add_argument("--signal", action="store_true",
                    help="改为突破信号模式（已突破箱体上沿的股票）")
    g = ap.add_argument_group("扫描范围")
    g.add_argument("--lookback", type=int, default=25,
                   help="突破信号回看最近几根K线（--watch 只看最新一根）")
    g.add_argument("--watch-dist", type=float, default=3.0,
                   help="--watch 模式: 收盘距箱体上沿上限%%")
    g.add_argument("--top", type=int, default=40, help="最多显示多少行")
    g.add_argument("--workers", type=int, default=12, help="并发线程数")
    g.add_argument("--klines", type=int, default=180, help="每只股票取多少根日K")
    g.add_argument("--include-bj", action="store_true", help="包含北交所")
    g.add_argument("--no-cache", action="store_true",
                   help="不使用本地K线缓存（默认缓存1小时，全市场扫描加速）")
    g.add_argument("--csv", metavar="FILE",
                   help="结果导出 CSV（utf-8-sig；默认命令自动导出 screener_候选.csv）")
    g.add_argument("--csv-all", action="store_true",
                   help="CSV 导出全部命中（默认只导出 --top 显示的前 N 行）")
    g2 = ap.add_argument_group("预筛（全市场模式，缺失字段自动放行）")
    g2.add_argument("--min-amount", type=float, default=2000, help="当日成交额下限（万元）")
    g2.add_argument("--min-cap", type=float, default=0, help="流通市值下限（亿元，0=不限）")
    g2.add_argument("--max-cap", type=float, default=0, help="流通市值上限（亿元，0=不限）")
    g2.add_argument("--min-price", type=float, default=2.0, help="股价下限（元）")
    g2.add_argument("--max-price", type=float, default=0, help="股价上限（元，0=不限）")
    g2.add_argument("--max-pe", type=float, default=0,
                    help="市盈率(动)上限（0=不限；剔除亏损与高估，仅东财列表可用时生效）")
    g2.add_argument("--min-chg", type=float, default=0,
                    help="当日涨幅下限%%（0=不限，设置后可大幅提速）")
    g2b = ap.add_argument_group("基本面过滤（东财业绩报表 + F10 违规处理，缺失字段自动放行）")
    g2b.add_argument("--require-profit", action="store_true",
                     help="要求最近报告期净利润为正（排除亏损）")
    g2b.add_argument("--min-profit-yoy", type=float, default=-50.0,
                     help="净利润同比增速下限%%（默认 -50，即净利同比下滑超 50%% 剔除；0=不限）")
    g2b.add_argument("--min-rev-yoy", type=float, default=-30.0,
                     help="营收同比增速下限%%（默认 -30，即营收同比下滑超 30%% 剔除；0=不限）")
    g2b.add_argument("--min-roe", type=float, default=0.0,
                     help="加权ROE下限%%（0=不限；排除负ROE）")
    g2b.add_argument("--allow-fraud", dest="no_fraud", action="store_false", default=True,
                     help="关闭历史财报造假检查（默认开启: 剔除 F10 违规处理中公司主体虚增/虚构/虚假记载等；默认值即开启）")
    g3 = ap.add_argument_group("资金")
    g3.add_argument("--capital", type=float, default=1_000_000, help="资金规模（元），用于建议股数")
    g3.add_argument("--risk", type=float, default=1.0, help="单笔风险占资金%%")
    g3.add_argument("--max-pos-pct", type=float, default=10.0,
                    help="单只最大开仓比例%%总资金（0=不限）")
    g4 = ap.add_argument_group("策略参数（与 zuanqian.py 一致）")
    g4.add_argument("--ema-trend", type=int, default=40, help="日线趋势EMA周期")
    g4.add_argument("--weekly-ema", type=int, default=8, help="周线趋势EMA周期")
    g4.add_argument("--box-min", type=int, default=5, help="横盘箱体最短K线数")
    g4.add_argument("--box-max", type=int, default=35, help="横盘箱体最长K线数")
    g4.add_argument("--box-atr", type=float, default=3.0, help="箱体宽度上限 = 倍数*ATR")
    g4.add_argument("--body-atr", type=float, default=0.7, help="突破阳线实体下限 = 倍数*ATR")
    g4.add_argument("--vol-mult", type=float, default=1.2, help="突破量能下限 = 倍数*20日均量")
    g4.add_argument("--atr-max", type=float, default=6.0, help="ATR占比上限%%，超过不做")
    g4.add_argument("--atr-min", type=float, default=0.0, help="ATR占比下限%%（0=不限，波动过小不做）")
    g4.add_argument("--chase-atr", type=float, default=1.5, help="收盘超出箱体上沿多少倍ATR放弃")
    g4.add_argument("--tp1", type=float, default=2.5, help="第一止盈R倍数（减半仓）")
    g4.add_argument("--tp2", type=float, default=999.0, help="第二止盈R倍数，设大即近似纯EMA20跟踪（默认999=不设）")
    g4.add_argument("--stop-buffer", type=float, default=0.0, help="止损低于箱体下沿的ATR缓冲")
    g4.add_argument("--min-stop-atr", type=float, default=1.0, help="最小止损距离 = 倍数*ATR")
    g4.add_argument("--max-stop-pct", type=float, default=15.0, help="止损距离占现价上限%%，超过剔除")
    g4.add_argument("--strict", action="store_true",
                    help="MA20=月线级别平均成本线: 要求收盘站上 MA20（与 zuanqian --strict 一致）")
    g4.add_argument("--ma-long", type=int, default=0,
                    help="长均线周期（>0 时要求长均线走平或上行，默认0=不启用）")
    g4.add_argument("--glue-pct", type=float, default=0.0,
                    help="均线粘合: (MA20 与长均线 max-min)/min ≤ N%%（需同时设 --ma-long）")
    g4.add_argument("--std-kline-atr", type=float, default=0.0,
                    help="标准K线: 整根幅度下限 = 倍数*ATR（0=不启用）")
    return ap


def main():
    enable_ansi()
    p = build_parser().parse_args()
    p.lookback = max(1, p.lookback)
    p.watch = not p.signal          # 默认预备箱体模式，--signal 切突破信号
    t0 = time.time()
    # 默认命令（全市场扫描）自动导出 CSV；指定标的需显式 --csv
    if not p.targets and not p.csv:
        p.csv = str(DEFAULT_CSV)

    # 标的集合
    if p.targets:
        config = load_config()
        items = []
        for name, sym in resolve_targets(p.targets, config):
            if not sym:
                print(f"未找到: {name}（可在 stocks.json 中补充代码映射）")
                continue
            items.append({"code": sym[2:], "name": name, "symbol": sym, "industry": "-",
                          "price": None, "chg": None, "amount": None, "float_mv": None,
                          "pe": None})
        scope = f"指定标的 {len(items)} 只"
    else:
        print("拉取全市场列表（东财）...")
        universe = None
        try:
            universe = fetch_universe(p.include_bj)
            if not universe:
                raise OSError("东财返回空列表")
        except (OSError, ValueError) as e:
            print(DIM + f"东财列表不可用（{e}），切换腾讯备用列表 ..." + RESET)
            universe = None
        if universe is None:
            try:
                universe = fetch_universe_tencent()
            except (OSError, ValueError) as e:
                print(f"列表获取失败: {e}")
                print(DIM + "请检查网络/代理后重试；或先用指定标的模式: python screener.py 600030" + RESET)
                return 1
            if not universe:
                print("备用列表为空，请稍后重试")
                return 1
            print(DIM + "备用列表无行业字段（行业列显示 -），其余功能一致" + RESET)
        items = [u for u in universe if base_filter(u, p)]
        scope = f"全市场 {len(universe)} 只 → 预筛 {len(items)} 只"
    if not items:
        print("没有符合条件的标的（可放宽 --min-amount / --min-chg 等预筛条件）")
        return 1

    # 基本面过滤（业绩不出现大幅下滑 + 历史财报无造假；缺失数据自动放行）
    items, scope = _apply_fundamental_filter(items, p, scope)
    if not items:
        print("基本面过滤后无标的（可放宽 --min-profit-yoy / --min-rev-yoy / --min-roe，"
              "或加 --allow-fraud 关闭造假检查）")
        return 1

    # 多线程逐只检查
    counters = {"fail": 0, "short": 0, "wide": 0}
    reasons = {}
    first_err = ""
    signals, watches = [], []
    klines = max(MIN_BARS + 60, min(p.klines, 800))
    done = 0
    workers = max(1, min(p.workers, 64))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(eval_one, it, p, klines) for it in items]
        for fut in as_completed(futs):
            kind, item, payload = fut.result()
            if kind == "signal":
                signals.append((item, payload))
            elif kind == "watch":
                watches.append((item, payload))
            elif kind == "miss":
                reasons[payload] = reasons.get(payload, 0) + 1
            elif kind in counters:
                counters[kind] += 1
                if kind == "fail" and not first_err:
                    first_err = str(payload or "")[:100]
            done += 1
            if done % 25 == 0 or done == len(items):
                print(f"\r  检查进度 {done}/{len(items)}", end="", flush=True)
    print("\r" + " " * 44 + "\r", end="")

    # 排序与截取
    mode = "预备箱体" if p.watch else "突破信号"
    if p.watch:
        watches.sort(key=lambda x: x[1]["dist_pct"])
        hits, rows = watches, watches[: max(0, p.top)]
    else:
        signals.sort(key=lambda x: (-x[1]["vol_ratio"], -x[1]["chg"]))
        hits, rows = signals, signals[: max(0, p.top)]

    extra = ""
    if counters["short"] or counters["fail"] or counters["wide"]:
        extra = (f"（数据不足 {counters['short']} · 失败 {counters['fail']}"
                 + (f" · 止损过宽剔除 {counters['wide']}" if counters["wide"] else "") + "）")
        if first_err:
            extra += DIM + f" 首个错误: {first_err}" + RESET
        if counters["fail"] > len(items) * 0.2:
            extra += DIM + " 失败过多: 可能被数据源临时限流，建议降低 --workers 或稍后重试" + RESET
    lb_text = "最新一根" if p.watch else f"回看 {p.lookback} 根"
    print(BOLD + f"钻潜选股 · {mode}（箱体 {p.box_min}~{p.box_max} 根 ≤{p.box_atr:g}×ATR · "
          f"实体 ≥{p.body_atr:g}×ATR · 量 ≥{p.vol_mult:g}×20日均量 · "
          f"ATR ≤{p.atr_max:g}% · {lb_text}）" + RESET)
    print(f"{scope} {extra}")
    print(f"{mode}命中 {len(hits)} 只" + (f"，显示前 {len(rows)} 只" if len(rows) < len(hits) else ""))
    if reasons:
        top = sorted(reasons.items(), key=lambda kv: -kv[1])[:4]
        print(DIM + "未命中主因: " + "、".join(f"{k} {v}" for k, v in top) + RESET)
    if not rows:
        print(DIM + "无命中。可放宽参数（--box-atr/--vol-mult/--atr-max），"
                    + ("或看突破信号用 --signal。" if p.watch
                       else "或用 --lookback 扩大回看范围、去掉 --signal 看预备箱体。") + RESET)
    else:
        print()
        if p.watch:
            print_watch(rows)
        else:
            print_signals(rows, p)

    if p.csv:
        export_rows = hits if p.csv_all else rows
        save_csv(p.csv, "watch" if p.watch else "signal", export_rows, p)
        print(f"\n已导出 {len(export_rows)} 行 → {p.csv}"
              + ("" if p.csv_all or len(rows) == len(hits) else "（默认只导出 --top 前 N 行，--csv-all 导出全部）"))
    print(f"\n用时 {time.time() - t0:.1f}s · 盘中运行时最后一根K线为实时快照，收盘前信号可能变化")
    print(DIM + "提示: 规则为公开「钻潜」思想的程序化近似；仅供学习研究，不构成投资建议。" + RESET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
