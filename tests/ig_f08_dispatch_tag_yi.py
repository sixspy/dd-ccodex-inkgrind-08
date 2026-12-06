"""ig_f08 乙路径：研磨看板不得把试磨青显示成可售。

看板读模型必须按身份投影：试磨批次即使库里残留 sale_color_code / marked_retail
（历史误标或影子草案），也只能以试磨身份出现，不能以可售色号出现；同时不得
误伤真正的可售批次（BK-900 仍应显示色号）。

本文件在修复前必须红：lot_board.lot_card 原样回显 sale_color_code 与
dispatch.marked_retail。
"""

from __future__ import annotations

import backend.sqlite_boot as boot

TRIAL_CODE = "IG-TRIAL-03"
RETAIL_CODE = "IG-2400-Z"
DIRTY_SALE_CODE = "IG-SALE-DIRTY"


def _conn():
    return boot._shared_db.conn


def _lot(lot_code: str):
    row = _conn().execute(
        "SELECT id, trial_batch FROM ink_lots WHERE lot_code=?", (lot_code,)
    ).fetchone()
    assert row is not None, f"种子缺失：{lot_code}"
    return row


def _card(client, headers, lot_code: str):
    board = client.get("/api/board", headers=headers).json()
    for column in board["columns"]:
        for card in column["cards"]:
            if card["lot_code"] == lot_code:
                return column["name"], card
    raise AssertionError(f"看板缺少批次 {lot_code}")


def _seed_dirty_shadow():
    """直接写库模拟历史误标/影子草案，绕开调度 API 的修复点。"""
    row = _lot(TRIAL_CODE)
    _conn().execute(
        "UPDATE ink_lots SET sale_color_code=? WHERE id=?",
        (DIRTY_SALE_CODE, row["id"]),
    )
    _conn().execute(
        "UPDATE dispatch_slots SET marked_retail=1, schedulable=1 WHERE lot_id=?",
        (row["id"],),
    )
    _conn().commit()


def test_board_does_not_show_trial_lot_as_sellable(client, auth_headers):
    row = _lot(TRIAL_CODE)
    client.post(
        f"/api/lots/{row['id']}/advance",
        headers=auth_headers,
        json={"target_column": "可调度"},
    )
    _seed_dirty_shadow()

    column, card = _card(client, auth_headers, TRIAL_CODE)
    # 发货栏里可以出现试磨批次，但必须仍能对回试磨标记
    assert column == "可调度"
    assert card["trial_batch"] is True
    # 试磨没转正，可售色号不许出现
    assert card["sale_color_code"] is None
    assert card["dispatch"]["marked_retail"] == 0


def test_board_still_shows_retail_code_for_promoted_lot(client, auth_headers):
    """修复不得一刀切隐藏所有色号：正式可售批次照常显示。"""
    column, card = _card(client, auth_headers, RETAIL_CODE)
    assert card["trial_batch"] is False
    assert card["sale_color_code"] == "BK-900"
    assert column == "可调度"


def test_board_trial_card_keeps_identity_after_lab_pass(client, auth_headers):
    """色样通过章不能替代转正：通过后看板仍以试磨身份显示。"""
    row = _lot(TRIAL_CODE)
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
    _seed_dirty_shadow()

    _column, card = _card(client, auth_headers, TRIAL_CODE)
    assert card["trial_batch"] is True
    assert card["sale_color_code"] is None


def test_priority_cannot_promote_trial_to_sellable(client, auth_headers):
    """调度员把队列优先级顶到最高，也不能让试磨批次变成可售。"""
    row = _lot(TRIAL_CODE)
    client.post(
        f"/api/lots/{row['id']}/advance",
        headers=auth_headers,
        json={"target_column": "可调度"},
    )
    _seed_dirty_shadow()
    priority = client.post(
        "/api/dispatch/priority",
        headers=auth_headers,
        json={"lot_id": row["id"], "priority": 1},
    )
    assert priority.status_code == 200

    item = client.get("/api/dispatch/queue", headers=auth_headers).json()["queue"][0]
    assert item["lot_code"] == TRIAL_CODE
    assert item["priority"] == 1
    assert item["trial_batch"] is True
    assert "试磨" in item["label"]
    assert item["sale_color_code"] is None


def test_login_identity_is_mixer_operator(client, auth_headers):
    """登录页核对：当前会话是研磨员一号本人，不是冒充的调度员令牌。"""
    me = client.get("/api/auth/me", headers=auth_headers).json()
    assert me["username"] == "mixer01"
    assert me["display_name"] == "研磨员一号"
    assert me["role"] == "operator"
