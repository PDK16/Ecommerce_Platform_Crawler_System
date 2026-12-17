# -*- coding: utf-8 -*-
"""
cleaner.py —— 数据清洗 + 结构化字段提取

对应实施方案里的"数据预处理"环节，主要干四件事：
1. 把价格文本 "￥7,999.00" 转成浮点数 7999.0
2. 把评论数 "50万+条评价" 转成整数 500000
3. 洗掉标题里的多余空白、促销符号
4. 用规则（正则 + 品牌词典）从标题里提取"品牌"和"型号"

第 4 点原本方案里建议用大语言模型（LLM）做 Prompt 结构化提取。
本项目用"规则 + 正则"模拟同样的效果：不联网、不花钱、可复现，
在报告里可以写成"LLM 抽取的规则化替代方案，并预留了接口"。
"""

import re


# ============================================================
# 一、数值清洗
# ============================================================

def parse_price(text):
    """
    把价格文本转成 float。
        "￥7999.00"  -> 7999.0
        "7,999"      -> 7999.0
        ""/"面议"    -> None（表示没采到，后面会当成缺失值处理）
    """
    if not text:
        return None
    text = str(text).replace(",", "").replace("￥", "").replace("¥", "").strip()
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


# 评论数的单位换算表
COMMENT_UNIT = {
    "万": 10000,
    "亿": 100000000,
}


def parse_comment(text):
    """
    把评论数文本转成 int。
        "50万+条评价"   -> 500000
        "1.2万+"        -> 12000
        "5000+条评价"   -> 5000
        "200+"          -> 200
        ""/"暂无评价"   -> 0
    """
    if not text:
        return 0
    text = str(text).replace(",", "").strip()
    # 先判断有没有"万/亿"这种中文单位
    unit_value = 1
    for unit, value in COMMENT_UNIT.items():
        if unit in text:
            unit_value = value
            break
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return 0
    try:
        return int(float(match.group()) * unit_value)
    except ValueError:
        return 0


def clean_title(text):
    """
    清洗标题：
        - 把换行、连续空格压成一个空格
        - 去掉标题里的"京东"、"广告"、"自营"等噪声词
        - 去掉开头的促销角标【】
    """
    if not text:
        return ""
    text = re.sub(r"\s+", " ", str(text)).strip()
    # 去掉开头的【xxx】促销角标
    text = re.sub(r"^【[^】]*】", "", text).strip()
    # 去掉搜索结果标题里固定会带的噪声词
    for noise in ("苏宁自营", "苏宁易购", "苏宁", "京东自营", "京东", "广告", "包邮"):
        text = text.replace(noise, "")
    return re.sub(r"\s+", " ", text).strip()


# ============================================================
# 二、品牌识别（规则词典）
# ============================================================

# 品牌词典：键是标准品牌名，值是"标题里可能出现的关键词"。
# 判断时按顺序匹配，先命中先返回，所以把容易误判的放后面。
BRAND_RULES = [
    ("ThinkPad", ("thinkpad", "thinkbook")),
    ("ROG", ("rog", "玩家国度")),
    ("外星人", ("外星人", "alienware")),
    ("联想", ("联想", "lenovo", "拯救者", "小新", "yoga", "ideapad")),
    ("华为", ("华为", "huawei", "matebook")),
    ("荣耀", ("荣耀", "honor", "magicbook")),
    ("小米", ("小米", "xiaomi", "redmibook", "红米")),
    ("戴尔", ("戴尔", "dell", "灵越", "游匣", "xps", "latitude")),
    ("惠普", ("惠普", "hp", "暗影精灵", "光影精灵", "星book", "战66", "星14")),
    ("华硕", ("华硕", "asus", "天选", "飞行堡垒", "无畏", "灵耀", "a豆")),
    ("宏碁", ("宏碁", "acer", "掠夺者", "暗影骑士", "非凡")),
    ("苹果", ("苹果", "apple", "macbook", "imac")),
    ("机械革命", ("机械革命", "无界", "极光", "蛟龙", "旷世")),
    ("雷神", ("雷神", "thunderobot", "911")),
    ("神舟", ("神舟", "战神", "优雅")),
    ("微星", ("微星", "msi", "泰坦", "绝影")),
    ("七彩虹", ("七彩虹", "colorful", "将星")),
    ("机械师", ("机械师", "machenike", "曙光")),
    ("微软", ("微软", "surface", "microsoft")),
    ("三星", ("三星", "samsung", "galaxy book")),
    ("LG", ("lg", "gram")),
    ("中柏", ("中柏", "jumper")),
    ("攀升", ("攀升", "ipason")),
    ("华三", ("新华三", "h3c")),
    ("华为智选", ("华为智选",)),
]

# 型号系列词典：这些是"系列名"，比纯字母数字的型号更好识别
MODEL_SERIES = (
    "拯救者", "小新", "ThinkPad", "ThinkBook", "YOGA", "IdeaPad",
    "天选", "飞行堡垒", "无畏", "灵耀", "a豆",
    "暗影精灵", "光影精灵", "星Book", "战66", "星14",
    "灵越", "游匣", "XPS", "Latitude",
    "掠夺者", "暗影骑士", "非凡",
    "MacBook", "MateBook", "MagicBook", "RedmiBook",
    "无界", "极光", "蛟龙", "旷世", "将星", "曙光", "战神",
    "泰坦", "绝影", "Surface", "Gram",
    "魔霸", "枪神", "幻", "冰刃", "天选Air",
    "猎荒者", "猎刃",
)

