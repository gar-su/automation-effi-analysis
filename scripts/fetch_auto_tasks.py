#!/usr/bin/env python3
"""抓取「自动化效率分析」项目的自动化任务全量数据。

- 分页请求 selectMetaAutoTaskList 接口（pageSize=100）
- 每页间隔 0.5s
- 带超时与重试（指数退避）
- 原始响应逐页保存到 data/raw/pages/page_XXX.json
- 全部任务合并保存到 data/raw/auto_tasks_all.json，并输出统计摘要
- 支持断点续传：已下载的页自动跳过
"""

import json
import os
import sys
import time

import requests

BASE_URL = "https://admin.netshort.com/prod-api/batchput/meta/autoTask/selectMetaAutoTaskList"
PAGE_SIZE = 100
SLEEP_SECONDS = 0.5          # 翻页间隔
TIMEOUT = 15                 # 单次请求超时（秒）
MAX_RETRY = 5                # 最大重试次数
RETRY_BACKOFF = 2            # 重试退避基数（秒）

# 令牌可从环境变量 AUTO_TASK_TOKEN 覆盖，便于定期刷新
TOKEN = os.environ.get("AUTO_TASK_TOKEN", "")  # 从环境变量 AUTO_TASK_TOKEN 读取，勿硬编码提交

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7,ja;q=0.6",
    "authorization": f"Bearer {TOKEN}",
    "content-language": "zh_CN",
    "cookie": os.environ.get("AUTO_TASK_COOKIE", ""),
    "priority": "u=1, i",
    "referer": "https://admin.netshort.com/put/autoBatchPut/metaAuto",
    "sec-ch-ua": '"Not=A?Brand";v="99", "Google Chrome";v="151", "Chromium";v="151"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "timezone": "0",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36",
}

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES_DIR = os.path.join(BASE_DIR, "data", "raw", "pages")
ALL_JSON = os.path.join(BASE_DIR, "data", "raw", "auto_tasks_all.json")
SUMMARY_JSON = os.path.join(BASE_DIR, "data", "raw", "_fetch_summary.json")


def fetch_page(session: requests.Session, page: int) -> dict:
    """请求单页数据，失败时按指数退避重试。"""
    params = {"page": page, "pageSize": PAGE_SIZE}
    last_err = None
    for attempt in range(1, MAX_RETRY + 1):
        try:
            resp = session.get(BASE_URL, params=params, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") != 200:
                raise RuntimeError(f"接口返回 code={data.get('code')}: {data.get('message')}")
            return data
        except Exception as e:
            last_err = e
            if attempt < MAX_RETRY:
                sleep_s = RETRY_BACKOFF ** (attempt - 1)
                print(f"  第{page}页第{attempt}次请求失败: {e}，{sleep_s}s 后重试...", file=sys.stderr)
                time.sleep(sleep_s)
    raise RuntimeError(f"第{page}页请求多次重试仍失败: {last_err}")


def main() -> int:
    os.makedirs(PAGES_DIR, exist_ok=True)
    session = requests.Session()

    # 先取第 1 页确定总数与总页数
    print("获取第 1 页以确定总数...")
    first = fetch_page(session, 1)
    total = int(first["data"]["total"])
    total_pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    print(f"任务总数: {total}，共 {total_pages} 页（pageSize={PAGE_SIZE}）")

    all_items: list[dict] = []
    fetched = 0
    skipped = 0

    for page in range(1, total_pages + 1):
        page_file = os.path.join(PAGES_DIR, f"page_{page:03d}.json")
        if os.path.exists(page_file):
            # 断点续传：已存在的页直接复用
            with open(page_file, encoding="utf-8") as f:
                data = json.load(f)
            skipped += 1
        else:
            data = fetch_page(session, page)
            with open(page_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            fetched += 1
            time.sleep(SLEEP_SECONDS)  # 仅在真正发请求后 sleep

        items = data["data"].get("list") or []
        all_items.extend(items)

        if page == 1 or page % 10 == 0 or page == total_pages:
            print(f"  进度: {page}/{total_pages} 页，累计 {len(all_items)} 条")

    # 按 id 去重（分页边界理论上有重叠可能）
    seen: dict[str, dict] = {}
    for item in all_items:
        seen[str(item["id"])] = item
    deduped = list(seen.values())
    if len(deduped) != len(all_items):
        print(f"  去重: {len(all_items)} -> {len(deduped)} 条")

    # 合并保存
    with open(ALL_JSON, "w", encoding="utf-8") as f:
        json.dump(deduped, f, ensure_ascii=False, indent=2)

    # 统计摘要
    status_counter: dict[str, int] = {}
    for item in deduped:
        status_counter[item.get("status", "?")] = status_counter.get(item.get("status", "?"), 0) + 1

    summary = {
        "source": BASE_URL,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": total,
        "pages": total_pages,
        "page_size": PAGE_SIZE,
        "pages_fetched_this_run": fetched,
        "pages_skipped": skipped,
        "records": len(deduped),
        "status_distribution": status_counter,
    }
    with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n完成！")
    print(f"  原始分页: {PAGES_DIR}（{total_pages} 个文件）")
    print(f"  合并数据: {ALL_JSON}（{len(deduped)} 条）")
    print(f"  摘要:     {SUMMARY_JSON}")
    print(f"  状态分布: {status_counter}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
