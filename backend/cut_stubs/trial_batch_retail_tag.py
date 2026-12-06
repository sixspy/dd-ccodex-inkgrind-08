"""试磨批次被调度标成可售色号。"""

from __future__ import annotations

from typing import Any


class TrialRetailError(RuntimeError):
    pass


def assert_trial_not_marked_retail(lot: dict[str, Any], mark_retail: bool) -> None:
    """试磨身份未办理转正前，任何零售标记请求（含清标记）一律拒绝。

    mark_retail=False 曾经被用来绕过检查并写入色号；身份判定不看这个开关，
    只看批次是否仍处于试磨。
    """
    if lot.get("trial_batch"):
        raise TrialRetailError("试磨批次未转正，不得标成可售色号")


def public_sale_code(lot: dict[str, Any]) -> str | None:
    """对外投影的色号：试磨身份不展示任何可售色号（含历史脏数据/影子草案）。"""
    if lot.get("trial_batch"):
        return None
    return lot.get("sale_color_code")


def public_marked_retail(lot: dict[str, Any]) -> bool:
    if lot.get("trial_batch"):
        return False
    return bool(lot.get("marked_retail"))


def dispatch_label(lot: dict[str, Any]) -> str:
    if lot.get("trial_batch"):
        return "试磨·仅内部"
    if lot.get("sale_color_code"):
        return f"可售 {lot['sale_color_code']}"
    return "未赋色号"