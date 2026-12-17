# -*- coding: utf-8 -*-
"""
config.py —— 全局配置

《数据采集》课程设计 · 课题三：电商平台商品比价与监控系统

这个文件只放"可以调的数字和开关"，不写任何业务逻辑。
以后想换关键词、换页数、换等待时间，只改这里，不用动爬虫代码。
"""

import os

# ---------------- 路径相关 ----------------
# BASE_DIR 是当前 config.py 所在的文件夹（也就是项目根目录）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(BASE_DIR, "data")        # SQLite 数据库存放目录
OUTPUT_DIR = os.path.join(BASE_DIR, "output")    # HTML 看板输出目录
LOG_DIR = os.path.join(BASE_DIR, "logs")         # 运行日志目录

DB_PATH = os.path.join(DATA_DIR, "suning_products.db")
DASHBOARD_FILE = os.path.join(OUTPUT_DIR, "dashboard.html")


# ---------------- 采集参数 ----------------
# 目标站点
SITE_NAME = "苏宁易购"

# 搜索页地址模板：{keyword} 放关键词，{page} 放页码（从 1 开始）
# 实测：第一页 https://search.suning.com/笔记本电脑/
#       第二页 https://search.suning.com/笔记本电脑/?cp=2
SEARCH_URL_TEMPLATE = "https://search.suning.com/{keyword}/?cp={page}"

# 搜索关键词，命令行 --keyword 可以覆盖它
KEYWORD = "笔记本电脑"

# 采集前几页（每页 30 个商品）
MAX_PAGE = 3

# 翻页之间的随机等待秒数区间。
# 这是最基础也最有效的"反反爬"手段：像人一样慢一点，别把服务器打疼。
# 搜索有频率限制，别把间隔调得太短。
PAGE_DELAY = (6, 12)

# 页面内部滚动时的随机停顿（秒）
SCROLL_DELAY = (0.6, 1.2)

# 一旦页面提示"访问频繁"/弹验证码，先等这么多秒再重试一次
RISK_WAIT = 120

# 单页最多解析多少个商品（防止某些活动页一下渲染出几百个 li 卡死）
MAX_ITEM_PER_PAGE = 80

# 请求超时（毫秒），Playwright 用的单位是毫秒
PAGE_TIMEOUT = 60000


# ---------------- 浏览器参数 ----------------
# 使用本机已安装的 Microsoft Edge（不用另外下载 Chromium）
EDGE_CHANNEL = "msedge"

# 必须是 False（有头模式）。原因：偶尔会弹滑块验证或广告浮层，
# 有界面才能让人工介入，而且有头浏览器本身更不容易被判定成机器人。
HEADLESS = False

# Playwright 专用的独立浏览器配置目录（相当于一个"爬虫专用 Edge 配置"）。
# 苏宁搜索不需要登录，这个目录主要用来保留浏览历史，让浏览器看起来更"正常"。
EDGE_PROFILE_DIR = os.path.join(BASE_DIR, ".edge_profile")

# 如果你想让程序直接用你平时那个 Edge 的登录状态：
#   1) 把下面改成 True
#   2) 先把 Edge 彻底关掉（任务管理器确认没有 msedge.exe 残留）
#   3) 注意：Playwright 直接操作真实配置目录有概率把配置写坏，不太推荐。
USE_REAL_EDGE_PROFILE = False
REAL_EDGE_PROFILE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data"
)

# 浏览器窗口大小
VIEWPORT_WIDTH = 1440
VIEWPORT_HEIGHT = 900

# 是否隐藏浏览器自动化特征（把 navigator.webdriver 改成 undefined）。
# 实现方式是页面加载前注入一小段 JS，不使用任何命令行参数，
# 所以不会触发新版 Edge 的"不受支持的命令行标志"黄色警告条。
HIDE_AUTOMATION_FLAG = True


# ---------------- 业务分析参数 ----------------
VALUE_TOP_N = 15      # 看板里"高性价比 TOP N"展示多少条
TREND_TOP_N = 8       # 价格走势图最多画几条商品线（太多会看不清）
SHOP_TOP_N = 10       # 店铺均价柱状图展示多少个店铺
# 至少积累几次运行，"价格浮动对比"才有意义（跑 2 次就能对比）
MIN_HISTORY_RUNS = 2


# ---------------- 网页触发采集（server.py） ----------------
# 启动本地服务后，浏览器打开 http://127.0.0.1:8000 就能点「开始采集」按钮
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 8000

# INTERACTIVE = True：命令行运行，遇到登录/验证会停下来等人按回车
# server.py 会自动把它改成 False，变成"等待固定秒数"，
# 否则后台线程读不到键盘输入会一直卡住
INTERACTIVE = True
AUTO_WAIT = 20


def ensure_dirs():
    """创建程序运行需要的目录（已存在则跳过）"""
    for path in (DATA_DIR, OUTPUT_DIR, LOG_DIR):
        os.makedirs(path, exist_ok=True)
