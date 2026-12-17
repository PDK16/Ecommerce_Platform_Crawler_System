# -*- coding: utf-8 -*-
"""
main.py —— 程序入口（整个项目的"总开关"）

    python main.py                 采集 + 对比演示 + 生成看板（第一次跑用这个）
    python main.py --mode pw       只跑 Playwright 采集
    python main.py --mode req      只跑 Requests 对比（纯教学演示，不写库）
    python main.py --mode report   不采集，用已有数据重新生成看板
    python main.py --pages 2       只采集前 2 页
    python main.py --keyword 游戏本  换一个搜索关键词

日常监控用法：
    每次运行都会生成一个新的"运行批次"，并且立即与上一次运行做价格对比。
    所以：
        跑第 1 次 -> 只有数据，没有对比
        跑第 2 次 -> 价格浮动表立刻出现（上次 vs 本次）
        跑第 N 次 -> 走势图上的点越来越多，涨跌一目了然
    打开 output/dashboard.html 随时查看。
"""

import argparse
import os
import sys
from datetime import datetime

import cleaner
import config
import crawler_playwright
import crawler_requests
import db
import report


# ============================================================
# 日志：把控制台输出同时写一份到 logs 目录
# 这样做的好处是爬虫跑完关掉窗口，事后还能翻日志写课程设计报告。
# ============================================================

class Tee(object):
    """同时往多个流里写的"分流器"（控制台 + 文件）"""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for stream in self.streams:
            stream.write(data)
            stream.flush()

    def flush(self):
        for stream in self.streams:
            stream.flush()


# ============================================================
# 各步骤
# ============================================================

def step_crawl(keyword, pages, run_id):
    """第一步：采集 + 清洗 + 去重 + 入库"""
    raw_items = crawler_playwright.crawl(keyword=keyword, max_page=pages)
    if not raw_items:
        print("\n[结果] 没有采到任何商品，本次不写数据库。")
        return 0

    # 1) 内存去重（同一个商品可能出现在多页或者被推荐两次）
    unique_items = cleaner.dedupe(raw_items)

    # 2) 清洗：价格转数字、评论数换算、提取品牌型号
    clean_items = cleaner.enrich_all(unique_items)

    # 3) 入库（数据库层面还有主键 + 唯一约束再做一次去重）
    new_count, exist_count = db.save_items(clean_items, keyword, run_id)

    print("\n[入库] 新增商品 {} 条，已存在（更新）{} 条".format(new_count, exist_count))
    print("[入库] 本次写入了 {} 条价格快照".format(len(clean_items)))
    return len(clean_items)


def step_compare(keyword):
    """第二步：Requests 对比演示（不写数据库）"""
    try:
        crawler_requests.run_compare(keyword=keyword, page_no=1)
    except Exception as err:
        # 对比演示失败不影响主流程，记一下就好
        print("[对比] 演示未完成：{}".format(err))


def step_report(keyword):
    """第三步：生成 HTML 看板"""
    path = report.build_report(keyword=keyword)
    return path


# ============================================================
# 主流程
# ============================================================

def build_parser():
    parser = argparse.ArgumentParser(description="苏宁易购商品比价与监控系统 —— 数据采集课程设计")
    parser.add_argument("--keyword", default=config.KEYWORD, help="搜索关键词，默认：%(default)s")
    parser.add_argument("--pages", type=int, default=config.MAX_PAGE, help="采集页数，默认：%(default)s")
    parser.add_argument(
        "--mode",
        default="all",
        choices=["all", "pw", "req", "report"],
        help="运行模式：all=采集+对比+报告，pw=只采集，req=只做对比演示，report=只生成报告",
    )
    return parser


def run(args):
    start_time = datetime.now()
    # 本次运行的唯一标识：每次运行生成一个，作为价格快照的分组依据。
    # 这样"每跑一次"就是一批新数据，可以和上一次运行逐商品对比价格变化。
    run_id = start_time.strftime("%Y-%m-%d %H:%M:%S")

    print("=" * 64)
    print("{} 商品比价与监控系统".format(config.SITE_NAME))
    print("关键词：{} ｜ 页数：{} ｜ 模式：{}".format(args.keyword, args.pages, args.mode))
    print("本次运行批次：{}".format(run_id))
    print("=" * 64)

    config.ensure_dirs()
    db.init_db()

    # 1) Requests 对比演示（放在最前面，先在"没被风控"的时候做最轻量的请求）
    if args.mode in ("all", "req"):
        step_compare(args.keyword)

    # 2) Playwright 主线采集
    if args.mode in ("all", "pw"):
        step_crawl(args.keyword, args.pages, run_id)

    # 3) 生成看板
    if args.mode in ("all", "pw", "report"):
        step_report(args.keyword)

    cost = (datetime.now() - start_time).total_seconds()
    print("\n" + "=" * 64)
    print("全部完成，耗时 {:.1f} 秒".format(cost))
    print("看板文件：{}".format(config.DASHBOARD_FILE))
    print("=" * 64)


def main():
    args = build_parser().parse_args()
    config.ensure_dirs()

    # 把控制台输出同时保存成日志文件
    log_name = "run_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".log"
    log_path = os.path.join(config.LOG_DIR, log_name)

    original_stdout = sys.stdout
    with open(log_path, "w", encoding="utf-8") as log_file:
        sys.stdout = Tee(original_stdout, log_file)
        try:
            run(args)
        finally:
            sys.stdout = original_stdout   # 一定要还原，否则后面的 print 全丢进日志

    print("本次运行日志：{}".format(log_path))


if __name__ == "__main__":
    main()
