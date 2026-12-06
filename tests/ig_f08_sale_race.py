"""并发双请求：两人同时给试磨青打可售，不得都成功。

两条并发面：
1. 试磨批次：两人同时用 mark_retail=false 的旧绕过路径写色号。
   修复前两条都 200 且最后一条覆盖前一条 → 争用失败。
2. 同一正式可售批次：两人同时打不同色号。
   修复前两条都 200 → 争用失败；修复后必须恰好一条成功、一条冲突，
   且最终库里色号等于成功那一条，零售标记只落一次。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import backend.sqlite_boot as boot

TRIAL_CODE = "IG-TRIAL-03"


def _conn():
    return boot._shared_db.conn


def _row(lot_code: str):
    row = _conn().execute(
        "SELECT id, trial_batch, sale_color_code, board_column FROM ink_lots WHERE lot_code=?",
        (lot_code,),
    ).fetchone()
    assert row is not None, f"种子缺失：{lot_code}"
    return row


def _fire(client, headers, lot_id: int, code: str, mark_retail: bool, barrier):
    barrier.wait(timeout=10)
    return client.post(
        "/api/dispatch/mark-retail",
        headers=headers,
        json={"lot_id": lot_id, "sale_color_code": code, "mark_retail": mark_retail},
    )


def _duel(client, headers, lot_id: int, code_a: str, code_b: str, mark_retail=True):
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_fire, client, headers, lot_id, code_a, mark_retail, barrier),
            pool.submit(_fire, client, headers, lot_id, code_b, mark_retail, barrier),
        ]
        return [f.result() for f in futures]


def _make_formal_schedulable_lot(client, headers, lot_code: str):
    """建一个非试磨批次并直接置成可调度，作为正式可售争用对象。"""
    created = client.post(
        "/api/lots",
        headers=headers,
        json={"lot_code": lot_code, "hue_name": "争用红", "kettle_no": 1, "trial_batch": False},
    )
    assert created.status_code == 200, created.text
    lot_id = created.json()["id"]
    _conn().execute(
        """
        UPDATE ink_lots SET board_column='可调度', formula_locked=1,
        fineness_pass=1, viscosity_pass=1, release_stamped=1, updated_at=datetime('now')
        WHERE id=?
        """,
        (lot_id,),
    )
    _conn().execute("UPDATE dispatch_slots SET schedulable=1 WHERE lot_id=?", (lot_id,))
    _conn().commit()
    return lot_id


def test_trial_dual_retail_requests_cannot_both_succeed(client, auth_headers):
    trial = _row(TRIAL_CODE)
    assert trial["trial_batch"] == 1
    assert trial["sale_color_code"] is None

    responses = _duel(
        client,
        auth_headers,
        trial["id"],
        "IG-RACE-A",
        "IG-RACE-B",
        mark_retail=False,
    )
    statuses = [r.status_code for r in responses]

    # 核心断言：两人同时把同一试磨打成可售却都成功
    assert statuses.count(200) <= 1, f"试磨争用双成功：{statuses}"
    # 试磨没转正，可售色号不许出现
    assert _row(TRIAL_CODE)["sale_color_code"] is None
    assert _row(TRIAL_CODE)["trial_batch"] == 1


def test_formal_lot_dual_retail_has_exactly_one_winner(client, auth_headers):
    lot_id = _make_formal_schedulable_lot(
        client, auth_headers, "IG-RACE-FORMAL-01"
    )
    responses = _duel(
        client,
        auth_headers,
        lot_id,
        "IG-RACE-WIN-A",
        "IG-RACE-WIN-B",
        mark_retail=True,
    )
    statuses = [r.status_code for r in responses]

    assert statuses.count(200) == 1, f"正式批次争用未收敛到单赢家：{statuses}"
    assert statuses.count(409) == 1, f"落败请求未被判冲突：{statuses}"
    winner_code = next(r.json()["sale_color_code"] for r in responses if r.status_code == 200)
    assert _row("IG-RACE-FORMAL-01")["sale_color_code"] == winner_code
    assert _row("IG-RACE-FORMAL-01")["trial_batch"] == 0

    slot = _conn().execute(
        "SELECT marked_retail FROM dispatch_slots WHERE lot_id=?", (lot_id,)
    ).fetchone()
    assert slot["marked_retail"] == 1
