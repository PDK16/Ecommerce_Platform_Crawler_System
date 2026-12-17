# -*- coding: utf-8 -*-
"""
server.py —— 本地看板服务（让网页上能直接点「开始采集」）

为什么需要它？
    output/dashboard.html 是一个静态文件，浏览器出于安全限制，
    不允许网页直接去启动 Python 程序。所以要有一个本地小服务：
        网页按钮  ->  POST /api/crawl  ->  后台线程跑爬虫  ->  重新生成看板
        网页轮询  ->  GET  /api/status ->  显示进度，完成后自动刷新

用法：
    python server.py
    然后用浏览器打开  http://127.0.0.1:8000

注意：
    采集时 Playwright 会弹出一个 Edge 窗口，这是正常的，别关它。
    网页只是"遥控器"，真正的抓取仍然由本地 Python 执行。
"""

import json
import os
import socket
import sys
import threading
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import cleaner
import config
import crawler_playwright
import db
import report


# 后台采集的实时状态，网页轮询这个
STATE = {
    "running": False,
    "stage": "空闲",
    "logs": [],
    "ok": None,
    "started_at": None,
    "finished_at": None,
    "pages": config.MAX_PAGE,
    "consumed": False,
}
STATE_LOCK = threading.Lock()


# ============================================================
# 一、把 print 输出同时转给网页
# ============================================================

class Tee:
    """
    把控制台的输出"复制一份"存进 STATE['logs']。
    这样网页上就能看到爬虫的实时日志，而不是干等一个转圈。
    """

    def __init__(self, original):
        self.original = original

    def write(self, text):
        self.original.write(text)
        if not text or not text.strip():
            return
        with STATE_LOCK:
            for line in text.splitlines():
                if line.strip():
                    STATE["logs"].append(line.rstrip())
            # 只保留最近 300 行，避免内存一直涨
            STATE["logs"] = STATE["logs"][-300:]

    def flush(self):
        self.original.flush()


def set_stage(text):
    with STATE_LOCK:
        STATE["stage"] = text
    print("\n[阶段] " + text)


# ============================================================
# 二、后台采集任务
# ============================================================

def crawl_task(pages):
    """在后台线程里跑完整流程：采集 -> 清洗 -> 入库 -> 重新生成看板"""
    original_stdout = sys.stdout
    sys.stdout = Tee(original_stdout)

    with STATE_LOCK:
        STATE["running"] = True
        STATE["ok"] = None
        STATE["logs"] = []
        STATE["started_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        STATE["finished_at"] = None
        STATE["consumed"] = False
        STATE["pages"] = pages

    ok = True
    try:
        set_stage("启动浏览器，准备采集第 1~{} 页".format(pages))

        raw_items = crawler_playwright.crawl(keyword=config.KEYWORD, max_page=pages)

        if not raw_items:
            print("[结果] 没有采到任何商品，本次不写数据库。")
            ok = False
        else:
            set_stage("清洗数据 + 去重入库")
            unique_items = cleaner.dedupe(raw_items)
            clean_items = cleaner.enrich_all(unique_items)
            run_id = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            new_count, exist_count = db.save_items(clean_items, config.KEYWORD, run_id)
            print("[入库] 新增 {} 条，更新 {} 条，本次运行批次 {}".format(
                new_count, exist_count, run_id))

            set_stage("重新生成数据看板")
            report.build_report(keyword=config.KEYWORD)

        set_stage("完成")
        print("[完成] 看板已更新，页面即将自动刷新。")

    except Exception as err:
        ok = False
        print("[错误] 采集过程出现异常：{}".format(err))
        traceback.print_exc()
    finally:
        sys.stdout = original_stdout
        with STATE_LOCK:
            STATE["running"] = False
            STATE["ok"] = ok
            STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def start_crawl(pages):
    """启动后台线程；已经在跑就返回 False"""
    with STATE_LOCK:
        if STATE["running"]:
            return False
    thread = threading.Thread(target=crawl_task, args=(pages,), daemon=True)
    thread.start()
    return True


# ============================================================
# 三、HTTP 服务
# ============================================================

class Handler(BaseHTTPRequestHandler):

    def _cors(self):
        """
        允许跨源访问。
        这样即使页面是用 PyCharm 内置预览（localhost:63342）或者直接双击打开的，
        也能连到本服务来触发采集。
        """
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        """跨源请求的预检（浏览器发 POST 前会先问一次）"""
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _html(self):
        # 看板还没生成过就先建一个
        if not os.path.exists(config.DASHBOARD_FILE):
            print("[服务] 还没生成过看板，先构建一个……")
            report.build_report()
        with open(config.DASHBOARD_FILE, "rb") as fp:
            body = fp.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/status":
            with STATE_LOCK:
                payload = {
                    "running": STATE["running"],
                    "stage": STATE["stage"],
                    "ok": STATE["ok"],
                    "logs": STATE["logs"][-40:],
                    "started_at": STATE["started_at"],
                    "finished_at": STATE["finished_at"],
                    "pages": STATE["pages"],
                    "total": len(STATE["logs"]),
                }
                # "刚结束"只上报一次。
                # 否则页面自动刷新后又会读到 finished_at，导致无限刷新。
                if not STATE["running"] and STATE["finished_at"]:
                    if STATE.get("consumed"):
                        payload["finished_at"] = None
                        payload["ok"] = None
                    else:
                        STATE["consumed"] = True
            self._json(payload)
            return
        if path in ("/", "/index.html", "/dashboard.html"):
            self._html()
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/crawl":
            self._json({"error": "not found"}, 404)
            return

        # 读取请求体里的页数（可选）
        length = int(self.headers.get("Content-Length") or 0)
        pages = config.MAX_PAGE
        if length:
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                pages = int(payload.get("pages") or config.MAX_PAGE)
            except Exception:
                pages = config.MAX_PAGE
        pages = max(1, min(pages, 5))   # 页数做一下保护，别一次请求太多

        if not start_crawl(pages):
            self._json({"ok": False, "message": "已经有采集任务在跑了"}, 409)
            return
        self._json({"ok": True, "message": "已开始采集 {} 页".format(pages), "pages": pages})

    def log_message(self, fmt, *args):
        # 关掉默认的访问日志，控制台只留爬虫自己的输出
        pass


def pick_port(host, port, tries=12):
    """端口被占用时自动往后找一个能用的"""
    for offset in range(tries):
        candidate = port + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    raise OSError("{}~{} 端口都被占用了".format(port, port + tries - 1))


def main():
    # 后台线程读不到键盘，遇到验证页改成"等待固定秒数"
    config.INTERACTIVE = False
    config.ensure_dirs()

    port = pick_port(config.SERVER_HOST, config.SERVER_PORT)
    server = ThreadingHTTPServer((config.SERVER_HOST, port), Handler)

    print("=" * 64)
    print("{} 商品数据看板 · 本地服务已启动".format(config.SITE_NAME))
    print("请在浏览器打开： http://{}:{}".format(config.SERVER_HOST, port))
    print("按 Ctrl+C 停止服务")
    print("=" * 64)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[服务] 已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
