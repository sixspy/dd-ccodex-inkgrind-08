"""ig_f08 并发双请求脚本：两人同时给试磨青打可售。

用法（先起服务，二选一）：
    uvicorn backend.main:app --port 13511
    python scripts/race_ig_f08_retail_duel.py --base http://127.0.0.1:13511

脚本用两个并发 HTTP 请求命中 /api/dispatch/mark-retail：
  - 第一条走历史绕过参数 mark_retail=false（仍会写色号的那个口子）
  - 第二条走正面 mark_retail=true
验收：两条不得都成功；试磨批次的 sale_color_code 必须仍为空，
      trial_batch 必须仍为 1，且调度队列不显示任何可售色号。

退出码 0 表示争用收敛，1 表示复现了双成功。
可重复运行：会先建一条专用试磨批次再打。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib import error, request

TRIAL_LOT_CODE = "IG-RACE-TRIAL-DUEL"


def _http(method: str, path: str, base: str, token: str | None = None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = request.Request(base.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None)
    except error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload


def login(base: str) -> str:
    status, body = _http(
        "POST", "/api/auth/login", base, body={"username": "mixer01", "password": "mixer01"}
    )
    if status != 200:
        raise SystemExit(f"登录失败：{status} {body}")
    return body["token"]


def find_lot(base: str, token: str, lot_code: str):
    _, body = _http("GET", "/api/lots", base, token)
    return next((lot for lot in body["lots"] if lot["lot_code"] == lot_code), None)


def ensure_trial_lot(base: str, token: str) -> dict:
    lot = find_lot(base, token, TRIAL_LOT_CODE)
    if lot:
        if not lot["trial_batch"]:
            raise SystemExit(f"{TRIAL_LOT_CODE} 已存在但不是试磨批次，拒绝继续")
        return lot
    status, body = _http(
        "POST",
        "/api/lots",
        base,
        token,
        {"lot_code": TRIAL_LOT_CODE, "hue_name": "试磨青", "trial_batch": True, "notes": "race_ig_f08"},
    )
    if status != 200:
        raise SystemExit(f"建试磨批次失败：{status} {body}")
    return body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:13511")
    args = parser.parse_args()
    base = args.base

    token = login(base)
    trial = ensure_trial_lot(base, token)
    lot_id = trial["id"]

    barrier = threading.Barrier(2)

    def fire(code: str, mark_retail: bool):
        barrier.wait(timeout=10)
        return _http(
            "POST",
            "/api/dispatch/mark-retail",
            base,
            token,
            {"lot_id": lot_id, "sale_color_code": code, "mark_retail": mark_retail},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            pool.submit(fire, "IG-RACE-A", False),
            pool.submit(fire, "IG-RACE-B", True),
        ]
        responses = [(f.result()[0], f.result()[1]) for f in results]

    statuses = [status for status, _ in responses]
    ok = [payload for status, payload in responses if status == 200]
    after = find_lot(base, token, TRIAL_LOT_CODE)
    _, queue = _http("GET", "/api/dispatch/queue", base, token)
    queue_item = next(
        (item for item in queue["queue"] if item["lot_code"] == TRIAL_LOT_CODE), None
    )

    print(f"两条并发请求状态：{statuses}")
    print(f"响应体：{[payload for _, payload in responses]}")
    print(f"试磨批次现状：trial_batch={after['trial_batch']} sale_color_code={after['sale_color_code']}")
    print(f"调度队列可见项：{queue_item}")

    failures = []
    if statuses.count(200) > 1:
        failures.append("两条请求都成功：试磨被打成可售")
    if len(ok) > 1:
        failures.append("两个 200 响应")
    if after["sale_color_code"] is not None:
        failures.append("试磨批次出现可售色号")
    if not after["trial_batch"]:
        failures.append("试磨身份丢失")
    if queue_item is not None and queue_item["sale_color_code"] is not None:
        failures.append("调度队列显示试磨批次的色号")

    if failures:
        for line in failures:
            print(f"FAIL: {line}")
        return 1
    print("PASS: 争用收敛到至多一条请求，试磨身份与空色号都还在")
    return 0


if __name__ == "__main__":
    sys.exit(main())
