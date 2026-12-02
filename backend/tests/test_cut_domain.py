"""切样单复测对账内核的规则测试（不依赖数据库与网络）。"""

from datetime import datetime, timezone

import pytest

from src.domain import cutplan

UTC = timezone.utc
T0 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
T_CUT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
T_RET = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def make_coupon(cid, lot="L1", *, pg=2.5, pr=15.0, gap=None, reb=None, board=2.6,
                held=True, supplier="SUP"):
    """构造一对（观测行, 获批记录）；gap/reb 为有效实测，缺省等于预测（零误差）。"""
    gap = pg if gap is None else gap
    reb = pr if reb is None else reb
    obs = {
        "id": cid, "supplier": supplier, "lot": lot, "board_mm": board,
        "moisture_pct": 6.6, "bend_n": 33.0, "warp_mm": 2.5,
        "grain_delta_n": 11.0, "absorb_s": 50.0,
        "prototype_gap_mm": gap, "hinge_rebound_deg": reb,
    }
    record = {
        "id": cid, "lot": lot, "supplier": supplier, "board_mm": board,
        "predicted_gap_mm": pg, "predicted_rebound_deg": pr,
        "validation_lot": held, "review": False, "outside_fit_ranges": False,
    }
    return obs, record


def build_state(coupons, corrections=None, policy=None, at=None):
    obs = [c[0] for c in coupons]
    recs = [c[1] for c in coupons]
    state = cutplan.build_error_pairs(obs, recs, corrections, at=at)
    gates = cutplan.evaluate_lot_gates(state, policy or cutplan.CutPolicy())
    return state, gates


def order_with(items, order_no="ORD-1", capacity=9, basis=None):
    return {
        "order_no": order_no, "capacity": capacity,
        "basis": basis or {"run_id": "run-test", "dataset_sha256": "a" * 64, "components": 2},
        "items": items,
    }


def cut_item(cid, lot, fmt="case_binding", *, status="cut", opened=T_CUT.isoformat(), no=None):
    return {"cut_no": no or f"Q-{cid}", "coupon_id": cid, "lot": lot,
            "cover_format": fmt, "status": status,
            **({"opened_at": opened} if status == "cut" else {})}


# --- 1. 误差对与成对加回 ----------------------------------------------------

def test_error_pair_sign_and_addback_recovers_effective_measurement():
    obs, rec = make_coupon("c1", pg=2.5, pr=15.0, gap=2.6, reb=14.0)
    state = cutplan.build_error_pairs([obs], [rec])
    c = state["coupons"][0]
    assert c["error_gap_mm"] == pytest.approx(0.1)       # 实测 - 预测
    assert c["error_rebound_deg"] == pytest.approx(-1.0)
    assert c["addback_gap_mm"] == pytest.approx(2.6)     # 预测 + 误差 == 有效实测
    assert c["addback_rebound_deg"] == pytest.approx(14.0)
    assert c["abs_error_gap_mm"] == pytest.approx(0.1)


def test_correction_folds_latest_and_supports_point_in_time_readback():
    obs, rec = make_coupon("c1", pr=15.0, reb=15.0)
    corrections = [
        {"record_id": "R1", "coupon_id": "c1", "at": "2026-12-02T10:00:00+00:00",
         "corrected_rebound_deg": 12.0},
        {"record_id": "R2", "coupon_id": "c1", "at": "2026-12-02T11:00:00+00:00",
         "corrected_rebound_deg": 13.0},
    ]
    full = cutplan.build_error_pairs([obs], [rec], corrections)
    assert full["coupons"][0]["effective_rebound_deg"] == 13.0
    assert full["coupons"][0]["corrections_applied"] == ["R1", "R2"]

    at_half = "2026-12-02T10:30:00+00:00"
    partial = cutplan.build_error_pairs([obs], [rec], corrections, at=at_half)
    assert partial["coupons"][0]["effective_rebound_deg"] == 12.0
    assert partial["coupons"][0]["corrections_applied"] == ["R1"]

    before = cutplan.build_error_pairs([obs], [rec], corrections, at="2026-12-02T09:00:00+00:00")
    assert before["coupons"][0]["effective_rebound_deg"] == 15.0


def test_partial_correction_keeps_uncorrected_metric():
    obs, rec = make_coupon("c1", pg=2.5, pr=15.0, gap=2.5, reb=15.0)
    corr = [{"record_id": "R1", "coupon_id": "c1", "at": T_RET.isoformat(),
             "corrected_gap_mm": 3.0}]
    state = cutplan.build_error_pairs([obs], [rec], corr)
    c = state["coupons"][0]
    assert c["effective_gap_mm"] == 3.0
    assert c["effective_rebound_deg"] == 15.0


