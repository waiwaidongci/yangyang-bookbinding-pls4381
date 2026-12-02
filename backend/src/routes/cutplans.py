"""切样单复测对账与版式覆盖规划接口（纯规则计算，不落库）。

该接口把已审批发布模型的 artifact.records 与原始观测、切样单回读文档、
晚到复测台账一起交给 ``src.domain.cutplan`` 纯函数内核，返回完整对账与
重排报告；不访问 PostgreSQL/Redis，便于值班席在不启动后台作业时复算。
"""

from typing import Any

from fastapi import APIRouter, Depends

from src.domain import cutplan
from src.errors import Problem
from src.schemas.cutplan import CutReconcileRequest
from src.security import current_user

router = APIRouter(prefix="/cut-reconciliation", tags=["Cut-order reconciliation"])

_POLICY_FIELDS = {
    "lot_valid_ratio", "ratio_num", "ratio_den",
    "gap_error_band_mm", "rebound_error_band_deg",
    "gate_basis", "require_thickness",
}

_CONFLICT_CODES = {"lot_double_cut"}


def _build_policy(overrides: dict[str, Any]) -> cutplan.CutPolicy:
    kwargs = {key: value for key, value in (overrides or {}).items() if key in _POLICY_FIELDS}
    try:
        return cutplan.CutPolicy(**kwargs)
    except cutplan.CutRuleError as exc:
        raise Problem(422, exc.code, exc.message) from None
    except TypeError as exc:
        raise Problem(422, "bad_policy", f"规则参数类型非法: {exc}") from None


@router.get("/rules")
def rules(_user=Depends(current_user)):
    """返回当前切样单对账口径常量，供前端/交接文档同步。"""
    policy = cutplan.CutPolicy()
    return {
        "resource": "cut-reconciliation",
        "lot_valid_ratio": policy.lot_valid_ratio,
        "threshold_fraction": f"{policy.ratio_num}/{policy.ratio_den}",
        "gap_error_band_mm": policy.gap_error_band_mm,
        "rebound_error_band_deg": policy.rebound_error_band_deg,
        "gate_basis": policy.gate_basis,
        "formats": [
            {"cover_format": name, "gap_limit_mm": gap, "rebound_limit_deg": rebound,
             "min_board_mm": thickness}
            for name, gap, rebound, thickness in cutplan.FORMATS
        ],
        "one_cut_per_lot": True,
        "ordering": "merge ledger by (at UTC, seq, original index); equal timestamp uses ledger posting sequence",
        "endpoint": "/api/cut-reconciliation/report",
    }


@router.post("/report")
def report(data: CutReconcileRequest, _user=Depends(current_user)):
    policy = _build_policy(data.policy)
    try:
        result = cutplan.reconcile_shift(
            observations=data.observations,
            model_records=data.model_records,
            cut_order=data.cut_order,
            corrections=data.corrections,
            ledger_events=data.ledger_events,
            policy=policy,
            remaining_slots=data.remaining_slots,
            as_of=data.as_of,
        )
    except cutplan.CutRuleError as exc:
        status = 409 if exc.code in _CONFLICT_CODES else 422
        raise Problem(status, exc.code, exc.message) from None
    return result
