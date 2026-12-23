"""WeChat H5 screenshot review. Run --demo without a device or network."""
import argparse
from datetime import datetime
from html import escape
import os
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import requests
from openpyxl import Workbook, load_workbook

from verdict import BLOCKED, PROMPT, UNKNOWN, classify

COLUMNS = ("地址", "判断", "模型回答或待核实原因", "本地截图", "耗时（秒）")
SAMPLES = [
    ("product", "结论：正常\n依据：商品详情  选择规格  加入购物车"),
    ("stop", "结论：停止访问\n依据：已停止访问该网页  申请恢复访问"),
    ("warning", "结论：风险提示\n依据：请谨慎访问  继续访问"),
    ("timeout", "结论：正常\n依据：网络异常，加载失败"),
    ("explanation", "没有看到“已停止访问”字样。"),
]


def read_urls(path):
    book = load_workbook(path, read_only=True)
    try:
        rows = book.active.values
        headers = list(next(rows, ()))
        if "地址" not in headers:
            raise ValueError("第一行需要“地址”列")
        col = headers.index("地址")
        urls = []
        for line, row in enumerate(rows, 2):
            if len(row) <= col or row[col] is None:
                continue
            url = str(row[col]).strip()
            parts = urlsplit(url)
            if (parts.scheme not in ("http", "https") or not parts.hostname
                    or parts.username is not None or any(c.isspace() for c in url)):
                raise ValueError(f"第 {line} 行需要单个 HTTP(S) 地址，不能包含登录信息或空白字符")
            urls.append(url)
        if not urls:
            raise ValueError("没有可检测的地址")
        return urls
    finally:
        book.close()


def check_response(response):
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response.json()


def vision(path, base, key):
    # Dify chat API. Do not create a public URL for screenshots.
    headers = {"Authorization": f"Bearer {key}"}
    user = "h5-review"
    with path.open("rb") as image:
        upload = requests.post(
            base + "/files/upload", headers=headers, data={"user": user},
            files={"file": (path.name, image, "image/png")}, timeout=30, allow_redirects=False,
        )
    file_id = check_response(upload)["id"]
    payload = {
        "user": user, "inputs": {}, "query": PROMPT, "response_mode": "blocking",
        "files": [{"type": "image", "transfer_method": "local_file", "upload_file_id": file_id}],
    }
    response = requests.post(
        base + "/chat-messages", headers=headers, json=payload, timeout=90, allow_redirects=False,
    )
    answer = check_response(response).get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("No model answer")
    return answer.strip()


def notify(webhook, number, directory):
    # Send a row reference only. Keep URLs, images and answers in the local report.
    message = f"微信 H5 巡检发现疑似停止访问。请复核本地报告 {directory.name} 第 {number} 项。"
    result = requests.post(webhook, json={"msgtype": "text", "text": {"content": message}},
                           timeout=10, allow_redirects=False)
    if check_response(result).get("errcode") != 0:
        raise RuntimeError("Webhook rejected notification")


def report(directory, rows):
    book = Workbook()
    sheet = book.active
    sheet.append(COLUMNS)
    table = ["<!doctype html><html lang=zh-CN><meta charset=utf-8>",
             "<meta name=viewport content='width=device-width,initial-scale=1'>",
             "<title>微信 H5 巡检</title><style>body{font:16px/1.6 sans-serif;margin:4%;color:#163351}"
             "table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:9px;"
             "border-bottom:1px solid #ccd;overflow-wrap:anywhere;white-space:pre-wrap}"
             "th{background:#edf5ff}</style><h1>微信 H5 巡检</h1>",
             "<p>这是本次截图的初判。请结合原图复核，待核实项不能计入正常。</p>",
             "<table><tr>" + "".join(f"<th>{c}</th>" for c in COLUMNS) + "</tr>"]
    for row in rows:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Never execute strings from the model as formulas.
        cells = [escape(str(v)) for v in row]
        if cells[3]:
            cells[3] = f'<a href="{cells[3]}">查看截图</a>'
        table.append("<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>")
    table.append("</table></html>")
    (directory / "report.html").write_text("\n".join(table), encoding="utf-8")
    book.save(directory / "report.xlsx")


def inspect_page(device, url, path, base, key):
    start = monotonic()
    try:
        device.capture(url, path)
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError("Empty screenshot")
    except Exception as exc:
        return [url, UNKNOWN, f"未确认打开或截图失败（{type(exc).__name__}）", "", round(monotonic()-start, 2)]
    try:
        answer = vision(path, base, key)
        status = classify(answer)
    except Exception as exc:
        answer, status = f"图像服务未返回可用结果（{type(exc).__name__}）", UNKNOWN
    return [url, status, answer, path.name, round(monotonic()-start, 2)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="离线演示，不使用 Appium 或网络")
    mode.add_argument("--live", type=Path, metavar="URL.xlsx", help="将表中地址发给微信文件传输助手并上传网页截图")
    parser.add_argument("--device", help="已授权的 Android 设备序列号")
    parser.add_argument("--notify", action="store_true", help="仅在疑似停止访问时发送钉钉文本提醒")
    args = parser.parse_args()
    directory = Path("reports") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    rows = []
    if args.demo:
        if args.notify:
            parser.error("离线模式不发通知")
        directory.mkdir(parents=True)
        for name, answer in SAMPLES:
            rows.append([f"https://example.org/{name}", classify(answer), answer, "", 0])
        report(directory, rows)
    else:
        from device import WeChatDevice
        base = os.getenv("DIFY_BASE_URL", "").rstrip("/")
        key = os.getenv("DIFY_API_KEY")
        hook = os.getenv("DINGTALK_WEBHOOK", "")
        if not args.device or not base.startswith("https://") or not key:
            parser.error("需提供 --device、HTTPS 的 DIFY_BASE_URL 和 DIFY_API_KEY")
        if args.notify and not hook.startswith("https://"):
            parser.error("开启通知需要 HTTPS 的 DINGTALK_WEBHOOK")
        urls = read_urls(args.live)
        directory.mkdir(parents=True)
        with WeChatDevice(args.device, "http://127.0.0.1:4723") as device:
            for number, url in enumerate(urls, 1):
                row = inspect_page(device, url, directory / f"page-{number:04d}.png", base, key)
                rows.append(row)
                report(directory, rows)
                if args.notify and row[1] == BLOCKED:
                    try:
                        notify(hook, number, directory)
                    except Exception as exc:
                        print(f"第 {number} 项通知失败（{type(exc).__name__}），报告已保存。")
    print(directory / "report.html")


if __name__ == "__main__":
    main()
