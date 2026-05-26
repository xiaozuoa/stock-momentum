#!/usr/bin/env python3
"""每周五盘后邮件: A股动量轮动买入/卖出建议"""

import os, sys, io, smtplib, json
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import run_strategy

CONFIG_FILE = os.path.join(os.path.expanduser("~/.stock-momentum/workspace"), "alert_config.json")

def load_config():
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
        except:
            pass
    return {
        "email_from": os.environ.get("STOCK_EMAIL_FROM") or cfg.get("email_from", ""),
        "email_to": os.environ.get("STOCK_EMAIL_TO") or cfg.get("email_to", ""),
        "smtp_pass": os.environ.get("SMTP_PASS") or cfg.get("smtp_pass", ""),
        "smtp_host": os.environ.get("STOCK_SMTP_HOST") or cfg.get("smtp_host", "smtp.qq.com"),
        "smtp_port": int(os.environ.get("STOCK_SMTP_PORT") or cfg.get("smtp_port", "465")),
    }

CFG = load_config()

def send_email(result):
    if not CFG["smtp_pass"]:
        print("未配置SMTP, 跳过发送")
        return False

    now = datetime.now()
    risk = result.get("risk_level", "balanced")

    if result.get("action") == "empty":
        subject = f"⛔ 空仓避险 — {now.strftime('%m-%d')}"
        body = f"⏰ {now.strftime('%m月%d日 %H:%M')}\n\n"
        body += "━━━━━━━━━━━━━━━━━━\n"
        body += f"  空仓 — {result['reason']}\n"
        body += "━━━━━━━━━━━━━━━━━━\n\n"
        body += "把钱放国债逆回购, 下周五再看。\n"
    elif result.get("error"):
        subject = f"⚠️ 策略异常 — {now.strftime('%m-%d')}"
        body = f"策略运行异常: {result['error']}"
    else:
        buys = result["buys"]
        risk_label = {"conservative": "保守(10只)", "balanced": "均衡(5只)", "aggressive": "激进(3只)"}.get(risk, risk)

        subject = f"📈 买入信号 — {risk_label} — {now.strftime('%m-%d')}"

        lines = []
        lines.append(f"⏰ {now.strftime('%m月%d日 %H:%M')}")
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append(f"  动量轮动 {risk_label}")
        lines.append(f"  下周买入以下股票, 拿一周后换")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("")
        lines.append(f"📌 择时: 沪深300在200日均线之上 (安全)")
        lines.append(f"📌 止损: -{result['stop_loss_pct']:.0f}% 立刻卖出")
        lines.append("")

        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("  买这些 (周一开盘价, 按比例分配)")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")

        for b in buys:
            lines.append(f"  #{b['rank']} {b['code']}  得分{b['score']:.0f}分  仓位{b['weight']:.0f}%  现价约{b['close']:.2f}元")
            fd = b['factor_detail']
            lines.append(f"      动量{fd['动量(35%)']:.0f} | 量能{fd['量能(25%)']:.0f} | 相对强度{fd['相对强度(25%)']:.0f} | 短质{fd['短期质量(15%)']:.0f}")

        lines.append("")
        lines.append("  怎么买: 周一上午9:30开盘, 中山证券APP")
        lines.append("  按上面仓位比例买入, 每个至少买一手(100股)")
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("  什么时候卖")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append(f"  ① 下周五收盘前 → 全部卖出, 换下一批")
        lines.append(f"  ② 任意一只跌超{result['stop_loss_pct']:.0f}% → 立刻止损不犹豫")
        lines.append(f"  ③ 收到空仓邮件 → 全部清仓, 等信号")
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("  风险提示")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("  ⚠ 个股比ETF波动大, 单周跌5-10%很正常")
        lines.append("  ⚠ 不要加戏, 不要手动调, 严格执行")
        lines.append(f"  ⚠ 下周换仓日: {result['next_rebalance']}")
        lines.append("")
        lines.append("📬 每周五自动发送")

        body = "\n".join(lines)

    try:
        msg = MIMEMultipart()
        msg["From"] = CFG["email_from"]
        msg["To"] = CFG["email_to"]
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain", "utf-8"))

        server = smtplib.SMTP_SSL(CFG["smtp_host"], CFG["smtp_port"], timeout=30)
        server.login(CFG["email_from"], CFG["smtp_pass"])
        server.sendmail(CFG["email_from"], CFG["email_to"], msg.as_string())
        server.quit()
        print(f"✅ 已发送 → {CFG['email_to']}")
        return True
    except Exception as e:
        print(f"❌ 发送失败: {e}")
        return False


if __name__ == "__main__":
    print("=" * 60)
    print("A股动量轮动 v1 — 信号生成")
    print("=" * 60)

    result = run_strategy("balanced")
    if result.get("action") == "empty":
        print(f"\n⛔ {result['reason']}")
    elif result.get("error"):
        print(f"\n❌ {result['error']}")
    else:
        print(f"\n✅ {len(result['buys'])} 只入选:")
        for b in result["buys"]:
            print(f"  #{b['rank']} {b['code']}  {b['score']:.0f}分  {b['weight']:.0f}%")

    send_email(result)
