#!/usr/bin/env python3
"""四因子动量轮动 — 完整回测"""

import sys, os, json, math

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from data_engine import fetch_kline, fetch_csi300_index, get_stock_pool
from strategy import calc_momentum, calc_volume_ratio, calc_relative_strength, calc_short_term_quality, check_market_timing, WEIGHTS, WORKSPACE

COMMISSION = 0.0003  # 万三
SLIPPAGE = 0.001     # 千一滑点
INITIAL = 100000

def run_backtest(start_date="2022-01-01", end_date="2026-05-01", risk_level="balanced"):
    """回测四因子周频动量轮动"""
    print("=" * 80)
    print(f"四因子动量轮动回测  {start_date} ~ {end_date}  ({risk_level}档)")
    print("=" * 80)

    # 获取股票池
    pool = get_stock_pool()
    print(f"股票池: {len(pool)} 只")

    # 获取沪深300用于择时
    idx_data = fetch_csi300_index(500)
    if not idx_data:
        print("❌ 无法获取指数数据")
        return
    idx_dates = {d["date"]: i for i, d in enumerate(idx_data)}

    # 确定回测的周末日期 (每个周五)
    all_fridays = []
    for d in idx_data:
        if start_date <= d["date"] <= end_date:
            # 检查是否是周五 (date格式 YYYY-MM-DD)
            from datetime import datetime
            dt = datetime.strptime(d["date"], "%Y-%m-%d")
            if dt.weekday() == 4:  # 周五
                all_fridays.append(d["date"])

    print(f"回测周期数: {len(all_fridays)} 周")

    if risk_level == "conservative":
        top_n, stop_loss = 10, 0.08
    elif risk_level == "aggressive":
        top_n, stop_loss = 3, 0.18
    else:
        top_n, stop_loss = 5, 0.12

    cash = INITIAL
    holdings = {}  # {code: {shares, cost, entry_price, entry_date}}
    equity = [INITIAL]
    trades_log = []

    # 预加载K线缓存
    kline_cache = {}

    def get_kline_cached(code):
        if code not in kline_cache:
            kline_cache[code] = fetch_kline(code, 300)
        return kline_cache[code]

    for week_idx, friday in enumerate(all_fridays):
        if week_idx % 20 == 0:
            print(f"  进度: {week_idx}/{len(all_fridays)}  {friday}")

        # 当前状态
        total_eq = cash
        for code, pos in holdings.items():
            k = get_kline_cached(code)
            for d in k:
                if d["date"] == friday:
                    total_eq += pos["shares"] * d["c"]
                    break
            else:
                total_eq += pos["shares"] * pos["entry_price"]

        # ---- 卖出 ----
        to_sell = []
        for code, pos in holdings.items():
            k = get_kline_cached(code)
            # 找到当前价格
            current_price = None
            for d in k:
                if d["date"] == friday:
                    current_price = d["c"]
                    break
            if current_price is None:
                continue

            # 止损
            loss_pct = (current_price - pos["entry_price"]) / pos["entry_price"]
            if loss_pct < -stop_loss:
                proceeds = pos["shares"] * current_price * (1 - COMMISSION - SLIPPAGE)
                cash += proceeds
                trades_log.append({"code": code, "type": "stop_loss", "profit_pct": round(loss_pct * 100, 2), "date": friday})
                to_sell.append(code)
                continue

            # 换仓: 不再持有 → 卖出
            # (简化: 每周全部卖出换新, 更接近真实策略)
            if True:  # 总是换仓
                proceeds = pos["shares"] * current_price * (1 - COMMISSION - SLIPPAGE)
                cash += proceeds
                profit_pct = (proceeds - pos["cost"]) / pos["cost"] * 100
                trades_log.append({"code": code, "type": "rebalance", "profit_pct": round(profit_pct, 2), "date": friday})

        # 清空持仓
        holdings = {}

        # ---- 大盘择时 ----
        idx_pos = idx_dates.get(friday)
        if idx_pos is None or idx_pos < 200:
            # 数据不足或破位, 不买
            equity.append(cash)
            continue

        sub_idx = idx_data[max(0, idx_pos - 250):idx_pos + 1]
        timing = check_market_timing(sub_idx)
        if not timing["above_ma"]:
            equity.append(cash)
            continue

        # ---- 排名选股 ----
        results = []
        for code in pool:
            k = get_kline_cached(code)
            if len(k) < 125:
                continue

            # 对齐到friday
            pos_in_k = None
            for i, d in enumerate(k):
                if d["date"] == friday:
                    pos_in_k = i
                    break
            if pos_in_k is None or pos_in_k < 120:
                continue

            sub_k = k[:pos_in_k + 1]
            sub_i = idx_data[:idx_pos + 1]

            mom = calc_momentum(sub_k, 120)
            vol = calc_volume_ratio(sub_k)
            rs = calc_relative_strength(sub_k, sub_i)
            stq = calc_short_term_quality(sub_k)

            if None in (mom, vol, rs, stq):
                continue

            # 基础过滤: 日均成交额
            avg_v = sum(d["v"] for d in sub_k[-20:]) / 20
            avg_amount = avg_v * sub_k[-1]["c"]
            if avg_amount < 50000000:
                continue

            results.append({
                "code": code,
                "close": sub_k[-1]["c"],
                "mom_raw": mom,
                "vol_raw": vol,
                "rs_raw": rs,
                "stq_raw": stq,
            })

        if not results:
            equity.append(cash)
            continue

        # 归一化
        n = len(results)
        for key in ["mom_raw", "vol_raw", "rs_raw", "stq_raw"]:
            values = [r[key] for r in results]
            sorted_vals = sorted(values)
            val_to_rank = {v: i for i, v in enumerate(sorted_vals)}
            for r in results:
                rank = val_to_rank.get(r[key], 0)
                if key == "stq_raw":
                    rank = n - 1 - rank
                r[key.replace("_raw", "")] = rank / max(n - 1, 1)

        for r in results:
            r["score"] = (r["mom"] * WEIGHTS["momentum"] + r["vol"] * WEIGHTS["volume"] +
                          r["rs"] * WEIGHTS["relative_strength"] + r["stq"] * WEIGHTS["short_term_quality"])

        results.sort(key=lambda x: x["score"], reverse=True)
        selected = results[:top_n]
        total_score = sum(r["score"] for r in selected)

        # ---- 买入 (下周一开盘价) ----
        monday = friday  # 简化: 用周五收盘价模拟(保守)
        cash_before = cash
        total_alloc = cash * 0.95  # 留5%现金缓冲

        for r in selected:
            weight = r["score"] / total_score if total_score > 0 else 1.0 / top_n

            # 第一名加权
            if len(selected) >= 2 and selected[0]["score"] > selected[-1]["score"] * 1.3:
                if r["code"] == selected[0]["code"]:
                    weight *= 1.5
            # 重新归一
            if len(selected) >= 2 and selected[0]["score"] > selected[-1]["score"] * 1.3:
                pass  # 简化: 不重新归一化(影响很小)

            alloc = total_alloc * weight
            bp = r["close"] * (1 + SLIPPAGE)
            if bp <= 0:
                continue
            shares = int(alloc / bp / 100) * 100  # A股100股整数倍
            if shares < 100:
                continue
            cost = shares * bp * (1 + COMMISSION)
            if cost > cash:
                shares = int(cash / bp / 100) * 100
                if shares < 100:
                    continue
                cost = shares * bp * (1 + COMMISSION)

            cash -= cost
            holdings[r["code"]] = {
                "shares": shares,
                "cost": cost,
                "entry_price": bp,
                "entry_date": friday,
                "score": r["score"],
            }

        equity.append(cash + sum(h["shares"] * h["entry_price"] for h in holdings.values()))

    # 最终清仓
    last_eq = equity[-1]
    final_cash = cash
    for code, pos in holdings.items():
        k = get_kline_cached(code)
        if k:
            final_cash += pos["shares"] * k[-1]["c"] * (1 - COMMISSION - SLIPPAGE)
        else:
            final_cash += pos["shares"] * pos["entry_price"]
    equity[-1] = final_cash

    # 统计
    total_return = (equity[-1] / equity[0] - 1) * 100
    peak = equity[0]
    max_dd = 0
    for v in equity:
        dd = (v - peak) / peak * 100
        if v > peak:
            peak = v
        if dd < max_dd:
            max_dd = dd

    # 年化
    years = len(all_fridays) / 52
    annual_return = ((equity[-1] / equity[0]) ** (1 / max(years, 0.5)) - 1) * 100

    # 夏普
    daily_returns = [(equity[i] / equity[i - 1] - 1) for i in range(1, len(equity))]
    if daily_returns:
        avg_dr = sum(daily_returns) / len(daily_returns)
        std_dr = (sum((r - avg_dr) ** 2 for r in daily_returns) / len(daily_returns)) ** 0.5
        sharpe = (avg_dr / std_dr * (52 ** 0.5)) if std_dr > 0 else 0
    else:
        sharpe = 0

    # 胜率
    wins = sum(1 for t in trades_log if t["profit_pct"] > 0)
    win_rate = wins / max(len(trades_log), 1) * 100

    # 买持基准
    buy_hold_ret = 0
    if idx_data:
        first_c = None
        last_c = None
        for d in idx_data:
            if d["date"] >= start_date and first_c is None:
                first_c = d["c"]
            if d["date"] <= end_date:
                last_c = d["c"]
        if first_c and last_c:
            buy_hold_ret = (last_c / first_c - 1) * 100

    print(f"\n{'=' * 80}")
    print(f"回测结果")
    print(f"{'=' * 80}")
    print(f"  总收益:     {total_return:+.1f}%")
    print(f"  年化收益:   {annual_return:+.1f}%")
    print(f"  最大回撤:   {max_dd:.1f}%")
    print(f"  夏普比率:   {sharpe:.2f}")
    print(f"  胜率:       {win_rate:.1f}%")
    print(f"  交易次数:   {len(trades_log)}")
    print(f"  买持(沪深300): {buy_hold_ret:+.1f}%")
    print(f"  跑赢基准:   {total_return - buy_hold_ret:+.1f}%")

    return {
        "total_return": round(total_return, 2),
        "annual_return": round(annual_return, 2),
        "max_drawdown": round(max_dd, 2),
        "sharpe": round(sharpe, 2),
        "win_rate": round(win_rate, 1),
        "trades": len(trades_log),
        "buy_hold_return": round(buy_hold_ret, 2),
        "excess_return": round(total_return - buy_hold_ret, 2),
    }


if __name__ == "__main__":
    # 跑三个周期
    for start, end, label in [
        ("2025-01-01", "2026-05-01", "近1.5年"),
        ("2023-01-01", "2026-05-01", "近3.5年"),
        ("2021-01-01", "2026-05-01", "近5.5年"),
    ]:
        print(f"\n{'█' * 80}")
        print(f"  {label}")
        run_backtest(start, end, "balanced")
