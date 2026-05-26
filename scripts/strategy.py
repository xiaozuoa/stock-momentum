#!/usr/bin/env python3
"""四因子动量轮动策略引擎"""

import json, os, sys, io, math
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from data_engine import fetch_kline, fetch_csi300_index, get_stock_pool, WORKSPACE

# ============================================
# 因子计算
# ============================================
def calc_momentum(data, lookback=120):
    """中期动量: 120日收益率"""
    if len(data) < lookback + 1:
        return None
    return (data[-1]["c"] - data[-lookback]["c"]) / data[-lookback]["c"]

def calc_volume_ratio(data):
    """量能确认: 20日均量 / 60日均量"""
    if len(data) < 60:
        return None
    v20 = sum(d["v"] for d in data[-20:]) / 20
    v60 = sum(d["v"] for d in data[-60:]) / 60
    return v20 / v60 if v60 > 0 else 1

def calc_relative_strength(data, idx_data):
    """相对强度: 个股20日收益 - 指数20日收益"""
    if len(data) < 21 or len(idx_data) < 21:
        return None
    stock_ret = (data[-1]["c"] - data[-20]["c"]) / data[-20]["c"]
    idx_ret = (idx_data[-1]["c"] - idx_data[-20]["c"]) / idx_data[-20]["c"]
    return stock_ret - idx_ret

def calc_short_term_quality(data):
    """短期质量: -5日收益, 越小(跌得越多)越好, 防追高"""
    if len(data) < 6:
        return None
    return -(data[-1]["c"] - data[-5]["c"]) / data[-5]["c"]

def calc_max_drawdown_60d(data):
    """60日最大回撤, 过滤高波动股"""
    if len(data) < 60:
        return None
    peak = data[-60]["c"]
    max_dd = 0
    for d in data[-59:]:
        dd = (d["c"] - peak) / peak
        if d["c"] > peak:
            peak = d["c"]
        if dd < max_dd:
            max_dd = dd
    return abs(max_dd)

# ============================================
# 大盘择时
# ============================================
def check_market_timing(idx_data):
    """沪深300是否在200日均线之上"""
    if len(idx_data) < 200:
        return False  # 数据不足, 保守不持仓
    ma200 = sum(d["c"] for d in idx_data[-200:]) / 200
    current = idx_data[-1]["c"]
    above = current > ma200
    slope = (ma200 - sum(d["c"] for d in idx_data[-220:-20]) / 200) / ma200
    return {"above_ma": above, "ma200": round(ma200, 2), "current": current, "slope": round(slope, 4)}

# ============================================
# 综合评分
# ============================================
# 权重配置
WEIGHTS = {
    "momentum": 0.35,      # 中期动量
    "volume": 0.25,         # 量能确认
    "relative_strength": 0.25,  # 相对强度
    "short_term_quality": 0.15, # 短期质量
}

def rank_stocks(codes, idx_data, risk_level="balanced"):
    """
    对所有股票四因子打分排序。
    risk_level: 'conservative'(10只) / 'balanced'(5只) / 'aggressive'(3只)
    返回: [{code, name, score, factors...}, ...]
    """
    results = []
    for code in codes:
        data = fetch_kline(code, 200)
        if len(data) < 125:
            continue

        # 四个因子
        mom = calc_momentum(data, 120)
        vol = calc_volume_ratio(data)
        rs = calc_relative_strength(data, idx_data)
        stq = calc_short_term_quality(data)

        if None in (mom, vol, rs, stq):
            continue

        # 归一化到 0-1 (粗略: 因子值的百分位排名)
        # 这里先算原始值, 后面统一归一化
        results.append({
            "code": code,
            "close": data[-1]["c"],
            "date": data[-1]["date"],
            "mom_raw": round(mom, 4),
            "vol_raw": round(vol, 4),
            "rs_raw": round(rs, 4),
            "stq_raw": round(stq, 4),
            "max_dd": round(calc_max_drawdown_60d(data) or 0, 4),
        })

    if not results:
        return []

    n = len(results)

    # 归一化: 每个因子在全体股票中的百分位
    for key in ["mom_raw", "vol_raw", "rs_raw", "stq_raw"]:
        values = [r[key] for r in results]
        sorted_vals = sorted(values)
        for r in results:
            val = r[key]
            # 百分位排名 → 0-1
            rank = sorted_vals.index(val) if val in sorted_vals else 0
            # 对于 stq (短期质量), 越小越好, 反转
            if key == "stq_raw":
                rank = n - 1 - rank
            pct = rank / max(n - 1, 1)
            r[key.replace("_raw", "")] = round(pct, 4)

    # 综合得分
    for r in results:
        r["score"] = round(
            r["mom"] * WEIGHTS["momentum"] +
            r["vol"] * WEIGHTS["volume"] +
            r["rs"] * WEIGHTS["relative_strength"] +
            r["stq"] * WEIGHTS["short_term_quality"], 4
        )

    # 排序
    results.sort(key=lambda x: x["score"], reverse=True)

    # 按风险档位选取
    if risk_level == "conservative":
        top_n = 10
    elif risk_level == "aggressive":
        top_n = 3
    else:  # balanced
        top_n = 5

    # 给每个入选的股票赋予仓位权重
    selected = results[:top_n]
    total_score = sum(r["score"] for r in selected)

    for r in selected:
        if total_score > 0:
            r["weight"] = round(r["score"] / total_score, 4)
        else:
            r["weight"] = round(1.0 / len(selected), 4)
        # 如果第一名比第五名高30%以上, 给第一名加码
        if risk_level == "balanced" and len(selected) >= 2:
            if selected[0]["score"] > selected[-1]["score"] * 1.3:
                boost = 0.5  # 额外50%仓位
                selected[0]["weight"] = round(selected[0]["weight"] * (1 + boost), 4)
                # 重新归一化
                total_w = sum(s["weight"] for s in selected)
                for s in selected:
                    s["weight"] = round(s["weight"] / total_w, 4)

    return selected


