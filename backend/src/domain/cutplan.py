"""切样单复测对账与“版式覆盖最大化”的纯规则内核。

梧岫装订工作室 c18 班次交接的新口径。本模块不依赖数据库、Web 框架或
sklearn：获批模型的预测由 ``src.domain.algorithm.evaluate`` 产出（复核
批准是既有评审流程），本模块只负责把题面规则落成可复算的纯函数。

题面规则到本模块函数的对照：

1. **用获批模型估缝隙和回弹，把留出样块的两项误差成对加回**
   :func:`build_error_pairs` 按 ``id`` 把原始观测与获批记录对齐，误差对
   ``e = 有效实测(含复测更正) - 获批预测``；“成对加回”
   ``corrected = prediction + e`` 恢复出当前有效口径的缝隙/回弹对。
   两项始终作为一个 pair 传递，不拆成两个独立排名。

2. **每个留出批次至少九成误差对让两项同时达标，才算有效试样**
   :func:`evaluate_lot_gates` 对每个留出批次统计双项同时达标的误差对比例，
   用整数精确比较 ``passed * 10 >= ratio_num * n``（默认 9/10；15 块时
   必须 ≥14 块）。默认双项误差带 ``|e_gap| <= 0.70``（沿用获批门槛
   ``holdout_gap_mae_mm <= 0.70`` 的团队缝隙验收带）与
   ``|e_reb| <= 2.0``（合页反弹配对误差带）；也可用
   ``gate_basis="envelope"`` 改按加回值对版式试验包络的双项达标率判定
   （见 :func:`lot_format_envelope_matrix`）。

3. **晚到的复测记录更正误差后，已裁的仍占原版式的名额和纸板批次，
   失格的扣掉有效数**
   :func:`reconcile_cut_order` 把切样单中 ``status="cut"`` 的条目视为
   冻结：版式名额与 ``lot`` 批次占用不随后续更正释放；按更正后的最终
   状态重判每条已裁项是否仍有效，失格项计入 ``disqualified`` 并从
   有效数中扣减，但保留 ``occupied_slot/occupied_lot``。

4. **未裁可换样块和版式，每批限裁一块，用余下名额让有有效试样的版式最多**
   :func:`optimize_remaining` 只在未被已裁项占用的批次中选块，每个批次
   至多一块；用动态规划在“批次→版式”分配上精确最大化
   ``(最终有有效试样的版式数, 新排有效块数, 三项归一化裕度和)``，
   平局按确定性键打破。

5. **复测与裁切并发按入账先后判，按切样单回读开裁依据**
   :func:`merge_ledger` 把复测入账、裁切开裁、切样单回读等事件合并为
   一条按 ``(at, seq)`` 排序的台账；:func:`reconcile_cut_order` 对每条
   裁切回读其开裁时点之前已入账的复测，给出 ``ordering`` 判定与
   开裁依据（``basis``）回读结果。同一时刻以台账序号（入账先后）为准。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from src.domain.handoff import FORMATS as BASE_FORMATS

# --- 常量与规则参数 ---------------------------------------------------------

#: 三种样册版式及其独立试验包络：(版式键, 缝隙上限 mm, 合页反弹上限 deg, 最小板厚 mm)。
FORMATS: tuple[tuple[str, float, float, float], ...] = tuple(BASE_FORMATS)
FORMAT_KEYS: tuple[str, ...] = tuple(item[0] for item in FORMATS)
FORMAT_ENVELOPE: dict[str, tuple[float, float, float]] = {
    name: (gap_limit, rebound_limit, thickness_min)
    for name, gap_limit, rebound_limit, thickness_min in FORMATS
}

#: 题面“至少九成”。
DEFAULT_LOT_VALID_RATIO = 0.90
RATIO_NUM = 9
RATIO_DEN = 10

#: 缝隙配对误差验收带（mm）：与获批交接门槛 0.70 同值的逐对口径。
DEFAULT_GAP_ERROR_BAND_MM = 0.70
#: 合页反弹配对误差验收带（deg）。
DEFAULT_REBOUND_ERROR_BAND_DEG = 2.0

#: 对账结论口径。
GATE_BAND = "error_band"
GATE_ENVELOPE = "envelope"

#: 切样单条目状态。
ITEM_CUT = "cut"
ITEM_PLANNED = "planned"

#: 台账事件类型。
EVENT_RETEST = "retest_posted"
EVENT_CUT_OPENED = "cut_opened"
EVENT_ORDER_READBACK = "order_readback"
EVENT_APPROVAL = "model_approved"
EVENT_REPLAN = "replan_issued"

DECIMALS = 6


class CutRuleError(ValueError):
    """规则违例；``code`` 供 HTTP/脚本层映射为稳定错误码。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class CutPolicy:
    """班次对账参数；全部可在调用处覆盖，默认值即题面口径。"""

    lot_valid_ratio: float = DEFAULT_LOT_VALID_RATIO
    ratio_num: int = RATIO_NUM
    ratio_den: int = RATIO_DEN
    gap_error_band_mm: float = DEFAULT_GAP_ERROR_BAND_MM
    rebound_error_band_deg: float = DEFAULT_REBOUND_ERROR_BAND_DEG
    gate_basis: str = GATE_BAND  # error_band | envelope
    require_thickness: bool = True

    def __post_init__(self) -> None:
        if not (0.0 < self.lot_valid_ratio <= 1.0):
            raise CutRuleError("bad_policy", "批次有效比例必须在 (0, 1] 内")
        if self.ratio_num <= 0 or self.ratio_den <= 0 or self.ratio_num > self.ratio_den:
            raise CutRuleError("bad_policy", "九成阈值分数非法")
        if self.gap_error_band_mm < 0 or self.rebound_error_band_deg < 0:
            raise CutRuleError("bad_policy", "误差带不能为负")
        if self.gate_basis not in (GATE_BAND, GATE_ENVELOPE):
            raise CutRuleError("bad_policy", f"未知批次门槛口径: {self.gate_basis}")


