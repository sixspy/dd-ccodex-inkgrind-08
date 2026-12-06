"""ig_f08 甲路径：可售色号与试磨身份合进同一数据库事务。

正确性口径（择一）：甲路径。试磨批次请求打可售时，正式可售行不得增加；
调度队列的色号栏也不得把影子/历史脏色号显示出来。

本文件在修复前必须红：调度队列服务目前允许 mark_retail=false 的请求把
sale_color_code 写进试磨批次，且队列直接回显该色号。
"""

from __future__ import annotations

import backend.sqlite_boot as boot

TRIAL_CODE = "IG-TRIAL-03"


def _conn():
    return boot._shared_db.conn


def _trial_row(lot_code: str = TRIAL_CODE):
    row = _conn().execute(
        "SELECT id, trial_batch, sale_color_code FROM ink_lots WHERE lot_code=?",
        (lot_code,),
    ).fetchone()
    assert row is not None, f"种子缺失：{lot_code}"
    return row


def _formal_sale_code(lot_code: str = TRIAL_CODE):
    return _trial_row(lot_code)["sale_color_code"]


def _trial_identity(lot_code: str = TRIAL_CODE) -> bool:
    return bool(_trial_row(lot_code)["trial_batch"])


def _queue_item(client, headers, lot_code: str = TRIAL_CODE):
    queue = client.get("/api/dispatch/queue", headers=headers).json()["queue"]
    return next((item for item in queue if item["lot_code"] == lot_code), None)


def test_trial_retail_request_does_not_add_formal_sale_row(client, auth_headers):
    """试磨批次请求打可售（含 mark_retail=false 绕过）不得落正式色号。"""
    row = _trial_row()
    assert row["trial_batch"] == 1
    assert row["sale_color_code"] is None

    res = client.post(
        "/api/dispatch/mark-retail",
        headers=auth_headers,
        json={"lot_id": row["id"], "sale_color_code": "IG-SALE-BYPASS", "mark_retail": False},
    )
    assert res.status_code == 422, res.text

    assert _formal_sale_code() is None
    assert _trial_identity() is True
    slot = _conn().execute(
        "SELECT marked_retail FROM dispatch_slots WHERE lot_id=?", (row["id"],)
    ).fetchone()
    assert slot["marked_retail"] == 0


def test_trial_retail_request_with_mark_true_is_rejected(client, auth_headers):
    """正面打可售同样不得给未转正试磨批次增正式可售行。"""
    row = _trial_row()
    res = client.post(
        "/api/dispatch/mark-retail",
        headers=auth_headers,
        json={"lot_id": row["id"], "sale_color_code": "IG-SALE-TRUE", "mark_retail": True},
    )
    assert res.status_code == 422, res.text
    assert _formal_sale_code() is None
    assert _trial_identity() is True


def test_dispatch_queue_hides_sale_code_for_trial_identity(client, auth_headers):
    """影子/历史脏色号不能显示到调度队列；试磨标记仍须对得回来。"""
    row = _trial_row()
    client.post(
        f"/api/lots/{row['id']}/advance",
        headers=auth_headers,
        json={"target_column": "可调度"},
    )

    # 模拟历史误标/影子草案遗留：库里已经有色号与零售标记
    _conn().execute(
        "UPDATE ink_lots SET sale_color_code=? WHERE id=?",
        ("IG-SALE-SHADOW", row["id"]),
    )
    _conn().execute(
        "UPDATE dispatch_slots SET marked_retail=1 WHERE lot_id=?", (row["id"],)
    )
    _conn().commit()

    item = _queue_item(client, auth_headers)
    assert item is not None, "试磨批次应仍可在队列中对回身份"
    assert item["trial_batch"] is True
    assert "试磨" in item["label"]
    assert item["sale_color_code"] is None
    assert item["marked_retail"] is False


def test_trial_identity_survives_lab_approval_and_lock(client, auth_headers):
    """色样通过章 + 配方锁定不等于转正，身份仍是试磨。"""
    row = _trial_row()
    client.post(
        "/api/lab/swatch",
        headers=auth_headers,
        json={
            "lot_id": row["id"],
            "target_l": 52.0,
            "target_a": -18.0,
            "target_b": -8.0,
            "measured_l": 52.0,
            "measured_a": -18.0,
            "measured_b": -8.0,
        },
    )
    client.post(
        "/api/lab/lock-formula",
        headers=auth_headers,
        json={"lot_id": row["id"]},
    )

    assert _trial_identity() is True
    assert _formal_sale_code() is None

    res = client.post(
        "/api/dispatch/mark-retail",
        headers=auth_headers,
        json={"lot_id": row["id"], "sale_color_code": "IG-SALE-AFTER-LAB", "mark_retail": True},
    )
    assert res.status_code == 422, res.text
    assert _formal_sale_code() is None
