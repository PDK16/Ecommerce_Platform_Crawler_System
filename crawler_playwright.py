# -*- coding: utf-8 -*-
"""
crawler_playwright.py —— 主线采集：用 Playwright 驱动 Microsoft Edge

为什么必须用它？
    苏宁搜索页的标题、评价数、店铺名在 HTML 源码里就有，
    但**价格是页面加载完之后由 JavaScript 再渲染出来的**，源码里是空的。
    这个结论是本项目实测得出的（见 crawler_requests.py 的对比输出）：
        requests 直连同一页 -> 状态码 200、30 张卡片、标题/评价/店铺都有，价格全空
    所以要拿价格，要么去逆向价格接口，要么就直接开一个真浏览器、等 JS 跑完再读 DOM。
    本项目两条都做了：这里是有头浏览器主线，那边是对比演示。

为什么用"持久化上下文"（launch_persistent_context）？
    普通启动的浏览器每次都是全新的空配置，地址栏、Cookie、历史全没有，
    看起来非常像机器人。持久化上下文会把 Cookie 和历史存到本地目录，
    用起来和正常人打开的浏览器更接近。

对照原方案（课题三写的是京东）：
    京东的搜索风控很严，自动化方式打开几乎必被拦（"访问频繁"/"当前页面异常"）。
    苏宁易购的搜索页无需登录即可访问，也不做那么强的自动化检测，
    所以更适合作为本课程设计的采集对象。
"""

import contextlib
import random
import re
import time
from urllib.parse import quote

from playwright.sync_api import sync_playwright

import config


# ============================================================
# 一、工具函数
# ============================================================

def build_search_url(keyword, page_no):
    """
    拼接苏宁易购搜索页地址。

    实测格式：
        第 1 页  https://search.suning.com/笔记本电脑/
        第 2 页  https://search.suning.com/笔记本电脑/?cp=2
    注意：网上有些教程写的 /page2/ 是错的，那会把 page2 当成关键词的一部分。
    中文关键词必须先用 quote() 转成 %E7%AC%94... 这种编码，否则会 404。
    """
    return config.SEARCH_URL_TEMPLATE.format(
        keyword=quote(keyword),
        page=page_no,
    )


def human_sleep(delay_range):
    """在给定区间里随机睡一会儿，模拟人的操作节奏（固定 sleep 反而像机器人）"""
    seconds = random.uniform(delay_range[0], delay_range[1])
    print("      等待 {:.1f} 秒……".format(seconds))
    time.sleep(seconds)


def get_profile_dir():
    """决定用哪个浏览器配置目录"""
    if config.USE_REAL_EDGE_PROFILE:
        return config.REAL_EDGE_PROFILE_DIR
    return config.EDGE_PROFILE_DIR


def wait_user(prompt_text):
    """
    遇到登录页 / 滑块验证时怎么处理。

    命令行下（python main.py）：停下来等人按回车，人处理完再继续，最稳。
    网页触发时（python server.py）：后台线程没有键盘可读，
        所以改成自动等待一段时间，让"人"在浏览器窗口里手动处理。
    """
    if config.INTERACTIVE:
        input(prompt_text)
    else:
        print(prompt_text)
        print("      （网页模式：自动等待 {} 秒，请在浏览器窗口里手动完成）".format(config.AUTO_WAIT))
        time.sleep(config.AUTO_WAIT)


@contextlib.contextmanager
def open_edge():
    """
    打开一个"带登录态"的 Edge 浏览器，用完自动关闭。

    用 yield 把 (context, page) 交给 with 语句内部使用，
    这样即使中间报错，浏览器也一定会被关掉，不会留下僵尸进程。
    """
    profile_dir = get_profile_dir()
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel=config.EDGE_CHANNEL,          # 用本机安装的 Edge
            headless=config.HEADLESS,             # False = 显示窗口
            # 开启浏览器沙箱。不写这个参数时 Playwright 会默认传 --no-sandbox，
            # Edge 会在窗口顶部弹一条黄色警告条，既难看也不自然，所以显式打开。
            chromium_sandbox=True,
            viewport={"width": config.VIEWPORT_WIDTH, "height": config.VIEWPORT_HEIGHT},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        # 不再传 --disable-blink-features=AutomationControlled。
        # 原因：新版 Edge 会对这个"不受支持的命令行标志"再弹一条黄色警告条
        #       （截图里那条提示就是它造成的，不是京东发的）。
        #       这个参数原本只是为了隐藏 navigator.webdriver，
        #       而下面这行 init_script 已经能直接改掉这个属性，效果一样且无副作用。
        if config.HIDE_AUTOMATION_FLAG:
            context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )

        # 持久化上下文启动时通常已经自带一个空白页，直接复用
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(config.PAGE_TIMEOUT)

        try:
            yield context, page
        finally:
            context.close()