def test_correction_unknown_coupon_raises():
    obs, rec = make_coupon("c1")
    corr = [{"record_id": "R1", "coupon_id": "ghost", "at": T_RET.isoformat(),
             "corrected_gap_mm": 2.0}]
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.build_error_pairs([obs], [rec], corr)
    assert ei.value.code == "correction_unknown_coupon"


def test_empty_and_out_of_range_correction_rejected():
    obs, rec = make_coupon("c1")
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.build_error_pairs([obs], [rec], [{"coupon_id": "c1", "at": T_RET.isoformat()}])
    assert ei.value.code == "empty_correction"
    bad = [{"coupon_id": "c1", "at": T_RET.isoformat(), "corrected_gap_mm": 99.0}]
    with pytest.raises(cutplan.CutRuleError) as ei2:
        cutplan.build_error_pairs([obs], [rec], bad)
    assert ei2.value.code == "correction_out_of_range"


def test_bad_timestamp_raises():
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.to_utc("not-a-time")
    assert ei.value.code == "bad_timestamp"


# --- 2. 批次 90% 双项达标门槛 ----------------------------------------------

def _lot_of_15(fail_rebound_error=2.5, n=15):
    coupons = []
    for i in range(1, n + 1):
        cid = f"c{i:02d}"
        if i == 1 and fail_rebound_error is not None:
            # 该对反弹误差 = fail_rebound_error（超出 2.0° 带）
            coupons.append(make_coupon(cid, "L1", pr=15.0, reb=15.0 + fail_rebound_error))
        else:
            coupons.append(make_coupon(cid, "L1"))
    return coupons


def test_lot_gate_boundary_14_of_15_passes_at_90_percent():
    state, gates = build_state(_lot_of_15(fail_rebound_error=2.5))
    info = gates["lots"]["L1"]
    assert info["dual_pass_count"] == 14
    assert info["required_pass_count"] == 14
    assert info["valid_specimen_batch"] is True  # 14/15 = 93.3% >= 90%


def test_lot_gate_13_of_15_fails():
    coupons = _lot_of_15(fail_rebound_error=2.5)
    # 再制造一对缝隙越带：共 2 对失败 -> 13/15
    obs0, rec0 = coupons[1]
    obs0["prototype_gap_mm"] = rec0["predicted_gap_mm"] + 0.9  # |e_gap|=0.9 > 0.7
    state, gates = build_state(coupons)
    info = gates["lots"]["L1"]
    assert info["dual_pass_count"] == 13
    assert info["valid_specimen_batch"] is False


def test_dual_band_requires_both_metrics_simultaneously():
    coupons = [make_coupon("ok", "L1"),
               make_coupon("gapbad", "L1", pg=2.5, gap=3.3),   # e_gap=0.8 > 0.7
               make_coupon("rebbad", "L1", pr=15.0, reb=17.2)]  # e_reb=2.2 > 2.0
    state, gates = build_state(coupons)
    info = gates["lots"]["L1"]
    assert info["dual_pass_count"] == 1
    failed_ids = {f["id"] for f in info["failed_pairs"]}
    assert failed_ids == {"gapbad", "rebbad"}
    reasons = {f["id"]: f["reasons"] for f in info["failed_pairs"]}
    assert "gap_error_band" in reasons["gapbad"]
    assert "rebound_error_band" in reasons["rebbad"]


def test_custom_policy_ratio_and_bands():
    policy = cutplan.CutPolicy(gap_error_band_mm=1.0, rebound_error_band_deg=3.0,
                               ratio_num=4, ratio_den=5)
    coupons = [make_coupon(f"c{i}", "L1") for i in range(5)]
    coupons[0][0]["prototype_gap_mm"] = coupons[0][1]["predicted_gap_mm"] + 0.95  # 新带内
    coupons[1][0]["hinge_rebound_deg"] = coupons[1][1]["predicted_rebound_deg"] + 2.9  # 新带内
    state, gates = build_state(coupons, policy=policy)
    assert gates["lots"]["L1"]["dual_pass_count"] == 5
    assert gates["lots"]["L1"]["valid_specimen_batch"] is True
    with pytest.raises(cutplan.CutRuleError):
        cutplan.CutPolicy(ratio_num=3, ratio_den=2)


