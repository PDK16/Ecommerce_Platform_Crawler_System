# -*- coding: utf-8 -*-
"""
report.py —— 生成单文件 HTML 数据看板（专业 BI 风格）

设计目标（对应课程设计的"可视化"环节）：
    1. 现代商务看板：毛玻璃卡片 + 柔和投影 + 大圆角 + 商务蓝主色
    2. 浅色 / 深色一键切换，配色全部由 CSS 变量和图表主题两处统一控制
    3. 顶部 6 个 KPI 指标，数值带滚动加载动画
    4. 四个图表全部可交互，并且"点击品牌 / 点击价格区间"能联动全页
    5. 每个图表都能导出 PNG、全屏查看
    6. 单文件输出：echarts 本体内联、数据内联，不依赖任何 CDN，双击可开

数据来源：SQLite（db.py 里查出来的商品数据 + 价格快照）
"""

import json
import math
import os
from datetime import datetime

import config
import db


# ============================================================
# 一、小工具
# ============================================================

def esc(text):
    """HTML 转义，防止商品标题里的 < > & 把页面结构弄坏"""
    if text is None:
        return ""
    return (str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def fmt_price(value):
    """价格格式化成 ¥12,345 这种好看的样子"""
    if value is None:
        return "—"
    return "¥{:,.0f}".format(value) if float(value).is_integer() else "¥{:,.2f}".format(value)


def fmt_comment(value):
    """评论数：过万显示成 1.2万，读起来更直观"""
    if value is None:
        return "—"
    if value >= 10000:
        return "{:.1f}万".format(value / 10000)
    return "{:,}".format(value)


def safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ============================================================
# 二、数据准备
# ============================================================

def build_products(latest_rows):
    """
    把数据库行整理成前端要用的紧凑结构。

    注意：苏宁搜索结果里**没有销量字段**，只有评论/评价数。
    项目里用"评论数"作为销量热度的近似指标（买得多通常评价多），
    页面上会明确标注这一点，避免误导。
    """
    products = []
    for row in latest_rows:
        price = safe_float(row.get("price"))
        comment = int(row.get("comment_count") or 0)
        if price <= 0:
            continue      # 没有有效价格的商品不参与分析

        # 性价比分：评论数取对数压平数量级，再除以价格
        score = round(10000 * math.log10(comment + 10) / price, 2)

        brand = (row.get("brand") or "").strip() or "其他"
        model = (row.get("model") or "").strip()
        name = (brand + " " + model).strip() if model else brand

        products.append({
            "sku": row.get("sku_id") or "",
            "title": row.get("title") or "",
            "brand": brand,
            "model": model,
            "name": name,
            "shop": (row.get("shop") or "").strip() or "—",
            "url": row.get("url") or "",
            "price": round(price, 2),
            "comment": comment,
            "score": score,
        })

    # 按价格升序，页面上看起来更整齐
    products.sort(key=lambda x: x["price"])
    return products


def build_change_rows(history):
    """
    逐个商品的"上一次运行 vs 本次运行"对比。
    只有两个批次都采到的商品才能算涨跌。
    """
    run_ids = sorted({record["run_id"] for record in history})
    if len(run_ids) < 2:
        return [], None, None

    prev_run, cur_run = run_ids[-2], run_ids[-1]

    grouped = {}
    for record in history:
        item = grouped.setdefault(record["sku_id"], {
            "sku": record["sku_id"],
            "title": record["title"],
            "name": " ".join(x for x in [record.get("brand"), record.get("model")] if x) or "—",
            "prices": {},
        })
        if record["price"] is not None:
            item["prices"][record["run_id"]] = record["price"]

    rows = []
    for item in grouped.values():
        prices = item["prices"]
        if prev_run not in prices or cur_run not in prices:
            continue
        prev_price, cur_price = prices[prev_run], prices[cur_run]
        if not prev_price or prev_price <= 0 or cur_price is None:
            continue
        diff = round(cur_price - prev_price, 2)
        rows.append({
            "sku": item["sku"],
            "name": item["name"][:26],
            "prev": prev_price,
            "cur": cur_price,
            "diff": diff,
            "percent": round(diff / prev_price * 100, 2),
            "min": min(prices.values()),
            "max": max(prices.values()),
            "runs": len(prices),
        })

    rows.sort(key=lambda x: abs(x["percent"]), reverse=True)
    return rows, prev_run, cur_run


def build_run_summary(history):
    """按运行批次聚合整体指标，用于"整体对比"小表"""
    by_run = {}
    for record in history:
        if record["price"] is None:
            continue
        bucket = by_run.setdefault(record["run_id"], {"count": 0, "total": 0.0, "min": None, "max": None})
        bucket["count"] += 1
        bucket["total"] += record["price"]
        bucket["min"] = record["price"] if bucket["min"] is None else min(bucket["min"], record["price"])
        bucket["max"] = record["price"] if bucket["max"] is None else max(bucket["max"], record["price"])

    rows = []
    for run_id in sorted(by_run):
        bucket = by_run[run_id]
        rows.append({
            "run_id": run_id,
            "count": bucket["count"],
            "avg": round(bucket["total"] / bucket["count"], 2),
            "min": bucket["min"],
            "max": bucket["max"],
        })
    return rows


# ============================================================
# 三、表格片段（服务端渲染，前端只负责按筛选条件显示/隐藏行）
# ============================================================

def render_detail_rows(products):
    """
    商品明细表的行。
    每行带上 data-sku / data-brand / data-price，前端筛选时直接按属性过滤，不用重新请求。
    """
    trs = []
    for index, item in enumerate(products, 1):
        title = esc(item["title"][:68])
        link = item["url"]
        title_html = '<a href="{}" target="_blank" rel="noreferrer">{}</a>'.format(esc(link), title) if link else title
        trs.append(
            '<tr data-sku="{sku}" data-brand="{brand}" data-price="{price}">'
            '<td class="rank">{idx}</td>'
            '<td>{title}</td>'
            '<td><span class="pill">{brand}</span></td>'
            '<td>{model}</td>'
            '<td>{shop}</td>'
            '<td class="num price">{p}</td>'
            '<td class="num">{c}</td>'
            '<td class="num score">{s}</td>'
            "</tr>".format(
                sku=esc(item["sku"]), brand=esc(item["brand"]), price=item["price"],
                idx=index, title=title_html,
                model=esc(item["model"] or "—"), shop=esc(item["shop"]),
                p=fmt_price(item["price"]), c=fmt_comment(item["comment"]), s=item["score"],
            )
        )
    return "\n".join(trs)


def render_top_rows(products):
    """高性价比 TOP N：按性价比分排序取前 N 个"""
    ranked = sorted(products, key=lambda x: x["score"], reverse=True)[:config.VALUE_TOP_N]
    trs = []
    for index, item in enumerate(ranked, 1):
        medal = {1: "gold", 2: "silver", 3: "bronze"}.get(index, "")
        trs.append(
            '<tr data-sku="{sku}" data-brand="{brand}" data-price="{price}">'
            '<td><span class="rank-badge {medal}">{idx}</span></td>'
            '<td>{name}</td>'
            '<td>{title}</td>'
            '<td class="num price">{p}</td>'
            '<td class="num">{c}</td>'
            '<td class="num score">{s}</td>'
            "</tr>".format(
                sku=esc(item["sku"]), brand=esc(item["brand"]), price=item["price"],
                medal=medal, idx=index,
                name=esc(item["name"]), title=esc(item["title"][:52]),
                p=fmt_price(item["price"]), c=fmt_comment(item["comment"]), s=item["score"],
            )
        )
    return "\n".join(trs)


def render_change_rows(rows):
    """价格浮动的逐商品行"""
    if not rows:
        return ('<tr><td colspan="8" class="empty">没有可对比的商品'
                "（需要上一次和本次都采到同一个商品）</td></tr>")

    trs = []
    for row in rows:
        if row["diff"] > 0:
            cls, arrow, diff_text = "up", "▲", "{:+,.0f}".format(row["diff"])
            pct_text = "{:+.2f}%".format(row["percent"])
        elif row["diff"] < 0:
            cls, arrow, diff_text = "down", "▼", "{:+,.0f}".format(row["diff"])
            pct_text = "{:+.2f}%".format(row["percent"])
        else:
            cls, arrow, diff_text, pct_text = "flat", "", "持平", "0.00%"

        trs.append(
            '<tr data-sku="{sku}">'
            "<td>{name}</td>"
            '<td class="num">{prev}</td>'
            '<td class="num">{cur}</td>'
            '<td class="num {cls}">{arrow} {diff}</td>'
            '<td class="num {cls}">{pct}</td>'
            '<td class="num">{minp}</td>'
            '<td class="num">{maxp}</td>'
            '<td class="num">{runs}</td>'
            "</tr>".format(
                sku=esc(row["sku"]), name=esc(row["name"]),
                prev=fmt_price(row["prev"]), cur=fmt_price(row["cur"]),
                cls=cls, arrow=arrow, diff=diff_text, pct=pct_text,
                minp=fmt_price(row["min"]), maxp=fmt_price(row["max"]), runs=row["runs"],
            )
        )
    return "\n".join(trs)


def render_run_summary(summary_rows):
    """整体对比小表：上一次 vs 本次（商品数 / 均价 / 最低 / 最高）"""
    if len(summary_rows) < 2:
        return '<p class="empty">目前只有 {} 次运行，再跑一次采集就能看到对比。</p>'.format(
            len(summary_rows))

    prev, cur = summary_rows[-2], summary_rows[-1]

    def row_html(label, prev_value, cur_value, is_price=True):
        p_text = fmt_price(prev_value) if is_price else str(prev_value)
        c_text = fmt_price(cur_value) if is_price else str(cur_value)

        if not prev_value:
            return "<tr><td>{}</td><td class='num'>{}</td><td class='num'>{}</td><td class='num flat'>—</td></tr>".format(
                label, p_text, c_text)

        diff = cur_value - prev_value
        percent = diff / prev_value * 100
        if diff > 0:
            cls, arrow, pct = "up", "▲", "{:+.2f}%".format(percent)
        elif diff < 0:
            cls, arrow, pct = "down", "▼", "{:+.2f}%".format(percent)
        else:
            cls, arrow, pct = "flat", "", "持平"

        return (
            "<tr><td>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
            "<td class='num {}'>{} {}</td></tr>"
        ).format(label, p_text, c_text, cls, arrow, pct)

    rows = [
        row_html("商品数量", prev["count"], cur["count"], is_price=False),
        row_html("平均价格", prev["avg"], cur["avg"]),
        row_html("最低价格", prev["min"], cur["min"]),
        row_html("最高价格", prev["max"], cur["max"]),
    ]

    return (
        '<p class="hint">整体对比：<b>{}</b> → <b>{}</b></p>'
        '<table class="data"><thead><tr><th>指标</th><th>上次运行</th><th>本次运行</th><th>变化</th></tr></thead>'
        "<tbody>{}</tbody></table>".format(esc(prev["run_id"]), esc(cur["run_id"]), "".join(rows))
    )


# ============================================================
# 四、页面模板（单文件：echarts 内联 + 数据内联）
# ============================================================

# 注意：这里必须用原始字符串 r"""..."""
# 模板里有大量 JavaScript，里面的 '\n' 要原样保留成"反斜杠+n"。
# 如果用普通字符串，Python 会把 \n 变成真正的换行，JS 的字符串就被截断了，
# 浏览器会报 "Invalid or unexpected token"，整个脚本直接不执行。
PAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
/* ============ 主题变量：浅色/深色只改这里 ============ */
:root[data-theme="dark"] {
    --bg: #080b12;
    --bg-glow-1: rgba(37, 99, 235, .20);
    --bg-glow-2: rgba(6, 182, 212, .14);
    --card: rgba(20, 26, 36, .72);
    --card-solid: #111725;
    --border: rgba(148, 163, 184, .14);
    --border-strong: rgba(148, 163, 184, .28);
    --text: #e8eef7;
    --text-dim: #94a3b8;
    --text-faint: #64748b;
    --primary: #3b82f6;
    --primary-soft: rgba(59, 130, 246, .14);
    --accent: #22d3ee;
    --up: #f87171;
    --down: #34d399;
    --table-head: rgba(30, 41, 59, .55);
    --row-hover: rgba(59, 130, 246, .10);
    --shadow: 0 18px 46px rgba(0, 0, 0, .55);
}
:root[data-theme="light"] {
    --bg: #eef3fa;
    --bg-glow-1: rgba(59, 130, 246, .16);
    --bg-glow-2: rgba(6, 182, 212, .12);
    --card: rgba(255, 255, 255, .78);
    --card-solid: #ffffff;
    --border: rgba(15, 23, 42, .10);
    --border-strong: rgba(15, 23, 42, .18);
    --text: #0f172a;
    --text-dim: #475569;
    --text-faint: #94a3b8;
    --primary: #1d4ed8;
    --primary-soft: rgba(29, 78, 216, .10);
    --accent: #0891b2;
    --up: #dc2626;
    --down: #059669;
    --table-head: rgba(241, 245, 249, .9);
    --row-hover: rgba(29, 78, 216, .07);
    --shadow: 0 16px 40px rgba(15, 23, 42, .10);
}

* { box-sizing: border-box; }

body {
    margin: 0;
    padding: 26px 30px 40px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    color: var(--text);
    background: var(--bg);
    background-image:
        radial-gradient(900px 520px at 12% -8%, var(--bg-glow-1), transparent 60%),
        radial-gradient(760px 480px at 88% 4%, var(--bg-glow-2), transparent 58%);
    background-attachment: fixed;
    transition: background-color .35s ease, color .35s ease;
    -webkit-font-smoothing: antialiased;
}

.wrap { max-width: 1560px; margin: 0 auto; }

/* ============ 顶栏 ============ */
.topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    margin-bottom: 22px;
    flex-wrap: wrap;
}
.brand h1 {
    margin: 0 0 6px;
    font-size: 23px;
    font-weight: 700;
    letter-spacing: .4px;
}
.brand h1 em {
    font-style: normal;
    background: linear-gradient(96deg, var(--primary), var(--accent) 70%);
    -webkit-background-clip: text;
    background-clip: text;
    -webkit-text-fill-color: transparent;
}
.brand .meta {
    margin: 0;
    font-size: 12.5px;
    color: var(--text-faint);
    line-height: 1.7;
}
.top-actions { display: flex; align-items: center; gap: 10px; }

