"""切样单复测对账接口的请求结构（语义校验在纯规则内核中完成）。"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CutReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: 原始观测行（含六项量测与两项试装结果），与导入批次同构。
    observations: list[dict[str, Any]] = Field(min_length=1)
    #: 获批 run 的 artifact.records（含 predicted_gap_mm / predicted_rebound_deg /
    #: validation_lot / review 等字段），由发布清单回读得到。
    model_records: list[dict[str, Any]] = Field(min_length=1)
    #: 切样单回读文档：order_no / capacity / basis / items。
    cut_order: dict[str, Any]
    #: 晚到复测台账（可空）。
    corrections: list[dict[str, Any]] = Field(default_factory=list)
    #: 合并台账事件（可空；内核也会把切样单/复测折叠为对账视图）。
    ledger_events: list[dict[str, Any]] = Field(default_factory=list)
    #: 余下名额；缺省取 capacity - 已裁数。
    remaining_slots: int | None = Field(default=None, ge=0, le=500)
    #: 回读时点（ISO）；缺省按全部已入账更正。
    as_of: str | None = None
    #: 规则参数覆盖（lot_valid_ratio / gap_error_band_mm /
    #: rebound_error_band_deg / gate_basis / require_thickness）。
    policy: dict[str, Any] = Field(default_factory=dict)