# --- 单块版式适配与包络矩阵 --------------------------------------------------

def test_format_fit_reason_codes_and_margin():
    fit = cutplan.format_fit(4.0, 15.0, 2.6, "case_binding")  # gap>3.5
    assert fit["fits"] is False
    assert "gap_over_limit" in fit["failure_reasons"]
    assert fit["fit_margin"] < 0

    thin = cutplan.format_fit(2.5, 15.0, 1.5, "flush_album")  # t<2.5
    assert "thickness_below_min" in thin["failure_reasons"]

    ok = cutplan.format_fit(2.4, 16.0, 2.8, "flush_album")
    assert ok["fits"] is True
    assert ok["fit_margin"] == pytest.approx(
        min((2.7 - 2.4) / 2.7, (20 - 16) / 20, (2.8 - 2.5) / 2.5), abs=1e-6)


def test_format_fit_unknown_format():
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.format_fit(1, 1, 1, "not_a_format")
    assert ei.value.code == "unknown_format"


def test_envelope_matrix_uses_addback_values():
    coupons = [
        make_coupon("c1", "L1", pg=2.5, pr=15.0, gap=2.4, reb=15.0, board=2.8),  # flush 全过两项
        make_coupon("c2", "L1", pg=2.5, pr=15.0, gap=3.0, reb=15.0, board=2.8),  # flush gap 超 2.7
    ]
    state, _ = build_state(coupons)
    matrix = cutplan.lot_format_envelope_matrix(state)
    flush = matrix["matrix"]["L1"]["formats"]["flush_album"]
    assert flush["dual_pass_count"] == 1
    assert flush["valid_at_90pct"] is False  # 1/2


# --- 3/5. 台账合并与并发顺序 -------------------------------------------------

def test_merge_ledger_sorts_by_time_and_seq_tie():
    events = [
        {"kind": "cut_opened", "at": T_CUT.isoformat(), "seq": 3},
        {"kind": "retest_posted", "at": T_RET.isoformat(), "seq": 9},
        {"kind": "retest_posted", "at": T_CUT.isoformat(), "seq": 1},
        {"kind": "retest_posted", "at": T_CUT.isoformat(), "seq": 2},
    ]
    ledger = cutplan.merge_ledger(events)
    refs = [(e["at"], e["seq"], e["ref"]) for e in ledger]
    assert [e["ledger_index"] for e in ledger] == [1, 2, 3, 4]
    # 同一时刻按 seq：1(复测) -> 2(复测) -> 3(裁切)，再到 10:00
    assert [e["seq"] for e in ledger[:3]] == [1, 2, 3]
    assert ledger[0]["kind"] == "retest_posted"
    assert ledger[2]["kind"] == "cut_opened"
    assert ledger[3]["at"].startswith("2026-12-02T10:00:00+00:00")


def test_concurrency_verdict_cut_before_late_retest():
    coupons = [make_coupon("c1", "L1")]
    corrections = [{"record_id": "R1", "coupon_id": "c1", "at": T_RET.isoformat(),
                    "corrected_rebound_deg": 25.0}]
    state, gates = build_state(coupons, corrections)
    order = order_with([cut_item("c1", "L1", "case_binding", opened=T_CUT.isoformat())])
    rec = cutplan.reconcile_cut_order(order, state, gates)
    item = rec["items"][0]
    assert item["ordering"]["verdict"] == "cut_before_late_retest"
    assert item["ordering"]["retests_after_open"] == ["R1"]
    assert item["valid_after_correction"] is False
    assert item["disqualified"] is True
    assert item["occupied_format_slot"] is True
    assert item["occupied_lot"] is True
    assert rec["disqualified_count"] == 1
    assert rec["valid_cut_count"] == 0
    assert rec["cut_lots_occupied"] == ["L1"]
    assert rec["frozen_covered_formats"] == []


def test_concurrency_verdict_retest_before_open():
    coupons = [make_coupon("c1", "L1", pr=15.0, reb=15.0)]
    corrections = [{"record_id": "R1", "coupon_id": "c1", "at": "2026-12-02T07:30:00+00:00",
                    "corrected_rebound_deg": 15.2}]
    state, gates = build_state(coupons, corrections)
    order = order_with([cut_item("c1", "L1", "case_binding", opened=T_CUT.isoformat())])
    rec = cutplan.reconcile_cut_order(order, state, gates)
    item = rec["items"][0]
    assert item["ordering"]["verdict"] == "correction_ledgered_before_cut"
    assert item["ordering"]["retests_before_open"] == ["R1"]
    assert item["valid_after_correction"] is True