# ============================================================
# 二、反爬检测与人工介入
# ============================================================

def check_need_human(page):
    """
    检查当前页面是不是被"请登录"或"滑块验证"拦住了。

    只要能全自动处理当然最好，但为了不被封号，这里故意选择
    "让人来处理验证" —— 这是课程设计里最稳、也最合规的做法。
    """
    try:
        url = page.url
        body = page.inner_text("body")[:3000]
    except Exception:
        return True

    need_login = "passport.suning.com" in url or "login.suning.com" in url
    need_verify = (
        "请按住滑块" in body
        or "安全验证" in body
        or "拖动滑块" in body
        or "请输入验证码" in body
    )

    if not need_login and not need_verify:
        return False

    print("\n" + "=" * 60)
    if need_login:
        print("检测到【未登录】：页面跳转到了苏宁的登录页。")
        print("可以在弹出的 Edge 窗口里登录一下（苏宁搜索其实不登录也能看）。")
    if need_verify:
        print("检测到【安全验证】：出现了滑块/验证码。")
        print("请在弹出的 Edge 窗口里手动完成验证。")
    print("=" * 60)
    wait_user(">>> 处理完成后，回到这里按【回车】继续……")

    # 人工处理完，等页面稳定一下
    page.wait_for_timeout(2500)
    return True


# ============================================================
# 三、识别"限流页"
# ============================================================

# 被限流 / 被风控 / 弹验证码时，页面里会出现这些提示文字
BLOCK_KEYWORDS = (
    "访问频繁",
    "访问人数过多",
    "无法搜索",
    "当前页面异常",
    "页面异常",
    "请稍后再试",
    "请输入验证码",
    "拖动滑块",
    "安全验证",
)


def detect_block(page):
    """
    判断当前页面是不是被限流 / 弹了验证码。

    正常页面的标题形如"笔记本电脑_笔记本电脑推荐 - 苏宁易购"，并且有商品列表；
    如果连一个商品卡片都没有，就说明这次请求没拿到有效结果。

    返回命中的关键词；没有命中就返回空字符串。
    """
    try:
        body = page.inner_text("body")[:4000]
    except Exception:
        return ""

    for keyword in BLOCK_KEYWORDS:
        if keyword in body:
            return keyword
    return ""


# ============================================================
# 四、让懒加载的内容都出来
# ============================================================

def lazy_load(page):
    """
    苏宁搜索页也是"滚动到哪加载到哪"的。
    这里模拟人往下翻的动作，把价格、评论数、店铺名都触发出来。
    """
    for _ in range(6):
        page.mouse.wheel(0, 1400)
        page.wait_for_timeout(random.randint(600, 1200))

    # 一次性滚到底，等最后一批图片/价格加载完
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(1500)

    # 回到顶部，方便截图和后续操作
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)


# ============================================================
# 四、解析单个页面
# ============================================================

def get_text(card, selector):
    """安全地取一个子元素的文字：找不到就返回空字符串，绝不抛异常"""
    element = card.query_selector(selector)
    if element is None:
        return ""
    try:
        return element.inner_text().strip()
    except Exception:
        return ""


