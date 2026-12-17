# -*- coding: utf-8 -*-
"""
db.py —— SQLite 数据库操作（建表、入库去重、查询统计）

表设计（两张表就够用）：

    product         商品主表
        sku_id 是主键，一个商品只存一行 —— 这是第一层去重。

    price_record    价格快照表（每运行一次记一批）
        UNIQUE(sku_id, run_id) —— 同一个商品在同一次运行里只允许一行。

        为什么用 run_id 而不是日期做唯一键？
        因为需求是"每次运行完就做一次价格对比"。
        如果用日期做唯一键，同一天跑三次只会留下一条记录，就没法对比了。
        run_id 是每次运行开始时生成的时间戳，所以：
            - 同一次运行里重复出现的商品 -> 去重（不重复入库）
            - 不同次运行 -> 各存一批，天然形成价格历史，可以两两对比
"""

import os
import sqlite3
from datetime import datetime

import config


# ---------------- 建表语句 ----------------

CREATE_PRODUCT_SQL = """
CREATE TABLE IF NOT EXISTS product (
    sku_id      TEXT PRIMARY KEY,   -- 商品ID（苏宁详情页 product.suning.com/商家码/商品码.html 里的商品码）
    title       TEXT NOT NULL,      -- 商品标题
    brand       TEXT,               -- 品牌（规则提取）
    model       TEXT,               -- 型号（规则提取）
    shop        TEXT,               -- 店铺名
    url         TEXT,                -- 商品详情页链接
    first_seen  TEXT,               -- 第一次被采到的时间
    last_seen   TEXT                -- 最近一次被采到的时间
);
"""

CREATE_PRICE_SQL = """
CREATE TABLE IF NOT EXISTS price_record (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id        TEXT NOT NULL,
    price         REAL,
    comment_count INTEGER,
    page_no       INTEGER,
    keyword       TEXT,
    run_id        TEXT NOT NULL,    -- 本次运行的唯一标识（本次运行的开始时间）
    crawl_date    TEXT NOT NULL,    -- 采集日期 yyyy-mm-dd，方便按天统计
    crawl_time    TEXT NOT NULL,    -- 采集的具体时刻
    UNIQUE (sku_id, run_id)
);
"""

CREATE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_price_run ON price_record (run_id);
"""


# ---------------- 连接与初始化 ----------------

def get_conn():
    """
    打开数据库连接。
    row_factory 让查询结果可以用 row["字段名"] 的方式取值，比记下标好读。
    """
    config.ensure_dirs()
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate_price_table():
    """
    老版本的唯一键是 (sku_id, crawl_date)，同一天只能存一条快照，
    没法做"每次运行对比"。这里把表结构升级成 (sku_id, run_id)。

    SQLite 不支持直接修改约束，只能"建新表 -> 搬数据 -> 删旧表"。
    已经有数据的话会原样保留（用原来的 crawl_time 当作 run_id）。
    """
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(price_record)")
        columns = [row["name"] for row in cursor.fetchall()]
        if not columns or "run_id" in columns:
            return    # 表不存在（全新库）或已经是新结构，不用迁移

        print("[数据库] 检测到旧版表结构，正在升级为按运行批次记录……")
        cursor.execute("DROP INDEX IF EXISTS idx_price_date")
        cursor.execute("ALTER TABLE price_record RENAME TO price_record_old")
        cursor.execute(CREATE_PRICE_SQL)
        cursor.execute(
            """
            INSERT INTO price_record
                (sku_id, price, comment_count, page_no, keyword, run_id, crawl_date, crawl_time)
            SELECT sku_id, price, comment_count, page_no, keyword,
                   crawl_time, crawl_date, crawl_time
              FROM price_record_old
            """
        )
        cursor.execute("DROP TABLE price_record_old")
        conn.commit()
        print("[数据库] 升级完成，历史数据已保留。")
    finally:
        conn.close()


def init_db():
    """建表（表已存在时会自动跳过，可以放心重复调用）"""
    config.ensure_dirs()
    _migrate_price_table()

    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(CREATE_PRODUCT_SQL)
        cursor.execute(CREATE_PRICE_SQL)
        cursor.execute(CREATE_INDEX_SQL)
        conn.commit()
    finally:
        conn.close()


# ---------------- 写入（含去重） ----------------

def save_items(items, keyword, run_id=None):
    """
    把清洗后的商品数据写入数据库，并完成去重。

    去重规则：
        product 表     按 sku_id 主键去重（已存在就更新标题/店铺/最近出现时间）
        price_record   按 (sku_id, run_id) 唯一约束去重
                       —— 同一次运行里同一个商品只留一条；
                          每次运行是新的一批，所以能积累出价格历史

    返回：(新增商品数, 已存在商品数)
    """
    init_db()

    now = datetime.now()
    run_id = run_id or now.strftime("%Y-%m-%d %H:%M:%S")
    crawl_date = now.strftime("%Y-%m-%d")
    crawl_time = now.strftime("%Y-%m-%d %H:%M:%S")

    new_count = 0
    exist_count = 0

    conn = get_conn()
    try:
        cursor = conn.cursor()
        for item in items:
            sku_id = item.get("sku_id")

            # 查一下这个商品以前有没有见过
            cursor.execute("SELECT 1 FROM product WHERE sku_id = ?", (sku_id,))
            already_exists = cursor.fetchone() is not None

            if already_exists:
                exist_count += 1
                cursor.execute(
                    """
                    UPDATE product
                       SET title = ?, shop = ?, brand = ?, model = ?, last_seen = ?
                     WHERE sku_id = ?
                    """,
                    (
                        item["title"], item["shop"], item["brand"],
                        item["model"], crawl_time, sku_id,
                    ),
                )
            else:
                new_count += 1
                cursor.execute(
                    """
                    INSERT INTO product
                        (sku_id, title, brand, model, shop, url, first_seen, last_seen)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sku_id, item["title"], item["brand"], item["model"],
                        item["shop"], item.get("url", ""), crawl_time, crawl_time,
                    ),
                )

            # 价格快照：同一次运行内重复的商品会被 ON CONFLICT 更新掉，不会重复入库
            cursor.execute(
                """
                INSERT INTO price_record
                    (sku_id, price, comment_count, page_no, keyword, run_id, crawl_date, crawl_time)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (sku_id, run_id) DO UPDATE SET
                    price         = excluded.price,
                    comment_count = excluded.comment_count,
                    page_no       = excluded.page_no,
                    crawl_time    = excluded.crawl_time
                """,
                (
                    sku_id, item["price"], item["comment_count"], item.get("page_no"),
                    keyword, run_id, crawl_date, crawl_time,
                ),
            )

        conn.commit()
    except Exception:
        conn.rollback()   # 出异常就整体回滚，避免半截数据落库
        raise
    finally:
        conn.close()

    return new_count, exist_count