/* 主题切换开关 */
.theme-toggle {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 9px 15px;
    border-radius: 999px;
    border: 1px solid var(--border-strong);
    background: var(--card);
    backdrop-filter: blur(12px);
    color: var(--text-dim);
    font-size: 13px;
    cursor: pointer;
    transition: all .25s ease;
}
.theme-toggle:hover { border-color: var(--primary); color: var(--primary); transform: translateY(-1px); }
.theme-toggle .dot {
    width: 9px; height: 9px; border-radius: 50%;
    background: linear-gradient(135deg, var(--primary), var(--accent));
    box-shadow: 0 0 10px var(--primary);
}

/* ============ 开始采集按钮 ============ */
.crawl-btn {
    display: inline-flex;
    align-items: center;
    gap: 9px;
    padding: 9px 18px;
    border-radius: 999px;
    border: 1px solid transparent;
    background: linear-gradient(96deg, var(--primary), var(--accent));
    color: #fff;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 8px 22px rgba(37, 99, 235, .32);
    transition: transform .22s ease, box-shadow .22s ease, opacity .22s ease;
}
.crawl-btn:hover:not(:disabled) { transform: translateY(-2px); box-shadow: 0 12px 28px rgba(37, 99, 235, .45); }
.crawl-btn:disabled { cursor: not-allowed; opacity: .78; }
.crawl-btn .spin {
    width: 11px; height: 11px;
    border-radius: 50%;
    border: 2px solid rgba(255, 255, 255, .45);
    border-top-color: #fff;
    display: none;
}
.crawl-btn.running .spin { display: inline-block; animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ============ 采集进度面板 ============ */
.crawl-panel {
    background: var(--card);
    backdrop-filter: blur(16px);
    border: 1px solid var(--border-strong);
    border-radius: 16px;
    box-shadow: var(--shadow);
    padding: 16px 18px;
    margin-bottom: 18px;
    animation: fadeUp .35s ease both;
}
.crawl-head {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 13px;
    margin-bottom: 10px;
    flex-wrap: wrap;
}
.crawl-head .live-dot {
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 0 var(--accent);
    animation: livePulse 1.6s infinite;
}
@keyframes livePulse {
    0%   { box-shadow: 0 0 0 0 rgba(34, 211, 238, .6); }
    70%  { box-shadow: 0 0 0 9px rgba(34, 211, 238, 0); }
    100% { box-shadow: 0 0 0 0 rgba(34, 211, 238, 0); }
}
.crawl-head b { color: var(--text); font-weight: 650; }
.crawl-head span.crawl-meta { color: var(--text-faint); font-size: 12px; }
#crawlLog {
    margin: 0;
    max-height: 168px;
    overflow: auto;
    padding: 11px 13px;
    border-radius: 10px;
    background: rgba(0, 0, 0, .28);
    color: var(--text-dim);
    font-family: Consolas, "Courier New", monospace;
    font-size: 11.5px;
    line-height: 1.75;
    white-space: pre-wrap;
    word-break: break-all;
}
:root[data-theme="light"] #crawlLog { background: rgba(15, 23, 42, .05); }