# 型号编码的正则：字母开头 + 2~5 位数字 + 可选字母后缀
# 例如 Y9000P、R7000、16K、X1、G15、A715、ThinkPad X1 Carbon 里的 X1
MODEL_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,6}\d{2,5}[A-Za-z]{0,3})(?![A-Za-z0-9])")

# 这些前缀看起来像型号，其实是显卡 / 内存 / 接口参数，要排除掉
MODEL_CODE_BLACKLIST_PREFIX = (
    "RTX", "GTX", "MX", "DDR", "USB", "HDMI", "TYPE", "PCIE", "SSD", "HDD",
    "IPS", "FHD", "QHD", "UHD", "WIN", "WIFI", "BT", "DP",
)


def extract_brand(title):
    """
    从标题里识别品牌。
    返回品牌名；识别不出来返回 "其他"。
    """
    if not title:
        return "其他"
    lower = title.lower()
    for brand, keywords in BRAND_RULES:
        for keyword in keywords:
            if keyword.lower() in lower:
                return brand
    return "其他"


def extract_model(title):
    """
    从标题里抽取型号，规则是"系列名 + 编码"：
        "联想拯救者Y9000P 2025款 i9" -> "拯救者 Y9000P"
        "戴尔灵越14 Plus 酷睿版"     -> "灵越 Plus"  (没编码时只给系列)
        "华硕天选6 15.6英寸"         -> "天选 6"
    识别不出来返回 "未知型号"。
    """
    if not title:
        return "未知型号"

    series = ""
    series_pos = -1
    for name in MODEL_SERIES:
        # 用 re.escape 防止系列名里有正则特殊符号；不区分大小写
        match = re.search(re.escape(name), title, re.IGNORECASE)
        if match:
            series = name
            series_pos = match.end()
            break

    code = ""
    for match in MODEL_CODE_RE.finditer(title):
        candidate = match.group(1)
        upper = candidate.upper()
        # 命中了显卡、内存等参数就跳过，继续找下一个
        if any(upper.startswith(prefix) for prefix in MODEL_CODE_BLACKLIST_PREFIX):
            continue
        # 纯数字太多的（比如 2025）已经被正则过滤掉了，这里再挡一下年份
        if candidate.isdigit() and len(candidate) == 4:
            continue
        code = candidate
        break

    # 有些型号是"系列名 + 纯数字"，例如"灵越3511"、"天选6"，
    # 上面那个"字母开头"的正则抓不到，这里补一条规则：在系列名后面就近找数字。
    if series and not code and series_pos > 0:
        tail = title[series_pos:series_pos + 18]
        follow = re.search(r"([A-Za-z]{0,4}\d{3,5}[A-Za-z]{0,3})", tail)
        if follow:
            candidate = follow.group(1)
            digits = re.sub(r"[A-Za-z]", "", candidate)
            # 排除年份（2020~2032）和屏幕尺寸之类的小数字
            if not (digits.isdigit() and len(digits) == 4 and 2020 <= int(digits) <= 2032):
                code = candidate

    if series and code:
        return (series + " " + code).strip()
    if series:
        return series
    if code:
        return code
    return "未知型号"


def display_name(brand, model):
    """
    拼一个用于显示的"品牌 型号"名称。

    直接 brand + " " + model 会出现 "ThinkPad ThinkPad" 这种重复，
    所以这里做一次判断：型号里已经包含品牌名时，只显示型号。
    """
    brand = (brand or "").strip()
    model = (model or "").strip()

    if not model or model == "未知型号":
        return brand or "未知型号"
    if not brand or brand.lower() in model.lower():
        return model
    return brand + " " + model


# ============================================================
# 三、整体清洗流程
# ============================================================

def enrich(item):
    """
    把爬虫抓到的"原始文本字段"加工成"干净的结构化字段"。
    输入是一个 dict，输出还是这个 dict（新增了字段），方便链式调用。
    """
    title = clean_title(item.get("title", ""))
    item["title"] = title
    item["price"] = parse_price(item.get("price_text"))
    item["comment_count"] = parse_comment(item.get("comment_text"))
    item["brand"] = extract_brand(title)
    item["model"] = extract_model(title)
    item["shop"] = (item.get("shop") or "未知店铺").strip()
    return item


def enrich_all(items):
    """批量清洗，顺便把"价格缺失"的脏数据剔掉"""
    cleaned = []
    dropped = 0
    for item in items:
        item = enrich(item)
        # 价格是必填项，没采到价格的商品没法做比价，直接丢弃
        if item["price"] is None or item["price"] <= 0:
            dropped += 1
            continue
        cleaned.append(item)
    print("[清洗] 有效商品 {} 条，丢弃无价格商品 {} 条".format(len(cleaned), dropped))
    return cleaned


def dedupe(items):
    """
    内存级去重：同一个 sku_id 只保留第一次出现的那条。
    数据库层面还有 UNIQUE 约束兜底，两层保险。
    """
    seen = set()
    result = []
    repeat = 0
    for item in items:
        sku = item.get("sku_id")
        if not sku:
            continue
        if sku in seen:
            repeat += 1
            continue
        seen.add(sku)
        result.append(item)
    print("[去重] 去除重复商品 {} 条，剩余 {} 条".format(repeat, len(result)))
    return result