def test_lot_double_cut_rejected():
    coupons = [make_coupon("c1", "L1"), make_coupon("c2", "L1")]
    state, gates = build_state(coupons)
    order = order_with([
        cut_item("c1", "L1", "case_binding", no="Q1"),
        cut_item("c2", "L1", "flush_album", no="Q2"),
    ])
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.reconcile_cut_order(order, state, gates)
    assert ei.value.code == "lot_double_cut"


def test_planned_items_do_not_occupy_lots():
    coupons = [make_coupon("c1", "L1")]
    state, gates = build_state(coupons)
    order = order_with([cut_item("c1", "L1", "case_binding", status="planned")], capacity=3)
    rec = cutplan.reconcile_cut_order(order, state, gates)
    assert rec["cut_count"] == 0
    assert rec["planned_count"] == 1
    assert rec["remaining_slots"] == 3
    assert rec["cut_lots_occupied"] == []


# --- 4. 余下名额优化与最终计划 ----------------------------------------------

def _coverage_scenario():
    """冻结 3 块：flush/pocket 有效，case 唯一冻结块被更正失格；余 1 位。"""
    coupons = [
        make_coupon("f1", "L-F", pg=2.5, gap=2.4, pr=15.0, reb=15.0, board=2.8),   # flush 有效
        make_coupon("p1", "L-P", pg=3.0, gap=2.6, pr=14.0, reb=13.0, board=2.4),   # pocket 有效
        make_coupon("c0", "L-C0", pg=3.0, gap=2.5, pr=17.0, reb=16.0, board=2.6),  # 冻结 case，后被更正失格
        make_coupon("c1", "L-C1", pg=3.0, gap=2.6, pr=17.0, reb=16.5, board=2.7),  # 余位最佳 case
        make_coupon("c2", "L-C2", pg=3.0, gap=3.4, pr=18.0, reb=18.0, board=2.4),  # case 候选但裕度小
    ]
    corrections = [{"record_id": "R-BAD", "coupon_id": "c0", "at": T_RET.isoformat(),
                    "corrected_rebound_deg": 21.0}]  # 超过 case 19 上限
    order = order_with([
        cut_item("f1", "L-F", "flush_album", no="QF", opened=T_CUT.isoformat()),
        cut_item("p1", "L-P", "pocket_book", no="QP", opened=T_CUT.isoformat()),
        cut_item("c0", "L-C0", "case_binding", no="QC", opened=T_CUT.isoformat()),
    ], capacity=4)
    return coupons, corrections, order


def test_optimizer_repairs_missing_format_with_remaining_slot():
    coupons, corrections, order = _coverage_scenario()
    observations = [c[0] for c in coupons]
    records = [c[1] for c in coupons]
    report = cutplan.reconcile_shift(observations, records, order, corrections,
                                     policy=cutplan.CutPolicy(), remaining_slots=1)
    rec = report["reconciliation"]
    assert rec["frozen_covered_formats"] == ["flush_album", "pocket_book"]
    assert rec["disqualified_count"] == 1
    plan = report["replan"]
    assert plan["slots_filled"] == 1
    new = plan["new_items"][0]
    assert new["cover_format"] == "case_binding"
    assert new["coupon_id"] == "c1"  # L-C1 裕度大于 L-C2
    assert plan["covered_formats_final"] == ["flush_album", "pocket_book", "case_binding"]
    assert report["final_plan"]["covered_formats"] == [
        "flush_album", "pocket_book", "case_binding"]
    # 最终计划每批至多一块
    lots = [i["lot"] for i in report["final_plan"]["items"]]
    assert len(lots) == len(set(lots))


def test_optimizer_deterministic_and_respects_occupied_lots():
    coupons, corrections, order = _coverage_scenario()
    observations = [c[0] for c in coupons]
    records = [c[1] for c in coupons]
    r1 = cutplan.reconcile_shift(observations, records, order, corrections,
                                 remaining_slots=1)
    r2 = cutplan.reconcile_shift(observations, records, order, corrections,
                                 remaining_slots=1)
    assert r1["replan"]["objective"]["tie_signature"] == r2["replan"]["objective"]["tie_signature"]
    occupied = set(r1["reconciliation"]["cut_lots_occupied"])
    for item in r1["replan"]["new_items"]:
        assert item["lot"] not in occupied