/* ============ 卡片通用 ============ */
.card {
    background: var(--card);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--border);
    border-radius: 18px;
    box-shadow: var(--shadow);
    padding: 20px 22px;
    margin-bottom: 20px;
    transition: transform .28s cubic-bezier(.22,.61,.36,1), box-shadow .28s ease, border-color .28s ease;
}
.card:hover { border-color: var(--border-strong); }
.card-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 14px;
    margin-bottom: 6px;
    flex-wrap: wrap;
}
.card h2 {
    margin: 0 0 4px;
    font-size: 15.5px;
    font-weight: 650;
    letter-spacing: .3px;
}
.card h2 em {
    font-style: normal;
    color: var(--accent);
    margin-left: 4px;
}
.card .desc {
    margin: 0;
    font-size: 12.5px;
    color: var(--text-faint);
    line-height: 1.7;
}

/* 图表工具按钮 */
.tools { display: flex; gap: 8px; flex-shrink: 0; }
.tools button {
    padding: 6px 12px;
    border-radius: 9px;
    border: 1px solid var(--border-strong);
    background: transparent;
    color: var(--text-dim);
    font-size: 12px;
    cursor: pointer;
    transition: all .2s ease;
    white-space: nowrap;
}
.tools button:hover {
    color: var(--primary);
    border-color: var(--primary);
    background: var(--primary-soft);
}
.tools button.active { color: var(--primary); border-color: var(--primary); background: var(--primary-soft); }

/* ============ KPI ============ */
.kpi-row {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 16px;
    margin-bottom: 20px;
}
.kpi {
    background: var(--card);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--border);
    border-radius: 16px;
    box-shadow: var(--shadow);
    padding: 18px 18px 16px;
    position: relative;
    overflow: hidden;
    transition: transform .26s ease, border-color .26s ease, box-shadow .26s ease;
}
.kpi::before {
    content: "";
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 2.5px;
    background: linear-gradient(90deg, var(--primary), var(--accent));
    opacity: .85;
}
.kpi:hover { transform: translateY(-4px); border-color: var(--border-strong); }
.kpi .kpi-label {
    font-size: 12.5px;
    color: var(--text-faint);
    margin-bottom: 10px;
    letter-spacing: .3px;
}
.kpi .kpi-value {
    font-size: 26px;
    font-weight: 700;
    line-height: 1.1;
    font-variant-numeric: tabular-nums;
    letter-spacing: -.5px;
}
.kpi .kpi-unit { font-size: 13px; color: var(--text-dim); margin-left: 3px; font-weight: 500; }
.kpi .kpi-sub {
    margin-top: 9px;
    font-size: 11.5px;
    color: var(--text-faint);
}
.kpi .kpi-value.up { color: var(--up); }
.kpi .kpi-value.down { color: var(--down); }
.kpi .kpi-value.primary { color: var(--primary); }

/* ============ 图表区 ============ */
.chart-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
    margin-bottom: 20px;
}
.chart-box { width: 100%; height: 340px; margin-top: 10px; }
.chart-card.fullscreen {
    position: fixed;
    inset: 0;
    z-index: 9999;
    margin: 0;
    border-radius: 0;
    padding: 26px;
    overflow: auto;
    background: var(--card-solid);
}
.chart-card.fullscreen .chart-box { height: calc(100vh - 170px); }
.chart-card.fullscreen .card-head { position: sticky; top: 0; }

/* 筛选状态条 */
.filter-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    min-height: 30px;
    margin-bottom: 14px;
    font-size: 12.5px;
    color: var(--text-dim);
}
.chip {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 5px 11px;
    border-radius: 999px;
    background: var(--primary-soft);
    border: 1px solid var(--primary);
    color: var(--primary);
    font-size: 12px;
}
.chip button {
    border: 0; background: transparent; cursor: pointer;
    color: inherit; font-size: 13px; line-height: 1; padding: 0;
}
.chip button:hover { opacity: .65; }
.link-btn {
    border: 0; background: transparent; cursor: pointer;
    color: var(--text-faint); font-size: 12px; text-decoration: underline;
}
.link-btn:hover { color: var(--primary); }

/* ============ 表格 ============ */
.toolbar { margin-bottom: 12px; }
.toolbar input {
    width: 340px;
    max-width: 100%;
    padding: 9px 13px;
    border-radius: 10px;
    border: 1px solid var(--border-strong);
    background: var(--card-solid);
    color: var(--text);
    font-size: 13px;
    outline: none;
    transition: border-color .2s ease, box-shadow .2s ease;
}
.toolbar input:focus { border-color: var(--primary); box-shadow: 0 0 0 3px var(--primary-soft); }

.table-scroll {
    max-height: 442px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 12px;
}
.table-scroll::-webkit-scrollbar { width: 9px; height: 9px; }
.table-scroll::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 5px; }
.table-scroll::-webkit-scrollbar-track { background: transparent; }