# ---------------- 查询 ----------------

def fetch_runs():
    """
    返回所有运行记录（按时间升序），每项是 (run_id, 商品条数)。
    价格浮动对比、"采集批次"统计都基于它。
    """
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT run_id, COUNT(*) AS cnt, MIN(crawl_time) AS t
              FROM price_record
             GROUP BY run_id
             ORDER BY t ASC
            """
        )
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def fetch_latest_products():
    """
    取"每个商品最近一次被采到"的价格与评论数。

    注意：这里不是只取最后一次运行的数据，而是逐个商品取它自己的最新快照。
    原因是苏宁搜索结果会轮换，某次只采 1 页时能抓到的商品只是一部分；
    如果按"最后一次运行"过滤，看板上的商品会突然大幅减少。
    改成取各自最新快照后，新抓到的商品会更新，没抓到的商品保留上次价格。
    """
    sql = """
    SELECT p.sku_id, p.title, p.brand, p.model, p.shop, p.url,
           r.price, r.comment_count, r.run_id, r.crawl_date, r.page_no
      FROM product p
      JOIN price_record r ON r.id = (
            SELECT r2.id
              FROM price_record r2
             WHERE r2.sku_id = p.sku_id
             ORDER BY r2.run_id DESC, r2.id DESC
             LIMIT 1
      )
     ORDER BY r.price ASC
    """
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(sql)
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def fetch_price_history():
    """
    取所有商品的历史价格记录，按运行时间升序。
    价格走势图、价格浮动表都基于它。
    """
    sql = """
    SELECT r.sku_id, r.price, r.comment_count, r.run_id, r.crawl_date,
           p.title, p.brand, p.model
      FROM price_record r
      JOIN product p ON p.sku_id = r.sku_id
     ORDER BY r.run_id ASC, r.sku_id ASC
    """
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(sql)
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def fetch_stat():
    """一个小的统计查询，用于看板顶部的概览卡片"""
    conn = get_conn()
    try:
        cursor = conn.cursor()
        stat = {}

        cursor.execute("SELECT COUNT(*) AS c FROM product")
        stat["product_total"] = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM price_record")
        stat["record_total"] = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(DISTINCT run_id) AS c FROM price_record")
        stat["run_total"] = cursor.fetchone()["c"]

        cursor.execute("SELECT MAX(crawl_time) AS t FROM price_record")
        row = cursor.fetchone()
        stat["last_crawl_time"] = row["t"] if row["t"] else "—"

        cursor.execute("SELECT MIN(price) AS p FROM price_record")
        stat["min_price"] = cursor.fetchone()["p"]

        cursor.execute("SELECT MAX(price) AS p FROM price_record")
        stat["max_price"] = cursor.fetchone()["p"]

        cursor.execute("SELECT AVG(price) AS p FROM price_record")
        stat["avg_price"] = cursor.fetchone()["p"]

        return stat
    finally:
        conn.close()


if __name__ == "__main__":
    # 直接运行 db.py 可以看看建表和统计是否正常
    config.ensure_dirs()
    init_db()
    print("数据库文件：", config.DB_PATH)
    print("统计信息：", fetch_stat())
    print("运行批次：", fetch_runs())
