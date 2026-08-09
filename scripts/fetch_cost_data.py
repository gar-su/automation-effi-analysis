#!/usr/bin/env python3
"""抓取全部用户的 cost_list 月度数据，用于「自动化 vs 批量」效率对比。

- 遍历 data/raw/users.csv 中的全部 userid（createdBy）
- 每种类型分别请求：
    自动化 (linkCreateTypes=[3])
    批量   (linkCreateTypes=[2])
- 时间范围默认 2026-07-01 ~ 2026-07-31，可用参数覆盖
- 每请求间隔 0.5s，超时 15s，失败最多重试 5 次（指数退避）
- 原始响应保存到 data/raw/cost/{automation|batch}/{userid}.json
- 支持断点续传：已存在的文件跳过
"""

import csv
import json
import os
import sys
import time

import requests

BASE_URL = "https://admin.netshort.com/prod-api/put/dashboard/between/cost_list"
SLEEP_SECONDS = 0.5
TIMEOUT = 15
MAX_RETRY = 5
RETRY_BACKOFF = 2

# 时间范围（可用命令行参数 --start / --end 覆盖）
START_DATE = "2026-07-01"
END_DATE = "2026-07-31"
TODAY = "2026-08-09"

# 类型定义：目录名 -> linkCreateTypes
TYPES = {
    "automation": [3],
    "batch": [2],
}

TOKEN = os.environ.get("AUTO_TASK_TOKEN", "")  # 从环境变量 AUTO_TASK_TOKEN 读取，勿硬编码提交

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7,ja;q=0.6",
    "authorization": f"Bearer {TOKEN}",
    "content-language": "zh_CN",
    "content-type": "application/json;charset=UTF-8",
    "cookie": os.environ.get("AUTO_TASK_COOKIE", ""),
    "origin": "https://admin.netshort.com",
    "priority": "u=1, i",
    "referer": "https://admin.netshort.com/put/statistics/consumption",
    "timezone": "0",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36",
}

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USERS_CSV = os.path.join(BASE_DIR, "data", "raw", "users.csv")
COST_DIR = os.path.join(BASE_DIR, "data", "raw", "cost")
SUMMARY_JSON = os.path.join(COST_DIR, "_cost_summary.json")
OUT_SUBDIR = ""  # 按月分目录时设为如 "2026-06"，保存到 data/raw/cost/2026-06/


def build_body(create_by: str, link_create_types: list[int]) -> dict:
    return {
        "appType": 1,
        "type": 1,
        "today": TODAY,
        "startDate": START_DATE,
        "endDate": END_DATE,
        "createBy": create_by,
        "deptIds": [],
        "linkType": "",
        "videoIds": [],
        "linkIds": [],
        "mediaList": [],
        "language": "",
        "adTimeZoneList": [],
        "channelNos": [],
        "advertiserIds": [],
        "campaignIds": [],
        "weatherNewShortPlay": "",
        "weatherMeetStandard": "",
        "weatherTestLink": "",
        "channelNoFilterType": 1,
        "copyrightTypes": [],
        "shortPlayTypes": [],
        "linkCreateTypes": link_create_types,
        "timeRange": [START_DATE, END_DATE],
        "pageNum": 1,
    }


def fetch_cost(session: requests.Session, create_by: str, link_create_types: list[int]) -> dict:
    """请求 cost_list，失败时按指数退避重试。"""
    body = build_body(create_by, link_create_types)
    last_err = None
    for attempt in range(1, MAX_RETRY + 1):
        try:
            resp = session.post(BASE_URL, json=body, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") not in (None, 200):
                raise RuntimeError(f"接口返回 code={data.get('code')}: {data.get('msg') or data.get('message')}")
            return data
        except Exception as e:
            last_err = e
            if attempt < MAX_RETRY:
                sleep_s = RETRY_BACKOFF ** (attempt - 1)
                print(f"  请求失败: {e}，{sleep_s}s 后重试...", file=sys.stderr)
                time.sleep(sleep_s)
    raise RuntimeError(f"多次重试仍失败: {last_err}")


def main() -> int:
    # 解析命令行参数 --start / --end / --today / --month
    global START_DATE, END_DATE, TODAY, COST_DIR, SUMMARY_JSON, OUT_SUBDIR
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == "--start" and i + 1 < len(argv):
            START_DATE = argv[i + 1]
        elif arg == "--end" and i + 1 < len(argv):
            END_DATE = argv[i + 1]
        elif arg == "--today" and i + 1 < len(argv):
            TODAY = argv[i + 1]
        elif arg == "--month" and i + 1 < len(argv):
            month = argv[i + 1]  # 形如 2026-06，自动推算起止日期并分目录存储
            import calendar
            year, mon = map(int, month.split("-"))
            START_DATE = f"{month}-01"
            END_DATE = f"{month}-{calendar.monthrange(year, mon)[1]:02d}"
            OUT_SUBDIR = month
            COST_DIR = os.path.join(BASE_DIR, "data", "raw", "cost", month)
            SUMMARY_JSON = os.path.join(COST_DIR, "_cost_summary.json")

    # 读取用户列表
    with open(USERS_CSV, encoding="utf-8-sig", newline="") as f:
        users = list(csv.DictReader(f))
    userids = [u["userid"] for u in users if u["userid"]]
    print(f"共 {len(userids)} 个用户，时间范围 {START_DATE} ~ {END_DATE}")

    session = requests.Session()
    fetched = 0
    skipped = 0
    failures = []

    for type_name, link_types in TYPES.items():
        type_dir = os.path.join(COST_DIR, type_name)
        os.makedirs(type_dir, exist_ok=True)
        print(f"\n[{type_name}] linkCreateTypes={link_types}")

        for uid in userids:
            target = os.path.join(type_dir, f"{uid}.json")
            if os.path.exists(target):
                skipped += 1
                continue
            try:
                data = fetch_cost(session, uid, link_types)
                with open(target, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                fetched += 1
                cost = data.get("costTotal")
                print(f"  {uid}  花费={cost}")
            except Exception as e:
                failures.append((type_name, uid, str(e)))
                print(f"  {uid}  失败: {e}", file=sys.stderr)
            time.sleep(SLEEP_SECONDS)

    # 摘要
    summary = {
        "types": {k: v for k, v in TYPES.items()},
        "start_date": START_DATE,
        "end_date": END_DATE,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "users": len(userids),
        "requests_fetched_this_run": fetched,
        "requests_skipped": skipped,
        "expected_files": len(userids) * len(TYPES),
        "failures": failures,
    }
    with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"\n完成！本次新增 {fetched} 个文件，跳过 {skipped} 个，失败 {len(failures)} 个")
    if failures:
        print("失败明细:")
        for t, uid, err in failures:
            print(f"  [{t}] {uid}: {err}")
    print(f"摘要: {SUMMARY_JSON}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