table.data { width: 100%; border-collapse: collapse; font-size: 13px; }
table.data th {
    text-align: left;
    padding: 10px 11px;
    color: var(--text-faint);
    font-weight: 600;
    font-size: 12px;
    letter-spacing: .3px;
    background: var(--table-head);
    backdrop-filter: blur(8px);
    position: sticky;
    top: 0;
    z-index: 2;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
}
table.data td {
    padding: 10px 11px;
    border-bottom: 1px solid var(--border);
    vertical-align: middle;
}
table.data tbody tr { transition: background .16s ease; }
table.data tbody tr:hover { background: var(--row-hover); }
table.data tbody tr:hover td:first-child { box-shadow: inset 3px 0 0 var(--primary); }
table.data a { color: var(--primary); text-decoration: none; }
table.data a:hover { text-decoration: underline; }
td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
td.price { color: #eab308; font-weight: 650; }
td.score { color: var(--down); font-weight: 650; }
td.rank { color: var(--text-faint); }
td.up { color: var(--up); font-weight: 600; }
td.down { color: var(--down); font-weight: 600; }
td.flat { color: var(--text-faint); }
td.empty { text-align: center; color: var(--text-faint); padding: 26px 0; }
.pill {
    display: inline-block;
    padding: 2px 9px;
    border-radius: 999px;
    background: var(--primary-soft);
    color: var(--primary);
    font-size: 11.5px;
    white-space: nowrap;
}
.rank-badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px; height: 24px;
    border-radius: 7px;
    background: var(--primary-soft);
    color: var(--primary);
    font-size: 12px;
    font-weight: 700;
}
.rank-badge.gold { background: rgba(234, 179, 8, .18); color: #eab308; }
.rank-badge.silver { background: rgba(148, 163, 184, .22); color: #cbd5e1; }
.rank-badge.bronze { background: rgba(217, 119, 6, .18); color: #d97706; }

.hint { margin: 0 0 10px; font-size: 12px; color: var(--text-faint); }
.hint b { color: var(--accent); font-weight: 600; }
.empty { color: var(--text-faint); font-size: 13px; padding: 16px 0; }

footer {
    margin-top: 8px;
    padding: 20px 4px 4px;
    border-top: 1px solid var(--border);
    color: var(--text-faint);
    font-size: 12px;
    line-height: 1.9;
}

/* ============ 进场动画 ============ */
@keyframes fadeUp {
    from { opacity: 0; transform: translateY(16px); }
    to { opacity: 1; transform: translateY(0); }
}
.anim { animation: fadeUp .55s cubic-bezier(.22,.61,.36,1) both; }
.kpi { animation: fadeUp .5s cubic-bezier(.22,.61,.36,1) both; }
.kpi:nth-child(1) { animation-delay: .04s; }
.kpi:nth-child(2) { animation-delay: .08s; }
.kpi:nth-child(3) { animation-delay: .12s; }
.kpi:nth-child(4) { animation-delay: .16s; }
.kpi:nth-child(5) { animation-delay: .20s; }
.kpi:nth-child(6) { animation-delay: .24s; }

#toTop {
    position: fixed;
    right: 26px; bottom: 26px;
    width: 44px; height: 44px;
    border-radius: 50%;
    border: 1px solid var(--border-strong);
    background: var(--card);
    backdrop-filter: blur(12px);
    color: var(--primary);
    font-size: 18px;
    cursor: pointer;
    opacity: 0;
    transform: translateY(12px);
    pointer-events: none;
    transition: all .28s ease;
    z-index: 998;
}
#toTop.show { opacity: 1; transform: translateY(0); pointer-events: auto; }
#toTop:hover { border-color: var(--primary); }

/* ============ 响应式 ============ */
@media (max-width: 1360px) {
    .kpi-row { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 1080px) {
    .chart-grid { grid-template-columns: 1fr; }
    body { padding: 20px 16px 32px; }
}
@media (max-width: 720px) {
    .kpi-row { grid-template-columns: repeat(2, 1fr); }
    .brand h1 { font-size: 19px; }
    .chart-box { height: 280px; }
    .card { padding: 16px 14px; border-radius: 14px; }
}
@media (prefers-reduced-motion: reduce) {
    .anim, .kpi { animation: none; }
}
</style>
</head>
<body>
<div class="wrap">

    <div class="topbar">
        <div class="brand">
            <h1>__SITE__ 商品数据分析<em>看板</em></h1>
            <p class="meta">
                关键词：<b>__KEYWORD__</b> ｜ 最近采集：__LAST_CRAWL__ ｜ 运行批次：__RUN_TOTAL__ 次 ｜ 样本：__TOTAL__ 个商品
            </p>
        </div>
        <div class="top-actions">
            <button class="crawl-btn" id="crawlBtn">
                <span class="spin"></span><span id="crawlText">开始采集</span>
            </button>
            <button class="theme-toggle" id="themeBtn">
                <span class="dot"></span><span id="themeText">切换浅色</span>
            </button>
        </div>
    </div>

    <!-- ============ 采集进度面板（点「开始采集」后出现） ============ -->
    <section class="crawl-panel" id="crawlPanel" style="display:none">
        <div class="crawl-head">
            <span class="live-dot"></span>
            <b id="crawlStage">准备中…</b>
            <span class="crawl-meta" id="crawlMeta"></span>
        </div>
        <pre id="crawlLog"></pre>
    </section>

    <!-- ============ KPI 指标行 ============ -->
    <section class="kpi-row" id="kpiRow">
        <div class="kpi">
            <div class="kpi-label">爬取商品总数</div>
            <div class="kpi-value primary" id="kpiTotal">0<span class="kpi-unit">个</span></div>
            <div class="kpi-sub" id="kpiTotalSub">去重后的独立商品</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">运行次数</div>
            <div class="kpi-value" id="kpiRuns">0<span class="kpi-unit">次</span></div>
            <div class="kpi-sub">每次运行生成一批价格快照</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">市场均价</div>
            <div class="kpi-value" id="kpiAvg">¥0</div>
            <div class="kpi-sub" id="kpiAvgSub">当前筛选范围内的均价</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">最低价格</div>
            <div class="kpi-value down" id="kpiMin">¥0</div>
            <div class="kpi-sub">筛选范围内的最低价</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">最高价格</div>
            <div class="kpi-value up" id="kpiMax">¥0</div>
            <div class="kpi-sub">筛选范围内的最高价</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">覆盖品牌数</div>
            <div class="kpi-value" id="kpiBrands">0<span class="kpi-unit">个</span></div>
            <div class="kpi-sub">标题规则提取出的品牌</div>
        </div>
    </section>

    <!-- ============ 筛选状态条 ============ -->
    <div class="filter-bar" id="filterBar">
        <span id="filterText">未设置筛选 · 点击图表中的品牌或价格区间可联动筛选</span>
        <button class="link-btn" id="clearFilter" style="display:none">清除筛选</button>
    </div>

    <!-- ============ 四张图 ============ -->
    <div class="chart-grid">
        <section class="card chart-card anim" data-chart="hist">
            <div class="card-head">
                <div>
                    <h2>价格区间分布</h2>
                    <p class="desc">点击某个价格区间即可反向筛选全页数据，再次点击取消</p>
                </div>
                <div class="tools">
                    <button data-act="png">导出 PNG</button>
                    <button data-act="full">全屏</button>
                </div>
            </div>
            <div class="chart-box" id="histChart"></div>
        </section>

        <section class="card chart-card anim" data-chart="brand">
            <div class="card-head">
                <div>
                    <h2>品牌均价对比</h2>
                    <p class="desc">默认按均价降序；点击柱体筛选该品牌的全部商品</p>
                </div>
                <div class="tools">
                    <button data-act="sort" data-mode="avg" class="active">按均价</button>
                    <button data-act="sort" data-mode="comment">按热度</button>
                    <button data-act="png">导出 PNG</button>
                    <button data-act="full">全屏</button>
                </div>
            </div>
            <div class="chart-box" id="brandChart"></div>
        </section>

        <section class="card chart-card anim" data-chart="top">
            <div class="card-head">
                <div>
                    <h2>评论数 TOP 10 商品</h2>
                    <p class="desc">前三名高亮显示；苏宁无销量字段，用评论数作为购买热度近似指标</p>
                </div>
                <div class="tools">
                    <button data-act="png">导出 PNG</button>
                    <button data-act="full">全屏</button>
                </div>
            </div>
            <div class="chart-box" id="topChart"></div>
        </section>

        <section class="card chart-card anim" data-chart="scatter">
            <div class="card-head">
                <div>
                    <h2>价格 — 评论数相关性</h2>
                    <p class="desc">按品牌着色；工具箱里的框选可放大局部，右下角为"低价高热度"区域</p>
                </div>
                <div class="tools">
                    <button data-act="png">导出 PNG</button>
                    <button data-act="full">全屏</button>
                </div>
            </div>
            <div class="chart-box" id="scatterChart"></div>
        </section>
    </div>

    <!-- ============ 明细区 ============ -->
    <section class="card anim">
        <div class="card-head">
            <div>
                <h2>商品明细<em id="detailCount"></em></h2>
                <p class="desc">已按 sku_id 去重；表格内滚动查看，可视区域约 10 行</p>
            </div>
        </div>
        <div class="toolbar">
            <input id="filterInput" type="text" placeholder="输入品牌 / 型号 / 店铺 / 标题关键词过滤…">
        </div>
        <div class="table-scroll">
            <table class="data" id="detailTable">
                <thead><tr>
                    <th style="width:52px">#</th><th>商品标题</th><th>品牌</th><th>型号</th>
                    <th>店铺</th><th>价格</th><th>评论数</th><th>性价比分</th>
                </tr></thead>
                <tbody>__DETAIL_ROWS__</tbody>
            </table>
        </div>
    </section>

    <section class="card anim">
        <div class="card-head">
            <div>
                <h2>高性价比 TOP __TOP_N__</h2>
                <p class="desc">评分 = 10000 × log10(评论数 + 10) ÷ 价格，评论数取对数以压平数量级差异</p>
            </div>
        </div>
        <div class="table-scroll">
            <table class="data">
                <thead><tr>
                    <th style="width:52px">排名</th><th>品牌型号</th><th>商品标题</th>
                    <th>价格</th><th>评论数</th><th>性价比分</th>
                </tr></thead>
                <tbody>__TOP_ROWS__</tbody>
            </table>
        </div>
    </section>

    <section class="card anim">
        <div class="card-head">
            <div>
                <h2>价格浮动（上一次运行 vs 本次运行）</h2>
                <p class="desc">每运行一次采集就对比一次，波动幅度大的排前面</p>
            </div>
        </div>
        __RUN_SUMMARY__
        <div class="table-scroll" style="margin-top:14px">
            <table class="data">
                <thead><tr>
                    <th>品牌型号</th><th>上次价格</th><th>本次价格</th><th>涨跌额</th>
                    <th>涨跌幅</th><th>历史最低</th><th>历史最高</th><th>已记录次数</th>
                </tr></thead>
                <tbody>__CHANGE_ROWS__</tbody>
            </table>
        </div>
    </section>

    <footer>
        数据来源：__SITE__ 搜索结果页（关键词「__KEYWORD__」）｜ 爬取时间：__LAST_CRAWL__ ｜ 样本总量：__TOTAL__ 个商品 / __RUN_TOTAL__ 次运行<br>
        技术栈：Python + Playwright（Microsoft Edge）+ BeautifulSoup + SQLite + ECharts（已内联，无外部依赖）<br>
        采集遵守 robots.txt 与网站用户协议，仅用于课程设计教学演示；通过随机间隔与限制页数控制访问频率，不采集任何用户隐私数据。
    </footer>
</div>

<button id="toTop" title="回到顶部">↑</button>

<script>__ECHARTS__</script>
<script>
/* ============================================================
   前端数据与交互逻辑
   PRODUCTS / CHANGE 由 Python 在生成时写入，页面无需任何网络请求
   ============================================================ */
const PRODUCTS = __PRODUCTS__;
const META = __META__;

/* 当前筛选状态：品牌 + 价格区间 */
const state = { brand: null, priceMin: null, priceMax: null };

/* 图表实例表 */
const charts = {};

function themeColors() {
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    return {
        dark: dark,
        text: dark ? '#94a3b8' : '#475569',
        axis: dark ? 'rgba(148,163,184,.35)' : 'rgba(100,116,139,.35)',
        split: dark ? 'rgba(148,163,184,.12)' : 'rgba(100,116,139,.14)',
        primary: dark ? '#3b82f6' : '#1d4ed8',
        accent: dark ? '#22d3ee' : '#0891b2',
        palette: dark
            ? ['#3b82f6', '#22d3ee', '#34d399', '#fbbf24', '#f472b6', '#a78bfa', '#fb923c', '#38bdf8']
            : ['#1d4ed8', '#0891b2', '#059669', '#ca8a04', '#db2777', '#7c3aed', '#ea580c', '#0284c7'],
        tooltipBg: dark ? 'rgba(17,23,37,.96)' : 'rgba(255,255,255,.98)',
        tooltipBorder: dark ? 'rgba(148,163,184,.3)' : 'rgba(15,23,42,.12)'
    };
}

/* ---------------- 筛选 ---------------- */
function currentRows() {
    return PRODUCTS.filter(function (p) {
        if (state.brand && p.brand !== state.brand) return false;
        if (state.priceMin !== null && (p.price < state.priceMin || p.price > state.priceMax)) return false;
        return true;
    });
}

function money(v) {
    if (v === null || v === undefined) return '—';
    return '¥' + Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 0 });
}

/* ---------------- KPI 数字滚动动画 ---------------- */
function animateValue(el, target, opts) {
    opts = opts || {};
    var suffix = opts.suffix || '';
    var prefix = opts.prefix || '';
    var decimals = opts.decimals || 0;
    var start = 0;
    var duration = 620;
    var t0 = performance.now();

    function frame(now) {
        var p = Math.min((now - t0) / duration, 1);
        var eased = 1 - Math.pow(1 - p, 3);      // easeOutCubic
        var value = start + (target - start) * eased;
        var text = value.toLocaleString('zh-CN', {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals
        });
        el.innerHTML = prefix + text + (suffix ? '<span class="kpi-unit">' + suffix + '</span>' : '');
        if (p < 1) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
}

function updateKpi(rows) {
    var prices = rows.map(function (r) { return r.price; });
    var total = rows.length;
    var avg = total ? prices.reduce(function (a, b) { return a + b; }, 0) / total : 0;
    var min = total ? Math.min.apply(null, prices) : 0;
    var max = total ? Math.max.apply(null, prices) : 0;
    var brands = new Set(rows.map(function (r) { return r.brand; })).size;

    animateValue(document.getElementById('kpiTotal'), total, { suffix: '个' });
    animateValue(document.getElementById('kpiRuns'), META.run_total, { suffix: '次' });
    animateValue(document.getElementById('kpiAvg'), Math.round(avg), { prefix: '¥' });
    animateValue(document.getElementById('kpiMin'), Math.round(min), { prefix: '¥' });
    animateValue(document.getElementById('kpiMax'), Math.round(max), { prefix: '¥' });
    animateValue(document.getElementById('kpiBrands'), brands, { suffix: '个' });

    document.getElementById('kpiTotalSub').textContent =
        total === PRODUCTS.length ? '去重后的独立商品' : '筛选后 / 全部 ' + PRODUCTS.length + ' 个';
}

/* ---------------- 图表 tooltip 统一样式 ----------------
   confine: true  —— 提示框永远限制在图表可视区域内，不会跑到屏幕外或被裁掉
   max-width + 自动换行 —— 商品标题很长时自动折行，提示框不会被拉得超宽
   宽高受控之后，echarts 会自动判断鼠标左右空间，
   把提示框翻到空间更大的那一侧显示。 */
function tipBase(c) {
    return {
        confine: true,
        backgroundColor: c.tooltipBg,
        borderColor: c.tooltipBorder,
        borderWidth: 1,
        textStyle: { color: c.text, fontSize: 12, lineHeight: 20 },
        extraCssText: 'max-width:340px;white-space:normal;word-break:break-all;' +
                      'border-radius:10px;padding:10px 12px;' +
                      'box-shadow:0 12px 32px rgba(0,0,0,.32);'
    };
}

/* ---------------- 图 1：价格区间直方图 ---------------- */
function buildBuckets(rows) {
    if (!rows.length) return { buckets: [], step: 0, start: 0 };
    var prices = rows.map(function (r) { return r.price; });
    var min = Math.min.apply(null, prices);
    var max = Math.max.apply(null, prices);
    var count = 6;                      // 分 6 档，横轴标签不至于挤在一起
    var step = (max - min) / count;
    if (step <= 0) step = 1000;
    var buckets = [];
    for (var i = 0; i < count; i++) {
        var from = min + step * i;
        var to = i === count - 1 ? max : min + step * (i + 1);
        buckets.push({
            from: from,
            to: to,
            label: money(Math.round(from)) + '~' + money(Math.round(to)),
            count: 0
        });
    }
    return { buckets: buckets, step: step, start: min };
}

function renderHist() {
    var rows = currentRows();
    var built = buildBuckets(rows);
    var buckets = built.buckets;

    rows.forEach(function (r) {
        var idx = built.step > 0 ? Math.floor((r.price - built.start) / built.step) : 0;
        if (idx < 0) idx = 0;
        if (idx >= buckets.length) idx = buckets.length - 1;
        buckets[idx].count += 1;
    });

    var c = themeColors();
    var total = rows.length || 1;

    charts.hist.setOption({
        backgroundColor: 'transparent',
        grid: { left: 52, right: 26, top: 26, bottom: 62 },
        tooltip: Object.assign({
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            formatter: function (params) {
                var p = params[0];
                if (!p) return '';
                return '<b>' + p.name + '</b><br>商品数量：' + p.value +
                    '<br>占比：' + (p.value / total * 100).toFixed(1) + '%';
            }
        }, tipBase(c)),
        xAxis: {
            type: 'category',
            data: buckets.map(function (b) { return b.label; }),
            axisLabel: { color: c.text, fontSize: 10.5, rotate: 32, interval: 0 },
            axisLine: { lineStyle: { color: c.axis } },
            axisTick: { show: false }
        },
        yAxis: {
            type: 'value',
            name: '商品数',
            nameTextStyle: { color: c.text, fontSize: 11 },
            axisLabel: { color: c.text, fontSize: 11 },
            splitLine: { lineStyle: { color: c.split } }
        },
        series: [{
            type: 'bar',
            data: buckets.map(function (b, i) {
                var active = state.priceMin === null ||
                    (Math.abs(state.priceMin - b.from) < 1 && Math.abs(state.priceMax - b.to) < 1);
                return {
                    value: b.count,
                    itemStyle: {
                        borderRadius: [6, 6, 0, 0],
                        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                            { offset: 0, color: active ? c.accent : c.axis },
                            { offset: 1, color: active ? c.primary : 'rgba(100,116,139,.25)' }
                        ]),
                        opacity: state.priceMin === null ? 0.95 : (active ? 1 : 0.22)
                    }
                };
            }),
            barMaxWidth: 46,
            emphasis: { itemStyle: { opacity: 1 } }
        }]
    }, true);

    charts.hist.off('click');
    charts.hist.on('click', function (params) {
        var b = buckets[params.dataIndex];
        if (!b) return;
        // 再次点击同一区间 = 取消筛选（反向筛选）
        if (state.priceMin !== null && Math.abs(state.priceMin - b.from) < 1) {
            state.priceMin = null;
            state.priceMax = null;
        } else {
            state.priceMin = b.from;
            state.priceMax = b.to;
        }
        applyAll();
    });
}