def test_optimizer_blocks_invalid_held_lot_under_band_gate():
    # 留出批次 LH 有 15 块，其中 2 对误差越带 -> 13/15 不达标；
    # 另有训练批次 LT 提供合格 case 块。
    coupons = _lot_of_15(fail_rebound_error=2.5)  # 全部 lot=L1 held
    coupons[1][0]["prototype_gap_mm"] = coupons[1][1]["predicted_gap_mm"] + 0.9
    # 把 L1 改名为 LH，并追加一个训练批次 LT 的 case 好块
    for obs, rec in coupons:
        obs["lot"] = "LH"
        rec["lot"] = "LH"
    good_obs, good_rec = make_coupon("lt1", "LT", held=False, pg=3.0, gap=2.6, pr=18.0, reb=17.0, board=2.6)
    coupons.append((good_obs, good_rec))
    order = order_with([], capacity=1)  # 无已裁；capacity 仅用于 remaining 默认
    report = cutplan.reconcile_shift(
        [c[0] for c in coupons], [c[1] for c in coupons], order,
        policy=cutplan.CutPolicy(), remaining_slots=1)
    plan = report["replan"]
    assert plan["new_items"][0]["lot"] == "LT"
    assert all(c["lot"] != "LH" for c in plan["new_items"])


def test_build_final_plan_rejects_duplicate_lot():
    reconciliation = {"items": [
        {"cut_no": "Q1", "coupon_id": "a", "lot": "L1", "cover_format": "case_binding",
         "status": "cut", "valid_after_correction": True, "disqualified": False,
         "fit_margin": 0.1, "failure_reasons": [], "opened_at": None},
    ]}
    plan = {"new_items": [
        {"new_cut_no": "N1", "coupon_id": "b", "lot": "L1", "cover_format": "flush_album",
         "fit_margin": 0.1},
    ]}
    with pytest.raises(cutplan.CutRuleError) as ei:
        cutplan.build_final_plan(reconciliation, plan)
    assert ei.value.code == "final_lot_double_cut"


# --- 5. c18 确定性端到端演练 -----------------------------------------------

def test_c18_pipeline_metrics_match_known_approved_run():
    from src.domain.contract import Parameters
    from src.domain.algorithm import evaluate
    from src.domain.fixture import sample_rows

    result = evaluate(sample_rows(), Parameters(components=2))
    assert result["metrics"]["holdout_gap_mae_mm"] == pytest.approx(0.165908, abs=1e-6)
    assert result["diagnostics"]["holdout_lots"] == ["board-lot-01", "board-lot-05", "board-lot-09"]
    assert result["metrics"]["holdout_gap_mae_mm"] <= 0.70


def test_c18_demo_report_is_complete_and_json_serializable(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "cut_demo", "/workspace/backend/scripts/cut_reconcile_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)

    report = demo.build_report(tmp_path)
    # 关键结论（与脚本硬断言一致，这里再独立核验）
    assert report["lot_gates"]["valid_held_lots"] == [
        "board-lot-01", "board-lot-05", "board-lot-09"]
    summary = report["cut_order_readback"]["summary"]
    assert summary["cut_count"] == 5
    assert summary["disqualified_count"] == 2
    assert {d["cut_no"] for d in summary["disqualified_items"]} == {
        "QYD-C18-20261202-01-Q03", "QYD-C18-20261202-01-Q05"}
    assert report["replan"]["slots_filled"] == 4
    assert report["final_plan"]["covered_formats"] == [
        "flush_album", "pocket_book", "case_binding"]
    # 最终 9 块批次互不重复
    lots = [i["lot"] for i in report["final_plan"]["items"]]
    assert len(lots) == len(set(lots)) == 9
    # 并发补裁全部在开裁时点复判达标，且同刻边界按台账序号判复测在先
    rows = report["recut_concurrency"]["rows"]
    assert all(r["fit_at_open"]["fits"] for r in rows)
    boundary = next(r for r in rows if r["new_cut_no"] == "NEW-03")
    assert boundary["ordering"] == "same_timestamp_ledger_seq_decides_retest_first"
    # JSON 可严格序列化（无 NaN），产物文件落盘
    encoded = cutplan.dumps_report(report)
    assert "NaN" not in encoded
    assert (tmp_path / "cut-report.json").exists()
    assert (tmp_path / "cut-report.md").exists()
    assert "# 梧岫装订 c18" in (tmp_path / "cut-report.md").read_text(encoding="utf-8")