def run_strategy(risk_level="balanced"):
    """运行完整策略流程, 返回买入建议"""
    now = datetime.now()

    # 1. 大盘择时
    idx_data = fetch_csi300_index(300)
    if not idx_data:
        return {"error": "无法获取指数数据", "action": "hold"}

    timing = check_market_timing(idx_data)
    if not timing["above_ma"]:
        return {
            "action": "empty",
            "reason": f"沪深300({timing['current']:.0f})在200日均线({timing['ma200']:.0f})之下, 空仓避险",
            "timing": timing,
            "date": now.strftime("%Y-%m-%d"),
        }

    # 2. 获取股票池并过滤
    pool = get_stock_pool()
    # 简化: 不逐只过滤(太慢), 直接取有数据的

    # 3. 排名
    ranked = rank_stocks(pool, idx_data, risk_level)

    if not ranked:
        return {"error": "无符合条件的股票", "action": "hold"}

    # 4. 构建建议
    top_n = len(ranked)
    buys = []
    for i, r in enumerate(ranked):
        buys.append({
            "rank": i + 1,
            "code": r["code"],
            "score": round(r["score"] * 100, 1),
            "weight": round(r["weight"] * 100, 1),
            "close": r["close"],
            "factor_detail": {
                "动量(35%)": round(r["mom"] * 100, 1),
                "量能(25%)": round(r["vol"] * 100, 1),
                "相对强度(25%)": round(r["rs"] * 100, 1),
                "短期质量(15%)": round(r["stq"] * 100, 1),
            },
        })

    return {
        "action": "buy",
        "date": now.strftime("%Y-%m-%d"),
        "risk_level": risk_level,
        "timing": timing,
        "buys": buys,
        "stop_loss_pct": 12 if risk_level == "balanced" else (8 if risk_level == "conservative" else 18),
        "next_rebalance": (now + __import__('datetime').timedelta(days=7)).strftime("%Y-%m-%d"),
    }


if __name__ == "__main__":
    print("=" * 60)
    print("四因子动量轮动策略 — 测试")
    print("=" * 60)

    result = run_strategy("balanced")
    if result.get("action") == "empty":
        print(f"\n⛔ {result['reason']}")
    elif result.get("error"):
        print(f"\n❌ {result['error']}")
    else:
        print(f"\n✅ 建议买入 ({result['risk_level']}档):")
        for b in result["buys"]:
            print(f"  #{b['rank']} {b['code']}  得分{b['score']:.0f}  仓位{b['weight']:.0f}%  "
                  f"动量{b['factor_detail']['动量(35%)']:.0f} 量能{b['factor_detail']['量能(25%)']:.0f} "
                  f"相对强度{b['factor_detail']['相对强度(25%)']:.0f} 短质{b['factor_detail']['短期质量(15%)']:.0f}")
        print(f"\n  止损: -{result['stop_loss_pct']}% | 下次换仓: {result['next_rebalance']}")