/* ---------------- 图 2：品牌均价（横向柱） ---------------- */
var brandSortMode = 'avg';

function renderBrand() {
    var rows = currentRows();
    var map = {};
    rows.forEach(function (r) {
        var b = map[r.brand] || (map[r.brand] = { brand: r.brand, count: 0, sum: 0, max: 0, comment: 0 });
        b.count += 1;
        b.sum += r.price;
        b.max = Math.max(b.max, r.price);
        b.comment += r.comment;
    });

    var list = Object.values(map).map(function (b) {
        return {
            brand: b.brand, count: b.count,
            avg: b.sum / b.count, max: b.max, comment: b.comment
        };
    });
    list.sort(function (a, b) {
        return brandSortMode === 'avg' ? b.avg - a.avg : b.comment - a.comment;
    });
    list = list.slice(0, 12).reverse();   // 横向柱状图：最大值显示在最上面

    var c = themeColors();

    charts.brand.setOption({
        backgroundColor: 'transparent',
        grid: { left: 88, right: 56, top: 20, bottom: 34 },
        tooltip: Object.assign({
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            formatter: function (params) {
                var d = list[params[0].dataIndex];
                if (!d) return '';
                return '<b>' + d.brand + '</b><br>商品数量：' + d.count +
                    '<br>平均价格：' + money(Math.round(d.avg)) +
                    '<br>最高价格：' + money(d.max) +
                    '<br>评论合计：' + d.comment.toLocaleString('zh-CN');
            }
        }, tipBase(c)),
        xAxis: {
            type: 'value',
            axisLabel: { color: c.text, fontSize: 11, formatter: function (v) { return '¥' + v; } },
            splitLine: { lineStyle: { color: c.split } }
        },
        yAxis: {
            type: 'category',
            data: list.map(function (d) { return d.brand; }),
            axisLabel: { color: c.text, fontSize: 11.5 },
            axisLine: { lineStyle: { color: c.axis } },
            axisTick: { show: false }
        },
        series: [{
            type: 'bar',
            data: list.map(function (d) {
                var selected = state.brand === d.brand;
                var dim = state.brand !== null && !selected;
                return {
                    value: Math.round(brandSortMode === 'avg' ? d.avg : d.comment),
                    itemStyle: {
                        borderRadius: [0, 6, 6, 0],
                        color: new echarts.graphic.LinearGradient(0, 0, 1, 0, [
                            { offset: 0, color: c.primary },
                            { offset: 1, color: c.accent }
                        ]),
                        opacity: dim ? 0.25 : (selected ? 1 : 0.85)
                    }
                };
            }),
            barMaxWidth: 20,
            label: {
                show: true,
                position: 'right',
                color: c.text,
                fontSize: 11,
                formatter: function (p) {
                    return brandSortMode === 'avg' ? money(p.value) : p.value.toLocaleString('zh-CN');
                }
            }
        }]
    }, true);

    charts.brand.off('click');
    charts.brand.on('click', function (params) {
        var d = list[params.dataIndex];
        if (!d) return;
        state.brand = (state.brand === d.brand) ? null : d.brand;
        applyAll();
    });
}

