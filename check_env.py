# -*- coding: utf-8 -*-
"""
check_env.py —— 环境自检脚本（建议每次开跑前先运行）

作用：
    打开 Edge 访问一次苏宁搜索页，检查三件事：
        1. 浏览器能不能正常启动（Playwright + Edge 是否配对成功）
        2. 搜索页能不能打开、有没有被限流
        3. 解析规则还对不对（关键词、价格、评价数、店铺名四个字段能不能取到）

为什么不需要登录：
    苏宁易购的搜索结果页**不登录也能看**，所以本项目不需要登录步骤，
    也就避免了京东那种"新设备登录立刻被风控"的问题。

用法：
    python check_env.py
"""

import config
import crawler_playwright as crawler


def main():
    print("=" * 64)
    print("环境自检：{} · 关键词【{}】".format(config.SITE_NAME, config.KEYWORD))
    print("=" * 64)

    url = crawler.build_search_url(config.KEYWORD, 1)
    print("测试地址：", url)

    with crawler.open_edge() as (context, page):
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)

        block = crawler.detect_block(page)
        if block:
            print("\n[结果] 页面被限制（命中关键词：{}）".format(block))
            print("       建议等 30 分钟以上再试，期间别反复请求。")
            return

        crawler.lazy_load(page)
        items = crawler.parse_page(page, 1)

        print("\n页面标题：", page.title())
        print("解析到商品：{} 条".format(len(items)))

        if not items:
            print("\n[结果] 一条都没解析到，可能是选择器过期了，请检查 parse_page()。")
            return

        print("\n前 3 条预览：")
        for item in items[:3]:
            print("  - 标题：{}".format(item["title"][:40]))
            print("    价格：{:<12} 评价：{:<10} 店铺：{}".format(
                item["price_text"] or "空", item["comment_text"] or "空", item["shop"] or "空"))
            print("    链接：{}".format(item["url"]))

        ok_count = sum(1 for i in items if i["price_text"])
        print("\n[结果] 价格解析成功率：{}/{}".format(ok_count, len(items)))
        if ok_count == len(items):
            print("       一切正常，可以开始采集：python main.py")
        elif ok_count > 0:
            print("       大部分能取到，可以跑，个别商品可能缺价（会被清洗步骤剔除）。")
        else:
            print("       价格全空，说明渲染还没完成或页面结构变了。")


if __name__ == "__main__":
    main()