# --- 时间与数值工具 ---------------------------------------------------------

def to_utc(value: datetime | str | None) -> datetime | None:
    """ISO 字符串/朴素 datetime 归一为带时区的 UTC datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError as exc:
            raise CutRuleError("bad_timestamp", f"无法解析时间: {value!r}") from exc
    else:
        raise CutRuleError("bad_timestamp", f"不支持的时间类型: {type(value)!r}")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def iso(value: datetime | str | None) -> str | None:
    moment = to_utc(value)
    return moment.isoformat() if moment else None


def r6(value: float) -> float:
    return round(float(value), DECIMALS)


def _finite(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise CutRuleError("invalid_number", f"{field} 必须是有限数") from exc
    if not _is_finite(number):
        raise CutRuleError("invalid_number", f"{field} 必须是有限数")
    return number


def _is_finite(number: float) -> bool:
    import math

    return math.isfinite(number)


def _coupon_id(record: Mapping[str, Any]) -> str:
    cid = str(record.get("id") or record.get("coupon_id") or "").strip()
    if not cid:
        raise CutRuleError("missing_coupon_id", "存在缺少 id/coupon_id 的样块记录")
    return cid


def _metric_pick(event: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for key in keys:
        if key in event and event[key] is not None:
            return _finite(event[key], key)
    return None


# --- 1. 误差对与成对加回 -----------------------------------------------------

def _correction_fields(event: Mapping[str, Any]) -> dict[str, float]:
    """从一条复测记录中取出它更正的缝隙/回弹值（可只更一项）。"""
    gap = _metric_pick(event, ("corrected_gap_mm", "gap_mm", "prototype_gap_mm", "gap"))
    rebound = _metric_pick(
        event,
        ("corrected_rebound_deg", "rebound_deg", "hinge_rebound_deg", "rebound"),
    )
    fields: dict[str, float] = {}
    if gap is not None:
        if not (0.0 <= gap <= 15.0):
            raise CutRuleError("correction_out_of_range", f"复测缝隙越界: {gap}")
        fields["gap"] = gap
    if rebound is not None:
        if not (0.0 <= rebound <= 50.0):
            raise CutRuleError("correction_out_of_range", f"复测反弹越界: {rebound}")
        fields["rebound"] = rebound
    if not fields:
        raise CutRuleError(
            "empty_correction",
            "复测记录必须至少更正缝隙或回弹中的一项",
            {"ref": event.get("record_id") or event.get("retest_id")},
        )
    return fields


def fold_corrections(
    corrections: Sequence[Mapping[str, Any]] | None,
    *,
    at: datetime | str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """把复测台账按入账先后折叠为 ``coupon_id -> 按序生效的更正事件``。

    每条更正需含 ``coupon_id``（或 ``id``）与至少一项更正后量测；
    ``at`` 给定时只折叠入账时间 ``<= at`` 的记录（任意时点回读）。
    同一时刻的多条记录按显式 ``seq`` 再按原始顺序排序——即台账序号即
    入账先后。
    """
    cutoff = to_utc(at)
    ordered = list(corrections or [])
    indexed = list(enumerate(ordered))

    def sort_key(item: tuple[int, Mapping[str, Any]]):
        index, event = item
        moment = to_utc(event.get("at") or event.get("posted_at") or event.get("ledgered_at"))
        seq = event.get("seq")
        try:
            seq_value = int(seq) if seq is not None else 10**9 + index
        except (TypeError, ValueError):
            seq_value = 10**9 + index
        return (moment or datetime.max.replace(tzinfo=timezone.utc), seq_value, index)

    folded: dict[str, list[dict[str, Any]]] = {}
    for index, event in sorted(indexed, key=sort_key):
        moment = to_utc(event.get("at") or event.get("posted_at") or event.get("ledgered_at"))
        if cutoff is not None and moment is not None and moment > cutoff:
            continue
        cid = _coupon_id(event)
        fields = _correction_fields(event)
        entry = {
            "record_id": str(event.get("record_id") or event.get("retest_id") or f"RET-{index + 1:03d}"),
            "coupon_id": cid,
            "at": iso(moment),
            "seq": event.get("seq"),
            "fields": fields,
            "note": str(event.get("note") or ""),
        }
        folded.setdefault(cid, []).append(entry)
    return folded


def build_error_pairs(
    observations: Sequence[Mapping[str, Any]],
    model_records: Sequence[Mapping[str, Any]],
    corrections: Sequence[Mapping[str, Any]] | None = None,
    *,
    at: datetime | str | None = None,
) -> dict[str, Any]:
    """对齐观测与获批预测，生成成对误差、加回值与当前有效量测。

    返回 ``coupons``（每块一行）与 ``by_lot``（批次聚合视图）。
    ``corrections`` 为晚到复测台账；``at`` 用于回读某一时点的更正状态。
    """
    pred_by_id: dict[str, Mapping[str, Any]] = {}
    for record in model_records:
        cid = _coupon_id(record)
        if cid in pred_by_id:
            raise CutRuleError("duplicate_model_record", f"获批记录中样块重复: {cid}")
        pred_by_id[cid] = record

    folded = fold_corrections(corrections, at=at)
    unknown = [cid for cid in folded if cid not in pred_by_id]
    if unknown:
        raise CutRuleError("correction_unknown_coupon", f"复测记录指向未知样块: {sorted(unknown)}")

    coupons: list[dict[str, Any]] = []
    seen: set[str] = set()
    for obs in observations:
        cid = _coupon_id(obs)
        if cid in seen:
            raise CutRuleError("duplicate_observation", f"观测中样块 id 重复: {cid}")
        seen.add(cid)
        model = pred_by_id.get(cid)
        if model is None:
            raise CutRuleError("missing_model_record", f"样块 {cid} 没有获批模型记录")

        orig_gap = _finite(obs["prototype_gap_mm"], f"{cid}.prototype_gap_mm")
        orig_reb = _finite(obs["hinge_rebound_deg"], f"{cid}.hinge_rebound_deg")
        board_mm = _finite(obs["board_mm"], f"{cid}.board_mm")
        pred_gap = _finite(model["predicted_gap_mm"], f"{cid}.predicted_gap_mm")
        pred_reb = _finite(model["predicted_rebound_deg"], f"{cid}.predicted_rebound_deg")

        eff_gap, eff_reb = orig_gap, orig_reb
        applied: list[dict[str, Any]] = []
        for entry in folded.get(cid, []):
            if "gap" in entry["fields"]:
                eff_gap = entry["fields"]["gap"]
            if "rebound" in entry["fields"]:
                eff_reb = entry["fields"]["rebound"]
            applied.append(entry)

        # 误差方向：有效实测 - 获批预测；加回预测即得当前有效实测口径。
        e_gap = eff_gap - pred_gap
        e_reb = eff_reb - pred_reb
        coupons.append({
            "id": cid,
            "lot": str(obs["lot"]),
            "supplier": str(obs.get("supplier", model.get("supplier", ""))),
            "board_mm": r6(board_mm),
            "validation_lot": bool(model.get("validation_lot", False)),
            "model_review": bool(model.get("review", False)),
            "outside_fit_ranges": bool(model.get("outside_fit_ranges", False)),
            "predicted_gap_mm": r6(pred_gap),
            "predicted_rebound_deg": r6(pred_reb),
            "original_gap_mm": r6(orig_gap),
            "original_rebound_deg": r6(orig_reb),
            "effective_gap_mm": r6(eff_gap),
            "effective_rebound_deg": r6(eff_reb),
            "error_gap_mm": r6(e_gap),
            "error_rebound_deg": r6(e_reb),
            "abs_error_gap_mm": r6(abs(e_gap)),
            "abs_error_rebound_deg": r6(abs(e_reb)),
            "addback_gap_mm": r6(pred_gap + e_gap),
            "addback_rebound_deg": r6(pred_reb + e_reb),
            "corrections_applied": [entry["record_id"] for entry in applied],
            "correction_events": applied,
        })

    missing_pred = sorted(set(pred_by_id) - seen)
    if missing_pred:
        raise CutRuleError("missing_observation", f"获批记录缺少对应观测: {missing_pred[:5]}")

    by_lot: dict[str, dict[str, Any]] = {}
    for coupon in coupons:
        lot_view = by_lot.setdefault(coupon["lot"], {
            "lot": coupon["lot"], "supplier": coupon["supplier"],
            "held_out": coupon["validation_lot"], "coupon_ids": [], "coupons": [],
        })
        lot_view["coupon_ids"].append(coupon["id"])
        lot_view["coupons"].append(coupon)
    return {"coupons": coupons, "by_lot": by_lot, "correction_fold": {k: [e["record_id"] for e in v] for k, v in folded.items()}}


# --- 2. 批次 90% 双项达标门槛 ----------------------------------------------

def pair_band_pass(coupon: Mapping[str, Any], policy: CutPolicy) -> bool:
    """误差对两项同时落在配对误差带内。"""
    return (
        coupon["abs_error_gap_mm"] <= policy.gap_error_band_mm + 1e-12
        and coupon["abs_error_rebound_deg"] <= policy.rebound_error_band_deg + 1e-12
    )


def ratio_meets(numerator: int, denominator: int, policy: CutPolicy) -> bool:
    """``numerator/denominator >= policy.ratio_num/policy.ratio_den`` 的精确比较。"""
    return numerator * policy.ratio_den >= policy.ratio_num * denominator


def evaluate_lot_gates(pairs: Mapping[str, Any], policy: CutPolicy | None = None) -> dict[str, Any]:
    """逐批次统计双项误差对达标率并给出 90% 有效结论。"""
    policy = policy or CutPolicy()
    lots: dict[str, Any] = {}
    for lot_id, view in sorted(pairs["by_lot"].items()):
        coupons = view["coupons"]
        passed_ids = [c["id"] for c in coupons if pair_band_pass(c, policy)]
        failed = [
            {
                "id": c["id"],
                "abs_error_gap_mm": c["abs_error_gap_mm"],
                "abs_error_rebound_deg": c["abs_error_rebound_deg"],
                "reasons": [
                    *(["gap_error_band"] if c["abs_error_gap_mm"] > policy.gap_error_band_mm + 1e-12 else []),
                    *(["rebound_error_band"] if c["abs_error_rebound_deg"] > policy.rebound_error_band_deg + 1e-12 else []),
                ],
            }
            for c in coupons
            if not pair_band_pass(c, policy)
        ]
        total = len(coupons)
        passed = len(passed_ids)
        valid = ratio_meets(passed, total, policy) if total else False
        lots[lot_id] = {
            "lot": lot_id,
            "supplier": view["supplier"],
            "held_out": bool(view["held_out"]),
            "coupon_count": total,
            "dual_pass_count": passed,
            "dual_fail_count": total - passed,
            "pass_ratio": r6(passed / total) if total else 0.0,
            "required_pass_count": (policy.ratio_num * total + policy.ratio_den - 1) // policy.ratio_den,
            "valid_specimen_batch": valid,
            "gate_basis": GATE_BAND,
            "bands": {"gap_mm": policy.gap_error_band_mm, "rebound_deg": policy.rebound_error_band_deg},
            "passed_ids": passed_ids,
            "failed_pairs": failed,
        }
    return {
        "rule": f"each held-out lot needs >= {int(policy.lot_valid_ratio * 100)}% dual-passing error pairs",
        "threshold_ratio": policy.lot_valid_ratio,
        "gate_basis": GATE_BAND,
        "lots": lots,
        "valid_held_lots": [lot_id for lot_id, info in lots.items() if info["held_out"] and info["valid_specimen_batch"]],
    }


def format_fit(
    effective_gap: float,
    effective_rebound: float,
    board_mm: float,
    format_key: str,
    policy: CutPolicy | None = None,
) -> dict[str, Any]:
    """单块对某版式试验包络的三条件判定与三项归一化最小裕度。

    裕度口径与 ``src.domain.handoff._margin`` 完全一致：
    ``min((G-g)/G, (R-r)/R, (t-T)/T)``；``margin >= 0`` 即三项全过。
    """
    policy = policy or CutPolicy()
    if format_key not in FORMAT_ENVELOPE:
        raise CutRuleError("unknown_format", f"未知版式: {format_key}")
    gap_limit, rebound_limit, thickness_min = FORMAT_ENVELOPE[format_key]
    margins = {
        "gap": (gap_limit - effective_gap) / gap_limit,
        "rebound": (rebound_limit - effective_rebound) / rebound_limit,
        "thickness": (board_mm - thickness_min) / thickness_min,
    }
    margin = min(margins.values())
    checks = {
        "gap_within_limit": effective_gap <= gap_limit + 1e-12,
        "rebound_within_limit": effective_rebound <= rebound_limit + 1e-12,
        "thickness_meets_min": board_mm >= thickness_min - 1e-12 or not policy.require_thickness,
    }
    reason_codes = {
        "gap_within_limit": "gap_over_limit",
        "rebound_within_limit": "rebound_over_limit",
        "thickness_meets_min": "thickness_below_min",
    }
    reasons = [reason_codes[name] for name, ok in checks.items() if not ok]
    return {
        "cover_format": format_key,
        "limits": {"gap_mm": gap_limit, "rebound_deg": rebound_limit, "min_board_mm": thickness_min},
        "effective": {"gap_mm": r6(effective_gap), "rebound_deg": r6(effective_rebound), "board_mm": r6(board_mm)},
        "margins": {k: r6(v) for k, v in margins.items()},
        "fit_margin": r6(margin),
        "fits": margin >= -1e-12 and all(checks.values()),
        "failure_reasons": reasons,
    }


def lot_format_envelope_matrix(
    pairs: Mapping[str, Any],
    policy: CutPolicy | None = None,
) -> dict[str, Any]:
    """备选口径：批次内“加回后的两项量测”对各版式包络的 90% 双项达标率。

    只判缝隙+回弹两项（板厚是选块时的第三条件，见 :func:`format_fit`）。
    """
    policy = policy or CutPolicy()
    matrix: dict[str, Any] = {}
    for lot_id, view in sorted(pairs["by_lot"].items()):
        matrix[lot_id] = {"held_out": bool(view["held_out"]), "formats": {}}
        for format_key, (gap_limit, rebound_limit, _thickness) in FORMAT_ENVELOPE.items():
            passed = [
                c["id"] for c in view["coupons"]
                if c["effective_gap_mm"] <= gap_limit + 1e-12
                and c["effective_rebound_deg"] <= rebound_limit + 1e-12
            ]
            total = len(view["coupons"])
            count = len(passed)
            matrix[lot_id]["formats"][format_key] = {
                "dual_pass_count": count,
                "pass_ratio": r6(count / total) if total else 0.0,
                "valid_at_90pct": ratio_meets(count, total, policy) if total else False,
                "passed_ids": passed,
            }
    return {"gate_basis": GATE_ENVELOPE, "matrix": matrix}


# --- 3/5. 台账合并、切样单回读与并发顺序 ------------------------------------

def merge_ledger(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """合并复测/裁切/回读事件为按入账先后排序的台账。

    排序键 ``(UTC 时间, 显式 seq, 原始下标)``；时间缺失排最前并告警式
    保留。返回带 ``ledger_index`` 的新列表（不修改输入）。
    """
    indexed = list(enumerate(events))

    def key(item: tuple[int, Mapping[str, Any]]):
        index, event = item
        moment = to_utc(event.get("at") or event.get("timestamp"))
        if moment is None:
            moment = datetime.min.replace(tzinfo=timezone.utc)
        seq = event.get("seq")
        try:
            seq_value = int(seq) if seq is not None else 10**6 + index
        except (TypeError, ValueError):
            seq_value = 10**6 + index
        return (moment, seq_value, index)

    ledger: list[dict[str, Any]] = []
    for ledger_index, (_index, event) in enumerate(sorted(indexed, key=key), start=1):
        moment = to_utc(event.get("at") or event.get("timestamp"))
        ledger.append({
            "ledger_index": ledger_index,
            "kind": str(event.get("kind") or "event"),
            "at": iso(moment),
            "seq": event.get("seq"),
            "ref": str(event.get("ref") or event.get("record_id") or event.get("order_no") or f"EVT-{ledger_index:03d}"),
            "coupon_id": event.get("coupon_id") or event.get("id"),
            "detail": event.get("detail") or event.get("note") or "",
        })
    return ledger


def corrections_before(correction_entries: Sequence[Mapping[str, Any]], moment: datetime | str) -> list[dict[str, Any]]:
    """返回入账时间 ``<= moment`` 的复测折叠条目（按序）。"""
    cutoff = to_utc(moment)
    result = []
    for entry in correction_entries:
        at = to_utc(entry.get("at"))
        if at is not None and at <= cutoff:
            result.append(entry)
    return result


def _coupon_state_at(pair_state: Mapping[str, Any], coupon_id: str, at: datetime | str | None) -> Mapping[str, Any]:
    for coupon in pair_state["coupons"]:
        if coupon["id"] == coupon_id:
            return coupon
    raise CutRuleError("unknown_coupon", f"切样单引用未知样块: {coupon_id}")


def reconcile_cut_order(
    cut_order: Mapping[str, Any],
    pair_state: Mapping[str, Any],
    lot_gates: Mapping[str, Any],
    *,
    policy: CutPolicy | None = None,
    ledger: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """回读切样单并按更正后状态对账每条裁切块。

    - ``cut`` 条目冻结：格式/批次占用保留；按最终更正状态判有效/失格。
    - ``planned`` 条目只登记原始提议，不占用批次（优化器可自由换块换版式）。
    - 对每条 ``cut`` 条目回读开裁时点之前已入账的复测，给出并发先后判定。
    """
    policy = policy or CutPolicy()
    order_no = str(cut_order.get("order_no") or "CUT-ORDER")
    capacity = int(cut_order.get("capacity", len(cut_order.get("items", []))))
    basis = cut_order.get("basis") or {}
    raw_items = cut_order.get("items") or []
    # 空条目列表是合法的“尚无切样单/容量为 0”情景：对账返回零冻结项，
    # 余下名额交给优化器；只有 cut_order 本身不是映射时才由调用方/类型层拦截。

    gate_lots = lot_gates["lots"] if "lots" in lot_gates else lot_gates

    reconciled_items: list[dict[str, Any]] = []
    cut_lots: dict[str, str] = {}
    cut_count = 0
    for position, item in enumerate(raw_items, start=1):
        cid = _coupon_id(item)
        format_key = str(item.get("cover_format") or item.get("format") or "")
        if format_key not in FORMAT_ENVELOPE:
            raise CutRuleError("unknown_format", f"切样单 {order_no} 第 {position} 条版式非法: {format_key!r}")
        lot = str(item.get("lot") or _coupon_state_at(pair_state, cid, None)["lot"])
        status = str(item.get("status") or ITEM_CUT)
        if status not in (ITEM_CUT, ITEM_PLANNED):
            raise CutRuleError("bad_item_status", f"切样单条目状态非法: {status}")

        coupon_final = _coupon_state_at(pair_state, cid, None)
        fit = format_fit(
            coupon_final["effective_gap_mm"],
            coupon_final["effective_rebound_deg"],
            coupon_final["board_mm"],
            format_key,
            policy,
        )
        lot_info = gate_lots.get(lot, {})
        lot_held = bool(coupon_final["validation_lot"] or lot_info.get("held_out", False))
        lot_gate_ok = True
        lot_gate_reason = None
        if lot_held and policy.gate_basis == GATE_BAND:
            lot_gate_ok = bool(lot_info.get("valid_specimen_batch", False))
            if not lot_gate_ok:
                lot_gate_reason = "lot_below_90pct_dual_error_pairs"
        elif lot_held and policy.gate_basis == GATE_ENVELOPE:
            lot_gate_ok = bool(lot_info.get("formats", {}).get(format_key, {}).get("valid_at_90pct", False))
            if not lot_gate_ok:
                lot_gate_reason = "lot_format_below_90pct_envelope_pairs"

        valid = bool(fit["fits"] and lot_gate_ok)
        failure_reasons = list(fit["failure_reasons"])
        if lot_gate_reason:
            failure_reasons.append(lot_gate_reason)

        opened_at = item.get("opened_at") or item.get("cut_at")
        ordering = None
        basis_corrections: list[dict[str, Any]] = []
        if status == ITEM_CUT:
            cut_count += 1
            if lot in cut_lots:
                raise CutRuleError(
                    "lot_double_cut",
                    f"每批限裁一块：批次 {lot} 在切样单中被已裁条目 "
                    f"{cut_lots[lot]} 与 {item.get('cut_no') or position} 重复占用",
                    {"lot": lot},
                )
            cut_lots[lot] = str(item.get("cut_no") or f"{order_no}-{position:02d}")

            # 并发判定：回读开裁时点前已入账的复测（按台账先后）。
            if opened_at is not None:
                open_moment = to_utc(opened_at)
                entries_for_coupon = [
                    e for e in coupon_final.get("correction_events", [])
                    if e["coupon_id"] == cid
                ]
                basis_corrections = corrections_before(entries_for_coupon, open_moment)
                later = [e for e in entries_for_coupon if e not in basis_corrections]
                if basis_corrections and later:
                    verdict = "correction_ledgered_before_cut_basis"
                    explanation = "复测入账早于开裁时点，开裁依据应含更正；最终有效性按全部晚到更正重判"
                elif basis_corrections:
                    verdict = "correction_ledgered_before_cut"
                    explanation = "开裁前复测已入账，切样单回读依据应已采用更正后误差"
                elif later:
                    verdict = "cut_before_late_retest"
                    explanation = "裁切入账在先、复测更正晚到；已裁项冻结名额，按更正后状态扣减有效数"
                else:
                    verdict = "no_concurrent_correction"
                    explanation = "该块无复测更正与裁切并发"
                ordering = {
                    "opened_at": iso(open_moment),
                    "retests_before_open": [e["record_id"] for e in basis_corrections],
                    "retests_after_open": [e["record_id"] for e in later],
                    "ledger_order_rule": "merged_ledger_sort_by_(at,seq); equal timestamp uses ledger seq (posting order)",
                    "verdict": verdict,
                    "explanation": explanation,
                }

        reconciled_items.append({
            "cut_no": str(item.get("cut_no") or f"{order_no}-{position:02d}"),
            "coupon_id": cid,
            "lot": lot,
            "supplier": coupon_final["supplier"],
            "cover_format": format_key,
            "status": status,
            "opened_at": iso(opened_at),
            "proposed_by_order": True,
            "basis": {
                "order_no": order_no,
                "basis_run_id": str(basis.get("run_id") or basis.get("release_id") or ""),
                "dataset_sha256": basis.get("dataset_sha256"),
                "components": basis.get("components"),
                "planner": basis.get("planner", "src.domain.handoff.plan"),
                "readback_at": iso(basis.get("readback_at")),
            },
            "effective": fit["effective"],
            "fit_margin": fit["fit_margin"],
            "format_checks": fit,
            "lot_held_out": lot_held,
            "lot_gate_ok": lot_gate_ok,
            "lot_gate_reason": lot_gate_reason,
            "corrections_final": coupon_final["corrections_applied"],
            "ordering": ordering,
            "valid_after_correction": valid,
            "disqualified": status == ITEM_CUT and not valid,
            "failure_reasons": failure_reasons,
            "occupied_format_slot": status == ITEM_CUT,
            "occupied_lot": status == ITEM_CUT,
        })

    cut_items = [i for i in reconciled_items if i["status"] == ITEM_CUT]
    planned_items = [i for i in reconciled_items if i["status"] == ITEM_PLANNED]
    valid_cut = [i for i in cut_items if i["valid_after_correction"]]
    disqualified = [i for i in cut_items if i["disqualified"]]
    frozen_covered = sorted({i["cover_format"] for i in valid_cut})

    return {
        "order_no": order_no,
        "capacity": capacity,
        "basis": basis,
        "items": reconciled_items,
        "cut_count": len(cut_items),
        "planned_count": len(planned_items),
        "remaining_slots": max(0, capacity - len(cut_items)),
        "cut_lots_occupied": sorted(cut_lots),
        "valid_cut_count": len(valid_cut),
        "disqualified_count": len(disqualified),
        "disqualified_items": [
            {"cut_no": i["cut_no"], "coupon_id": i["coupon_id"], "lot": i["lot"],
             "cover_format": i["cover_format"], "failure_reasons": i["failure_reasons"]}
            for i in disqualified
        ],
        "frozen_covered_formats": frozen_covered,
        "ledger": ledger or [],
    }


# --- 4. 余下名额的版式覆盖最大化精确规划 ------------------------------------

def best_coupon_for_format(
    coupons_in_lot: Sequence[Mapping[str, Any]],
    format_key: str,
    policy: CutPolicy,
) -> dict[str, Any] | None:
    """同一批次内为某版式挑选安全裕度最大的样块（口径同既有轮转规划）。

    候选必须三项条件全过；按 ``(-margin, id)`` 取最优，保证确定性。
    """
    candidates = []
    for coupon in coupons_in_lot:
        fit = format_fit(
            coupon["effective_gap_mm"],
            coupon["effective_rebound_deg"],
            coupon["board_mm"],
            format_key,
            policy,
        )
        if fit["fits"]:
            candidates.append((fit["fit_margin"], coupon["id"], coupon, fit))
    if not candidates:
        return None
    margin, cid, coupon, fit = min(candidates, key=lambda x: (-x[0], x[1]))
    return {
        "coupon_id": cid,
        "lot": coupon["lot"],
        "supplier": coupon.get("supplier", ""),
        "cover_format": format_key,
        "fit_margin": margin,
        "fit": fit,
        "validation_lot": bool(coupon.get("validation_lot", False)),
        "corrections_applied": list(coupon.get("corrections_applied", [])),
    }


def optimize_remaining(
    reconciliation: Mapping[str, Any],
    pair_state: Mapping[str, Any],
    lot_gates: Mapping[str, Any],
    *,
    policy: CutPolicy | None = None,
    remaining_slots: int | None = None,
) -> dict[str, Any]:
    """用余下名额在未占用批次中重新选块/选版式，最大化有效版式覆盖。

    动态规划按批次（排序后）逐个决定 ``跳过`` 或 ``分配给某版式``；
    每个批次至多一块。目标字典（越大越优）：

    1. 最终有有效试样的版式数（冻结有效项覆盖的版式 ∪ 新排项版式）；
    2. 新排有效块数（尽量用满余下名额）；
    3. 选中块三项归一化裕度之和（安全空间）；
    平局用确定性签名（``(版式序, 批次, 样块)`` 排序元组）。
    """
    policy = policy or CutPolicy()
    slots = int(
        remaining_slots
        if remaining_slots is not None
        else reconciliation.get("remaining_slots", reconciliation.get("planned_count", 0))
    )
    if slots < 0:
        raise CutRuleError("bad_slots", f"余下名额不能为负: {slots}")

    occupied_lots = set(reconciliation.get("cut_lots_occupied", []))
    frozen_mask = 0
    for fmt in reconciliation.get("frozen_covered_formats", []):
        frozen_mask |= 1 << FORMAT_KEYS.index(fmt)

    gate_lots = lot_gates["lots"] if "lots" in lot_gates else lot_gates
    lots = sorted(pair_state["by_lot"].keys())

    # 每个可用批次、每个版式的最优单块候选；留出批次须通过 90% 门槛。
    options_by_lot: dict[str, list[dict[str, Any]]] = {}
    for lot in lots:
        if lot in occupied_lots:
            continue
        view = pair_state["by_lot"][lot]
        lot_info = gate_lots.get(lot, {})
        lot_held = bool(view.get("held_out") or lot_info.get("held_out", False))
        options: list[dict[str, Any]] = []
        for format_key in FORMAT_KEYS:
            if lot_held and policy.gate_basis == GATE_BAND and not lot_info.get("valid_specimen_batch", False):
                continue
            if lot_held and policy.gate_basis == GATE_ENVELOPE:
                env = lot_info.get("formats", {}).get(format_key, {})
                if not env.get("valid_at_90pct", False):
                    continue
            choice = best_coupon_for_format(view["coupons"], format_key, policy)
            if choice is not None:
                options.append(choice)
        if options:
            options_by_lot[lot] = options

    # DP：状态 (已用名额, 覆盖掩码) -> 最优目标与路径。
    # 目标用可比较元组；路径保存选择列表。
    # key: (used, mask) ; value: (objective_tuple, signature, choices)
    dp: dict[tuple[int, int], tuple[tuple[Any, ...], tuple[Any, ...], list[dict[str, Any]]]] = {
        (0, frozen_mask): ((0, 0, 0.0), (), [])
    }
    for lot in sorted(options_by_lot):
        new_dp = dict(dp)  # 该批次跳过
        for (used, mask), (objective, signature, choices) in dp.items():
            if used >= slots:
                continue
            for choice in options_by_lot[lot]:
                fmt_index = FORMAT_KEYS.index(choice["cover_format"])
                new_mask = mask | (1 << fmt_index)
                new_used = used + 1
                new_choices = choices + [choice]
                coverage = bin(new_mask).count("1")
                margin_sum = round(sum(c["fit_margin"] for c in new_choices), 6)
                new_objective = (coverage, new_used, margin_sum)
                new_signature = tuple(sorted(
                    (FORMAT_KEYS.index(c["cover_format"]), c["lot"], c["coupon_id"]) for c in new_choices
                ))
                state = (new_used, new_mask)
                incumbent = new_dp.get(state)
                candidate_rank = (new_objective, new_signature)
                if incumbent is None or _better(candidate_rank, (incumbent[0], incumbent[1])):
                    new_dp[state] = (new_objective, new_signature, new_choices)
        dp = new_dp

    # 在所有用了 <= slots 的状态中取全局最优（优先用满的约束已在目标第 2 位）。
    best_state = None
    best_rank = None
    best_payload = None
    for state, payload in dp.items():
        used, mask = state
        if used > slots:
            continue
        rank = (payload[0], payload[1])
        if best_rank is None or _better(rank, best_rank):
            best_rank = rank
            best_state = state
            best_payload = payload

    assert best_payload is not None and best_state is not None
    new_items = sorted(
        best_payload[2],
        key=lambda c: (FORMAT_KEYS.index(c["cover_format"]), c["lot"], c["coupon_id"]),
    )
    for seq, item in enumerate(new_items, start=1):
        item["slot_no"] = seq
        item["new_cut_no"] = f"NEW-{seq:02d}"

    final_mask = best_state[1]
    covered = [FORMAT_KEYS[i] for i in range(len(FORMAT_KEYS)) if final_mask & (1 << i)]
    # 每种版式的有效标本清单（冻结有效 + 新排）。
    coverage_detail: dict[str, dict[str, Any]] = {}
    for format_key in FORMAT_KEYS:
        frozen_ids = [
            i["cut_no"] for i in reconciliation["items"]
            if i["status"] == ITEM_CUT and i["cover_format"] == format_key and i["valid_after_correction"]
        ]
        new_ids = [
            i["new_cut_no"] for i in new_items if i["cover_format"] == format_key
        ]
        coverage_detail[format_key] = {
            "has_valid_specimen": bool(frozen_ids or new_ids),
            "frozen_valid_cut_nos": frozen_ids,
            "new_cut_nos": new_ids,
            "valid_specimen_count": len(frozen_ids) + len(new_ids),
        }

    return {
        "optimizer": "exact_dp_lot_to_format_coverage_first",
        "policy": {"gate_basis": policy.gate_basis, "ratio": policy.lot_valid_ratio,
                   "gap_error_band_mm": policy.gap_error_band_mm,
                   "rebound_error_band_deg": policy.rebound_error_band_deg},
        "remaining_slots": slots,
        "slots_filled": len(new_items),
        "slots_unfilled": slots - len(new_items),
        "occupied_lots_after": sorted(
            set(reconciliation.get("cut_lots_occupied", [])) | {c["lot"] for c in new_items}
        ),
        "new_items": new_items,
        "covered_formats_final": covered,
        "uncovered_formats_final": [f for f in FORMAT_KEYS if f not in covered],
        "coverage_detail": coverage_detail,
        "objective": {
            "covered_format_count": best_payload[0][0],
            "assigned_new_count": best_payload[0][1],
            "total_fit_margin": best_payload[0][2],
            "tie_signature": list(best_payload[1]),
        },
        "available_lots": sorted(options_by_lot),
        "skipped_lots": sorted(lot for lot in lots if lot not in occupied_lots and lot not in options_by_lot),
    }


def _better(candidate: tuple[tuple[Any, ...], tuple[Any, ...]],
           incumbent: tuple[tuple[Any, ...], tuple[Any, ...]]) -> bool:
    """目标元组越大越优；目标相同时确定性签名字典序越小越优。"""
    cand_obj, cand_sig = candidate
    inc_obj, inc_sig = incumbent
    if cand_obj != inc_obj:
        return cand_obj > inc_obj
    return cand_sig < inc_sig


# --- 整班对账一站式入口 ------------------------------------------------------

def reconcile_shift(
    observations: Sequence[Mapping[str, Any]],
    model_records: Sequence[Mapping[str, Any]],
    cut_order: Mapping[str, Any],
    corrections: Sequence[Mapping[str, Any]] | None = None,
    ledger_events: Sequence[Mapping[str, Any]] | None = None,
    *,
    policy: CutPolicy | None = None,
    remaining_slots: int | None = None,
    as_of: datetime | str | None = None,
) -> dict[str, Any]:
    """完整班次口径：误差对 → 批次门槛 → 台账 → 切样单对账 → 余下名额优化。"""
    policy = policy or CutPolicy()
    pair_state = build_error_pairs(observations, model_records, corrections, at=as_of)
    lot_gates = evaluate_lot_gates(pair_state, policy)
    envelope_matrix = lot_format_envelope_matrix(pair_state, policy)
    ledger = merge_ledger(ledger_events or [])
    reconciliation = reconcile_cut_order(
        cut_order, pair_state, lot_gates, policy=policy, ledger=ledger,
    )
    plan = optimize_remaining(
        reconciliation, pair_state, lot_gates, policy=policy, remaining_slots=remaining_slots,
    )
    return {
        "policy": {
            "lot_valid_ratio": policy.lot_valid_ratio,
            "threshold_fraction": f"{policy.ratio_num}/{policy.ratio_den}",
            "gap_error_band_mm": policy.gap_error_band_mm,
            "rebound_error_band_deg": policy.rebound_error_band_deg,
            "gate_basis": policy.gate_basis,
        },
        "as_of": iso(as_of),
        "pair_state": {k: v for k, v in pair_state.items() if k != "coupons"},
        "coupons": pair_state["coupons"],
        "lot_gates": lot_gates,
        "envelope_matrix": envelope_matrix,
        "ledger": ledger,
        "reconciliation": {k: v for k, v in reconciliation.items() if k != "items"},
        "cut_order_items": reconciliation["items"],
        "replan": plan,
        "final_plan": build_final_plan(reconciliation, plan),
    }


def build_final_plan(reconciliation: Mapping[str, Any], plan: Mapping[str, Any]) -> dict[str, Any]:
    """把冻结已裁项与新排项合并为最终切样单视图（每批至多一块）。"""
    frozen = [
        {
            "entry": i["cut_no"], "coupon_id": i["coupon_id"], "lot": i["lot"],
            "cover_format": i["cover_format"], "origin": "already_cut_frozen",
            "valid": i["valid_after_correction"], "disqualified": i["disqualified"],
            "fit_margin": i["fit_margin"], "failure_reasons": i["failure_reasons"],
            "opened_at": i["opened_at"],
        }
        for i in reconciliation["items"] if i["status"] == ITEM_CUT
    ]
    fresh = [
        {
            "entry": c["new_cut_no"], "coupon_id": c["coupon_id"], "lot": c["lot"],
            "cover_format": c["cover_format"], "origin": "replan_remaining_slot",
            "valid": True, "disqualified": False, "fit_margin": c["fit_margin"],
            "failure_reasons": [], "opened_at": None,
        }
        for c in plan["new_items"]
    ]
    all_lots = [item["lot"] for item in frozen + fresh]
    if len(all_lots) != len(set(all_lots)):
        raise CutRuleError("final_lot_double_cut", "最终计划存在同批次多块，违反每批限裁一块")
    return {
        "items": frozen + fresh,
        "total_slots": len(frozen) + len(fresh),
        "frozen_cut": len(frozen),
        "replanned": len(fresh),
        "valid_items": sum(1 for i in frozen + fresh if i["valid"]),
        "disqualified_frozen": sum(1 for i in frozen if i["disqualified"]),
        "format_slots": {f: sum(1 for i in frozen + fresh if i["cover_format"] == f) for f in FORMAT_KEYS},
        "format_valid": {
            f: any(i["cover_format"] == f and i["valid"] for i in frozen + fresh)
            for f in FORMAT_KEYS
        },
        "covered_formats": [f for f in FORMAT_KEYS if any(i["cover_format"] == f and i["valid"] for i in frozen + fresh)],
    }


def dumps_report(report: Mapping[str, Any]) -> str:
    """稳定 JSON 序列化（禁止 NaN）。"""
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False, default=str)