/* ---------------- 图 3：评论数 TOP10 ---------------- */
function renderTop() {
    var rows = currentRows().slice().sort(function (a, b) { return b.comment - a.comment; }).slice(0, 10).reverse();
    var c = themeColors();

    charts.top.setOption({
        backgroundColor: 'transparent',
        grid: { left: 12, right: 96, top: 16, bottom: 30, containLabel: true },
        tooltip: Object.assign({
            trigger: 'item',
            formatter: function (params) {
                var d = rows[params.dataIndex];
                if (!d) return '';
                return '<div style="font-weight:600;margin-bottom:6px">' + d.title + '</div>' +
                    '价格：' + money(d.price) +
                    '<br>评论数：' + d.comment.toLocaleString('zh-CN') +
                    '<br>店铺：' + d.shop +
                    '<br>品牌型号：' + d.name;
            }
        }, tipBase(c)),
        xAxis: {
            type: 'value',
            axisLabel: { color: c.text, fontSize: 11 },
            splitLine: { lineStyle: { color: c.split } }
        },
        yAxis: {
            type: 'category',
            // 用商品标题前 12 个字做纵轴标签：同一系列的不同型号也能区分开
            data: rows.map(function (d) { return (d.model ? d.model + ' ' + d.title.slice(0, 9) : d.title.slice(0, 14)); }),
            axisLabel: { color: c.text, fontSize: 10.5 },
            axisLine: { lineStyle: { color: c.axis } },
            axisTick: { show: false }
        },
        series: [{
            type: 'bar',
            data: rows.map(function (d, i) {
                // rows 是倒序的，倒过来算真实名次
                var rank = rows.length - i;
                var color = rank === 1 ? '#fbbf24' : rank === 2 ? '#cbd5e1' : rank === 3 ? '#d97706' : c.primary;
                return {
                    value: d.comment,
                    itemStyle: {
                        borderRadius: [0, 6, 6, 0],
                        color: color,
                        opacity: rank <= 3 ? 1 : 0.72
                    }
                };
            }),
            barMaxWidth: 18,
            label: {
                show: true,
                position: 'right',
                color: c.text,
                fontSize: 11,
                formatter: function (p) { return Number(p.value).toLocaleString('zh-CN'); }
            }
        }]
    }, true);
}