def parse_page(page, page_no):
    """
    解析当前页所有商品卡片。

    苏宁易购搜索结果的页面结构（2026-12 实测）：
        ul.general li               每个商品一个 <li>，id 形如 "0000000000-12452483665"
        .title-selling-point a      标题
        .def-price                  价格，形如 "¥12249.00到手价"
        .info-evaluate a            评价数，形如 "60+评价"
        .store-stock                店铺名，如 "苏宁自营"

    注意：同一个 li 里的 em 标签是隐藏卖点文案（display:none），
    Playwright 的 inner_text() 会自动跳过隐藏元素，所以取到的标题是干净的。
    """
    items = []
    cards = page.query_selector_all("ul.general li")
    print("      找到 {} 个商品卡片".format(len(cards)))

    for card in cards[:config.MAX_ITEM_PER_PAGE]:
        try:
            detail_url = ""
            link = card.query_selector(".title-selling-point a")
            if link is not None:
                detail_url = link.get_attribute("href") or ""
            if detail_url.startswith("//"):
                detail_url = "https:" + detail_url

            # 商品ID：li 的 id 是 "供应商编码-商品编码"，取后半段；
            # 取不到就从详情页链接 /0000000000/12452483665.html 里正则抠。
            sku_id = ""
            raw_id = (card.get_attribute("id") or "").strip()
            if "-" in raw_id:
                sku_id = raw_id.split("-")[-1]
            if not sku_id and detail_url:
                match = re.search(r"/(\d+)\.html", detail_url)
                if match:
                    sku_id = match.group(1)
            if not sku_id:
                continue   # 广告位等非商品卡片，跳过

            item = {
                "sku_id": sku_id,
                "title": get_text(card, ".title-selling-point"),
                "price_text": get_text(card, ".def-price"),
                "comment_text": get_text(card, ".info-evaluate"),
                "shop": get_text(card, ".store-stock"),
                "url": detail_url,
                "page_no": page_no,
            }
            items.append(item)
        except Exception as err:
            # 单个卡片解析失败不影响整页，记一下继续
            print("      [警告] 某个商品解析失败：{}".format(err))

    return items


# ============================================================
# 五、对外主函数
# ============================================================

def crawl(keyword=None, max_page=None):
    """
    采集入口，返回"原始文本"形式的商品列表（还没清洗）。

    页码说明：苏宁第 1 页地址不带参数，第 2 页开始是 ?cp=2、?cp=3……
    所以页码就是 1、2、3，直接顺序递增。
    """
    keyword = keyword or config.KEYWORD
    max_page = max_page or config.MAX_PAGE

    all_items = []
    collected_sku = set()   # 跨页去重：同一商品可能在多页/推荐位重复出现

    print("=" * 60)
    print("开始采集：{}，关键词【{}】，共 {} 页".format(config.SITE_NAME, keyword, max_page))
    print("=" * 60)

    with open_edge() as (context, page):
        # 直接打开搜索结果页，不去首页"热身"：少一次请求，也少一次被风控的机会。
        for index in range(max_page):
            page_no = index + 1
            url = build_search_url(keyword, page_no)

            print("\n[第 {} 页] {}".format(index + 1, url))
            try:
                page.goto(url, wait_until="domcontentloaded")
            except Exception as err:
                print("      页面打开失败：{}".format(err))
                continue

            page.wait_for_timeout(random.randint(2500, 4000))

            # 先确认有没有被限流 / 弹验证码，再谈解析
            block = detect_block(page)
            if block:
                print("      ⚠ 返回了限制页面（命中关键词：{}）".format(block))
                print("      等待 {} 秒后刷新重试一次……".format(config.RISK_WAIT))
                time.sleep(config.RISK_WAIT)
                try:
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(4000)
                except Exception:
                    pass
                if detect_block(page):
                    print("\n[中止] 仍然被限制，说明这个 IP 被临时限流了。")
                    print("       建议关掉浏览器，等 30 分钟到几小时再跑，期间别再反复请求。")
                    print("       已经采集到的 {} 条数据会正常入库。".format(len(all_items)))
                    break

            # 等商品列表真正渲染出来（这一步就是 Playwright 的价值所在）
            try:
                page.wait_for_selector("ul.general li", timeout=25000)
            except Exception:
                print("      ⚠ 没等到商品列表（ul.general li），可能页面改版或仍在加载")

            check_need_human(page)
            lazy_load(page)

            page_items = parse_page(page, page_no)

            # 本页内部 + 跨页去重
            for item in page_items:
                if item["sku_id"] in collected_sku:
                    continue
                collected_sku.add(item["sku_id"])
                all_items.append(item)

            print("      本页累计有效商品 {} 条".format(len(all_items)))

            # 翻页前随机等待，别太快
            if index < max_page - 1:
                human_sleep(config.PAGE_DELAY)

    print("\n[采集完成] 共获取 {} 条商品原始数据".format(len(all_items)))
    return all_items


if __name__ == "__main__":
    # 单独运行本文件可以只测采集、不写数据库
    result = crawl()
    for row in result[:5]:
        print(row)
