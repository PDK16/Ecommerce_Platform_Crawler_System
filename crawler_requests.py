# -*- coding: utf-8 -*-
"""
crawler_requests.py —— 对照组：用 requests + BeautifulSoup 抓同一批数据

这个文件存在的意义（也是报告里最好写的一节）是"技术对比"：

    同样是苏宁易购搜索页，
    requests 只能拿到服务器返回的原始 HTML：
        -> 标题、评价数、店铺名 都能拿到
        -> 价格 是空的
    原因是价格那块由页面上的 JavaScript 在渲染时填进去的，
    而 Playwright 会把页面真的跑一遍，所以能拿到完整数据。

本文件只做统计和打印，不写数据库。
"""

import re

import requests
from bs4 import BeautifulSoup

import config


# 请求头必须伪装成浏览器，否则可能被直接拒绝
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.suning.com/",
    "Connection": "keep-alive",
}


def build_search_url(keyword, page_no=1):
    """和 Playwright 那边保持完全一致的 URL，方便对比"""
    from urllib.parse import quote
    return config.SEARCH_URL_TEMPLATE.format(keyword=quote(keyword), page=page_no)


def fetch_html(keyword, page_no=1):
    """
    用 requests 拿搜索页的 HTML 源码。
    timeout 一定要加：网络抖动时不加超时，程序会直接卡死。
    """
    url = build_search_url(keyword, page_no)
    print("[Requests] GET " + url)
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.text


def parse_items(html):
    """
    用 BeautifulSoup 解析商品列表，字段选择和 Playwright 版完全一致：
        ul.general li            商品卡片
        .title-selling-point     标题
        .def-price               价格
        .info-evaluate           评价数
        .store-stock             店铺名
    """
    soup = BeautifulSoup(html, "lxml")
    items = []

    for card in soup.select("ul.general li"):
        # 商品ID：li 的 id 是"供应商编码-商品编码"
        raw_id = card.get("id", "") or ""
        sku_id = raw_id.split("-")[-1] if "-" in raw_id else ""

        link = card.select_one(".title-selling-point a")
        detail_url = link.get("href", "") if link else ""
        if not sku_id and detail_url:
            match = re.search(r"/(\d+)\.html", detail_url)
            if match:
                sku_id = match.group(1)
        if not sku_id:
            continue

        def text_of(selector):
            element = card.select_one(selector)
            return element.get_text(" ", strip=True) if element else ""

        items.append({
            "sku_id": sku_id,
            "title": text_of(".title-selling-point"),
            "price_text": text_of(".def-price"),
            "comment_text": text_of(".info-evaluate"),
            "shop": text_of(".store-stock"),
        })

    return items


def run_compare(keyword=None, page_no=1):
    """
    跑一次完整对比，把结论打印到控制台（不写数据库，纯教学演示）。
    """
    keyword = keyword or config.KEYWORD
    print("\n" + "=" * 64)
    print("【技术对比】Requests + BeautifulSoup  vs  Playwright")
    print("=" * 64)

    try:
        html = fetch_html(keyword, page_no)
    except Exception as err:
        print("[Requests] 请求失败：{}".format(err))
        return

    print("[Requests] 拿到 HTML 长度：{} 字符".format(len(html)))
    items = parse_items(html)
    print("[Requests] 解析出商品数量：{}".format(len(items)))

    total = len(items)
    if total == 0:
        print("[Requests] 一个商品都没解析到，可能页面结构变了。")
        return

    def empty_count(field):
        return sum(1 for row in items if not row.get(field))

    print("\n" + "-" * 64)
    print("{:<10}{:<12}{:<12}{}".format("字段", "拿到条数", "空值条数", "空值占比"))
    print("-" * 64)
    for field, label in (("title", "标题"), ("price_text", "价格"),
                         ("comment_text", "评价数"), ("shop", "店铺名")):
        empty = empty_count(field)
        print("{:<10}{:<14}{:<14}{:.0%}".format(
            label, total - empty, empty, empty / total))
    print("-" * 64)

    price_empty = empty_count("price_text")
    if price_empty == total:
        print("结论：标题 / 评价数 / 店铺名 都能拿到，但【价格 100% 是空的】。")
        print("      说明价格是页面加载后由 JavaScript 渲染进去的（动态渲染）。")
        print("      -> 这正是本项目主线使用 Playwright 的原因。")
    else:
        print("结论：价格部分能拿到、部分为空，说明页面采用混合渲染。")
        print("      仍然需要浏览器渲染才能保证数据完整，主线继续使用 Playwright。")

    print("\n想进一步研究的话，可以在浏览器 F12 -> Network 里找价格的 XHR 接口，")
    print("然后用 requests 构造参数直接请求那个 JSON（这就是实施方案里的")
    print("『浏览器抓包 -> 构造参数请求 JSON 接口』思路）。")
    print("=" * 64)


if __name__ == "__main__":
    run_compare()