/* ---------------- 图 4：价格—评论数散点图 ---------------- */
function renderScatter() {
    var rows = currentRows();
    var c = themeColors();

    // 按品牌拆成多个系列，图例点一下就能只看某个品牌
    var byBrand = {};
    rows.forEach(function (r) {
        (byBrand[r.brand] || (byBrand[r.brand] = [])).push([r.price, r.comment, r.name, r.title]);
    });
    var brands = Object.keys(byBrand).sort(function (a, b) {
        return byBrand[b].length - byBrand[a].length;
    }).slice(0, 8);

    var series = brands.map(function (brand, i) {
        return {
            name: brand,
            type: 'scatter',
            symbolSize: 11,
            data: byBrand[brand],
            itemStyle: {
                color: c.palette[i % c.palette.length],
                opacity: 0.82,
                borderColor: 'rgba(255,255,255,.25)',
                borderWidth: 1
            },
            emphasis: { scale: 1.6, itemStyle: { opacity: 1 } }
        };
    });

    charts.scatter.setOption({
        backgroundColor: 'transparent',
        grid: { left: 60, right: 26, top: 46, bottom: 48 },
        legend: {
            top: 6,
            textStyle: { color: c.text, fontSize: 11 },
            itemWidth: 10,
            itemHeight: 10,
            type: 'scroll'
        },
        tooltip: Object.assign({
            trigger: 'item',
            formatter: function (p) {
                var d = p.value || [];
                return '<div style="font-weight:600;margin-bottom:6px">' + (d[2] || '') + '</div>' +
                    (d[3] || '').slice(0, 40) +
                    '<br>价格：' + money(d[0]) +
                    '<br>评论数：' + Number(d[1] || 0).toLocaleString('zh-CN');
            }
        }, tipBase(c)),
        toolbox: {
            right: 6,
            top: 4,
            iconStyle: { borderColor: c.text },
            feature: {
                brush: { type: ['rect', 'clear'], title: { rect: '框选放大', clear: '清除框选' } },
                dataZoom: { yAxisIndex: 'none', title: { zoom: '缩放', back: '还原' } },
                restore: { title: '重置' }
            }
        },
        brush: {
            xAxisIndex: 0,
            brushLink: 'all',
            outOfBrush: { colorAlpha: 0.15 }
        },
        xAxis: {
            type: 'value',
            name: '价格',
            nameLocation: 'middle',
            nameGap: 28,
            nameTextStyle: { color: c.text, fontSize: 11 },
            axisLabel: { color: c.text, fontSize: 11, formatter: function (v) { return '¥' + v; } },
            splitLine: { lineStyle: { color: c.split } },
            axisLine: { lineStyle: { color: c.axis } },
            scale: true
        },
        yAxis: {
            type: 'value',
            name: '评论数',
            nameTextStyle: { color: c.text, fontSize: 11 },
            axisLabel: { color: c.text, fontSize: 11 },
            splitLine: { lineStyle: { color: c.split } },
            axisLine: { lineStyle: { color: c.axis } },
            scale: true
        },
        series: series
    }, true);
}

/* ---------------- 表格与筛选条 ---------------- */
function updateTables(rows) {
    var skus = new Set(rows.map(function (r) { return r.sku; }));
    var keyword = (document.getElementById('filterInput').value || '').trim().toLowerCase();

    var trs = document.querySelectorAll('#detailTable tbody tr');
    var visible = 0;
    trs.forEach(function (tr) {
        var ok = skus.has(tr.getAttribute('data-sku'));
        if (ok && keyword) ok = tr.textContent.toLowerCase().indexOf(keyword) > -1;
        tr.style.display = ok ? '' : 'none';
        if (ok) visible += 1;
    });
    document.getElementById('detailCount').textContent = '（' + visible + ' 条）';

    // 另外两张表也跟着联动
    document.querySelectorAll('.card table.data').forEach(function (table) {
        if (table.id === 'detailTable') return;
        table.querySelectorAll('tbody tr').forEach(function (tr) {
            var sku = tr.getAttribute('data-sku');
            if (!sku) return;
            tr.style.display = skus.has(sku) ? '' : 'none';
        });
    });
}

function updateFilterBar() {
    var bar = document.getElementById('filterText');
    var parts = [];
    if (state.brand) parts.push('品牌：' + state.brand);
    if (state.priceMin !== null) {
        parts.push('价格：' + money(Math.round(state.priceMin)) + ' ~ ' + money(Math.round(state.priceMax)));
    }
    bar.textContent = parts.length ? ('当前筛选 — ' + parts.join('　|　')) : '未设置筛选 · 点击图表中的品牌或价格区间可联动筛选';
    document.getElementById('clearFilter').style.display = parts.length ? '' : 'none';
}

/* ---------------- 统一刷新入口 ---------------- */
function applyAll() {
    var rows = currentRows();
    updateKpi(rows);
    renderHist();
    renderBrand();
    renderTop();
    renderScatter();
    updateTables(rows);
    updateFilterBar();
}

/* ---------------- 主题切换 ---------------- */
function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    document.getElementById('themeText').textContent = theme === 'dark' ? '切换浅色' : '切换深色';
    try { localStorage.setItem('jd_dash_theme', theme); } catch (e) {}
    // 图表颜色跟着换
    renderHist();
    renderBrand();
    renderTop();
    renderScatter();
}

/* ---------------- 初始化 ---------------- */
(function init() {
    var saved = 'dark';
    try { saved = localStorage.getItem('jd_dash_theme') || 'dark'; } catch (e) {}
    document.documentElement.setAttribute('data-theme', saved);
    document.getElementById('themeText').textContent = saved === 'dark' ? '切换浅色' : '切换深色';

    charts.hist = echarts.init(document.getElementById('histChart'));
    charts.brand = echarts.init(document.getElementById('brandChart'));
    charts.top = echarts.init(document.getElementById('topChart'));
    charts.scatter = echarts.init(document.getElementById('scatterChart'));

    // 图表工具：导出 PNG / 全屏 / 排序切换
    document.querySelectorAll('.chart-card').forEach(function (card) {
        var key = card.getAttribute('data-chart');
        card.querySelectorAll('.tools button').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var act = btn.getAttribute('data-act');
                if (act === 'png') {
                    var url = charts[key].getDataURL({
                        pixelRatio: 2,
                        backgroundColor: themeColors().dark ? '#0b1017' : '#ffffff'
                    });
                    var a = document.createElement('a');
                    a.href = url;
                    a.download = key + '_' + Date.now() + '.png';
                    a.click();
                } else if (act === 'full') {
                    card.classList.toggle('fullscreen');
                    setTimeout(function () { charts[key].resize(); }, 120);
                } else if (act === 'sort') {
                    card.querySelectorAll('[data-act="sort"]').forEach(function (b) { b.classList.remove('active'); });
                    btn.classList.add('active');
                    brandSortMode = btn.getAttribute('data-mode');
                    renderBrand();
                }
            });
        });
    });

    document.getElementById('themeBtn').addEventListener('click', function () {
        var now = document.documentElement.getAttribute('data-theme');
        applyTheme(now === 'dark' ? 'light' : 'dark');
    });

    document.getElementById('clearFilter').addEventListener('click', function () {
        state.brand = null;
        state.priceMin = null;
        state.priceMax = null;
        applyAll();
    });

    var input = document.getElementById('filterInput');
    if (input) {
        input.addEventListener('input', function () { updateTables(currentRows()); });
    }

    var toTop = document.getElementById('toTop');
    window.addEventListener('scroll', function () {
        toTop.classList.toggle('show', window.scrollY > 500);
    });
    toTop.addEventListener('click', function () {
        window.scrollTo({ top: 0, behavior: 'smooth' });
    });

    window.addEventListener('resize', function () {
        Object.keys(charts).forEach(function (k) { charts[k].resize(); });
    });
    document.addEventListener('fullscreenchange', function () {
        Object.keys(charts).forEach(function (k) { charts[k].resize(); });
    });

    applyAll();
})();
</script>

<script>
/* ============================================================
   「开始采集」按钮
   ------------------------------------------------------------
   网页本身不能直接启动 Python，所以这里通过本地服务（server.py）转发：
       点击 -> POST /api/crawl -> 后台跑爬虫
       轮询 -> GET  /api/status -> 显示实时日志
       完成 -> 自动 location.reload()，看到最新数据
   如果是双击 HTML 方式打开（file:// 协议），按钮会提示先启动服务。
   ============================================================ */
(function () {
    var btn = document.getElementById('crawlBtn');
    var btnText = document.getElementById('crawlText');
    var panel = document.getElementById('crawlPanel');
    var stageEl = document.getElementById('crawlStage');
    var metaEl = document.getElementById('crawlMeta');
    var logEl = document.getElementById('crawlLog');

    var CRAWL_PAGES = 3;              // 网页触发时默认采几页
    var isFileMode = location.protocol === 'file:';
    var timer = null;
    var polling = false;
    var serverOnline = false;

    /* ---------------- 采集服务地址 ----------------
       页面不一定是 server.py 提供的：
          * 用 PyCharm 预览打开 -> localhost:63342
          * 直接双击打开        -> file: 协议
       这两种情况下 /api/... 都不在当前源上，要显式连到本地服务。
       所以这里准备几个候选地址，逐个试，哪个通用哪个。 */
    var API_CANDIDATES = [];
    if (location.protocol !== 'file:' && location.port === '8000') {
        API_CANDIDATES.push('');                       // 同源优先
    }
    API_CANDIDATES.push('http://127.0.0.1:8000', 'http://localhost:8000');
    var API_BASE = null;

    function api(path, options) {
        var bases = (API_BASE === null) ? API_CANDIDATES : [API_BASE];

        function attempt(index) {
            if (index >= bases.length) {
                return Promise.reject(new Error('offline'));
            }
            return fetch(bases[index] + path, options)
                .then(function (resp) {
                    // 404（比如被 PyCharm 静态服务接走）或 5xx 都当作"这个地址不行"
                    if (!resp.ok && resp.status !== 409) {
                        throw new Error('status ' + resp.status);
                    }
                    return resp.json().then(function (data) {
                        API_BASE = bases[index];       // 记住能用的地址
                        return data;
                    });
                })
                .catch(function () {
                    return attempt(index + 1);
                });
        }
        return attempt(0);
    }

    var HELP_TEXT = '无法连接本地采集服务（server.py）。\n\n' +
        '请按下面三步操作：\n' +
        '1) 在 PyCharm 底部的 Terminal 里执行：python server.py\n' +
        '2) 看控制台输出里的地址（一般 http://127.0.0.1:8000）\n' +
        '3) 用浏览器打开那个地址，再点「开始采集」\n\n' +
        '注意：直接双击 dashboard.html 打开（file:// 开头）是不能采集的，\n' +
        '因为浏览器不允许网页直接启动 Python 程序。';

    if (isFileMode) {
        // 双击打开的页面也能用（靠跨源请求连本地服务），这里只是先提示一下
        btnText.textContent = '开始采集';
    }

    function setBusy(busy) {
        btn.disabled = busy;
        btn.classList.toggle('running', busy);
    }

    /* 连不上服务时，把按钮和面板都改成"明确报错"，不要静默什么都不发生 */
    function showOffline() {
        serverOnline = false;
        setBusy(false);
        btnText.textContent = '服务未连接';
        btn.style.opacity = '0.72';
        panel.style.display = '';
        stageEl.textContent = '本地采集服务未启动';
        metaEl.textContent = '';
        logEl.textContent =
            '请先在项目目录执行：  python server.py\n' +
            '然后打开控制台提示的地址（默认 http://127.0.0.1:8000）再刷新本页。';
    }

    function renderStatus(s) {
        panel.style.display = '';
        stageEl.textContent = s.stage || '准备中…';
        if (s.running) {
            metaEl.textContent = '开始于 ' + (s.started_at || '') + ' · 共 ' + (s.pages || CRAWL_PAGES) + ' 页';
        } else if (s.finished_at) {
            metaEl.textContent = '结束于 ' + s.finished_at;
        }
        var lines = s.logs || [];
        logEl.textContent = lines.slice(-12).join('\n');
        logEl.scrollTop = logEl.scrollHeight;
    }

    function poll() {
        if (polling) return;
        polling = true;
        api('/api/status')
            .then(function (s) {
                polling = false;
                if (s.running) {
                    renderStatus(s);
                    setBusy(true);
                    btnText.textContent = '采集中…';
                    if (!timer) timer = setInterval(poll, 1500);
                    return;
                }
                // 不在跑：如果是本次任务结束，就刷新页面拿新数据
                if (s.finished_at) {
                    renderStatus(s);
                    setBusy(false);
                    if (timer) { clearInterval(timer); timer = null; }
                    if (s.ok === true) {
                        btnText.textContent = '采集完成，正在刷新…';
                        setTimeout(function () { location.reload(); }, 900);
                    } else {
                        btnText.textContent = '采集失败，请看日志';
                    }
                }
            })
            .catch(function () {
                polling = false;
            });
    }

    btn.addEventListener('click', function () {
        if (btn.disabled) return;

        setBusy(true);
        btnText.textContent = '启动中…';
        btn.style.opacity = '1';
        panel.style.display = '';
        stageEl.textContent = '正在连接本地服务…';
        metaEl.textContent = '';
        logEl.textContent = '';

        api('/api/crawl', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pages: CRAWL_PAGES })
        })
            .then(function (res) {
                serverOnline = true;
                if (res && res.ok === false) {
                    stageEl.textContent = res.message || '已有任务在运行';
                }
                poll();
                if (timer) clearInterval(timer);
                timer = setInterval(poll, 1200);
            })
            .catch(function () {
                // 连不上服务：直接说清楚原因，而不是让按钮"没反应"
                showOffline();
                alert(HELP_TEXT);
            });
    });

    // 页面打开时先探一次服务是否在线（file:// 打开也照样探）
    api('/api/status')
        .then(function (s) {
            serverOnline = true;
            if (s.running) {
                renderStatus(s);
                setBusy(true);
                btnText.textContent = '采集中…';
                if (!timer) timer = setInterval(poll, 1500);
            }
        })
        .catch(function () {
            showOffline();
        });
})();
</script>
</body>
</html>
"""


# ============================================================
# 五、生成入口
# ============================================================

def load_echarts():
    """读取内联用的 echarts 本体；文件缺失时给出明确提示"""
    path = os.path.join(config.BASE_DIR, "assets", "echarts.min.js")
    if not os.path.exists(path):
        print("[警告] 没找到 assets/echarts.min.js，图表将无法显示。")
        print("       请运行：python -c \"import report; report.download_echarts()\"")
        return ""
    with open(path, "r", encoding="utf-8") as fp:
        return fp.read()


def download_echarts():
    """下载 echarts 本体到 assets/ 目录（只需执行一次）"""
    import requests
    os.makedirs(os.path.join(config.BASE_DIR, "assets"), exist_ok=True)
    url = "https://assets.pyecharts.org/assets/v6/echarts.min.js"
    print("[下载] " + url)
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    path = os.path.join(config.BASE_DIR, "assets", "echarts.min.js")
    with open(path, "wb") as fp:
        fp.write(resp.content)
    print("[下载] 完成：{}（{} 字节）".format(path, len(resp.content)))


def build_report(keyword=None):
    """
    读数据库 → 组织数据 → 填充模板 → 写出单文件 HTML。
    返回生成的 HTML 路径。
    """
    keyword = keyword or config.KEYWORD
    config.ensure_dirs()
    db.init_db()

    latest_rows = db.fetch_latest_products()
    history = db.fetch_price_history()
    stat = db.fetch_stat()

    products = build_products(latest_rows)
    change_rows, prev_run, cur_run = build_change_rows(history)
    run_summary = build_run_summary(history)

    print("[报告] 商品 {} 个，价格快照 {} 条，运行 {} 次".format(
        len(products), stat["record_total"], stat["run_total"]))

    meta = {
        "run_total": stat["run_total"],
        "last_crawl": stat["last_crawl_time"],
        "total": len(products),
        "keyword": keyword,
        "site": config.SITE_NAME,
        "prev_run": prev_run or "",
        "cur_run": cur_run or "",
    }

    html = PAGE_TEMPLATE
    html = html.replace("__TITLE__", "{}商品数据分析看板 - {}".format(config.SITE_NAME, keyword))
    html = html.replace("__SITE__", esc(config.SITE_NAME))
    html = html.replace("__KEYWORD__", esc(keyword))
    html = html.replace("__LAST_CRAWL__", esc(stat["last_crawl_time"]))
    html = html.replace("__RUN_TOTAL__", str(stat["run_total"]))
    html = html.replace("__TOTAL__", str(len(products)))
    html = html.replace("__TOP_N__", str(config.VALUE_TOP_N))
    html = html.replace("__DETAIL_ROWS__", render_detail_rows(products))
    html = html.replace("__TOP_ROWS__", render_top_rows(products))
    html = html.replace("__RUN_SUMMARY__", render_run_summary(run_summary))
    html = html.replace("__CHANGE_ROWS__", render_change_rows(change_rows))
    html = html.replace("__META__", json.dumps(meta, ensure_ascii=False))
    # 商品数据用 JSON 内联，前端四个图表全部基于它计算，页面不需要任何网络请求
    html = html.replace("__PRODUCTS__", json.dumps(products, ensure_ascii=False))

    print("[报告] 正在内联 echarts（约 1.1MB）……")
    html = html.replace("__ECHARTS__", load_echarts())

    with open(config.DASHBOARD_FILE, "w", encoding="utf-8") as fp:
        fp.write(html)

    print("看板文件：{}".format(config.DASHBOARD_FILE))
    return config.DASHBOARD_FILE


if __name__ == "__main__":
    build_report()
