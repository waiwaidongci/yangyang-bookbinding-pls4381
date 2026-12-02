"""端到端演练：c18 班次“切样单复测对账 + 版式覆盖最大化”完整规则链路。

数据来源：``wuxiu-board-coupon-c18.json`` 的固定合成观测（与
``scripts.seed_demo`` 同一 ``src.domain.fixture.sample_rows``，种子 76919），
经 ``src.domain.algorithm.evaluate``（默认 components=2）得到获批口径预测；
缝隙 MAE 0.165908 ≤ 交接门槛 0.70，模型可被 reviewer 批准。

切样单回读自既有轮转规划 ``src.domain.handoff.plan(records, capacity=9)``
（三种版式各 3 块、12 个批次中取 9 个不同批次）；其中前 5 块记为已裁，
后 4 块为未裁余位。晚到复测台账、并发补裁事件均为脚本内固定的
2026-12-02 班次（+08:00）确定性情景；所有判定都调用
``src.domain.cutplan`` 的纯函数，脚本只负责构造情景与渲染报告。

运行：
    cd backend && python -m scripts.cut_reconcile_demo
或：
    python scripts/cut_reconcile_demo.py [--output-dir DIR]

产物写入仓库根目录 ``cut-output/``：cut-report.json 与 cut-report.md。
本脚本不连接数据库、不启动服务；它是规则的可复算演示与交接样例。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.domain import algorithm, cutplan, decision, handoff  # noqa: E402
from src.domain.contract import SAMPLE_FILE, Parameters  # noqa: E402
from src.domain.fixture import sample_rows  # noqa: E402

CST = timezone(timedelta(hours=8))
SHIFT_DATE = "2026-12-02"
OUTPUT_DIR = Path(__import__("os").environ.get(
    "CUT_DEMO_OUTPUT", str(BACKEND_DIR.parent / "cut-output"),
)).expanduser()

# --- 固定班次时点（北京时间） ----------------------------------------------

def at(hour: int, minute: int = 0, second: int = 0) -> str:
    return datetime(2026, 12, 2, hour, minute, second, tzinfo=CST).isoformat()


T_APPROVED = at(8, 50)
T_READBACK = at(9, 0)
T_RECONCILE = at(11, 0)
T_REPORT = at(12, 0)

CUT_ORDER_NO = "QYD-C18-20261202-01"
CAPACITY = 9
ALREADY_CUT = 5  # 切样单前 5 块已裁；后 4 块为未裁余位


def dataset_checksum(rows: list[dict]) -> str:
    """与 ``src.services.datasets.prepare`` 完全一致的输入 SHA-256。"""
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()


def build_scenario() -> dict:
    """构造 c18 获批模型、切样单与复测/并发台账（全部确定性）。"""
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters(components=2))
    records = result["records"]
    checksum = dataset_checksum(rows)
    run_id = f"run-c18-pls-c2-{checksum[:8]}"

    baseline = handoff.plan(records, CAPACITY)
    assert len(baseline["items"]) == CAPACITY, "capacity=9 应排满 9 块"

    # 切样单：回读既有 capacity=9 轮转计划；前 ALREADY_CUT 块已开裁。
    cut_items = []
    for idx, item in enumerate(baseline["items"], start=1):
        entry = {
            "cut_no": f"{CUT_ORDER_NO}-Q{idx:02d}",
            "coupon_id": item["id"],
            "lot": item["lot"],
            "cover_format": item["cover_format"],
            "status": cutplan.ITEM_CUT if idx <= ALREADY_CUT else cutplan.ITEM_PLANNED,
        }
        if entry["status"] == cutplan.ITEM_CUT:
            entry["opened_at"] = at(9, 6 + 6 * (idx - 1))  # 09:06 / 09:12 / ... / 09:30
        cut_items.append(entry)

    cut_order = {
        "order_no": CUT_ORDER_NO,
        "capacity": CAPACITY,
        "readback_basis_note": "按切样单回读开裁依据：获批 release 的 artifact.records 与默认 components=2",
        "basis": {
            "run_id": run_id,
            "dataset_name": SAMPLE_FILE,
            "dataset_sha256": checksum,
            "components": 2,
            "model_metrics": result["metrics"],
            "handoff_gate": {"metric": "holdout_gap_mae_mm", "threshold": 0.70,
                             "observed": result["metrics"]["holdout_gap_mae_mm"], "approved": True},
            "planner": "src.domain.handoff.plan",
            "readback_at": T_READBACK,
            "handoff": decision.handoff(result),
        },
        "items": cut_items,
    }

    # 晚到复测记录（10:12–10:52 入账）。前三条更正三个留出批次各自的
    # 双项误差带越界对（每批恰好 1 对反弹误差 > 2.0°）；后两条分别
    # 把两块已裁项更正到所属版式包络之外，触发“失格扣有效数、名额批次不释放”。
    corrections = [
        {"record_id": "RET-20261202-01", "coupon_id": "coupon-01-02", "at": at(10, 12), "seq": 1,
         "corrected_rebound_deg": 12.90,
         "note": "留出批次 board-lot-01 晚到复测：合页反弹更正，误差对回到 2.0° 带内"},
        {"record_id": "RET-20261202-02", "coupon_id": "coupon-05-14", "at": at(10, 18), "seq": 2,
         "corrected_rebound_deg": 16.30,
         "note": "留出批次 board-lot-05 晚到复测：合页反弹更正，误差对回到带内"},
        {"record_id": "RET-20261202-03", "coupon_id": "coupon-09-13", "at": at(10, 26), "seq": 3,
         "corrected_rebound_deg": 15.70,
         "note": "留出批次 board-lot-09 晚到复测：合页反弹更正，误差对回到带内"},
        {"record_id": "RET-20261202-04", "coupon_id": "coupon-02-05", "at": at(10, 40), "seq": 4,
         "corrected_gap_mm": 3.72,
         "note": "已裁 Q03（精装硬封面 case_binding）复测缝隙更正为 3.72mm，超过 3.50mm 上限"},
        {"record_id": "RET-20261202-05", "coupon_id": "coupon-12-09", "at": at(10, 52), "seq": 5,
         "corrected_rebound_deg": 16.60,
         "note": "已裁 Q05（口袋本 pocket_book）复测反弹更正为 16.60°，超过 16.0° 上限"},
    ]

    # 合并台账的事件流（审批、回读、已裁开裁、复测入账）。
    ledger_events = [
        {"kind": cutplan.EVENT_APPROVAL, "at": T_APPROVED, "seq": 0, "ref": run_id,
         "detail": "reviewer 批准：holdout_gap_mae_mm=0.165908 ≤ 0.70"},
        {"kind": cutplan.EVENT_ORDER_READBACK, "at": T_READBACK, "seq": 100, "ref": CUT_ORDER_NO,
         "detail": "回读 capacity=9 切样单作为开裁依据"},
    ]
    for idx, item in enumerate(cut_items[:ALREADY_CUT], start=1):
        ledger_events.append({
            "kind": cutplan.EVENT_CUT_OPENED, "at": item["opened_at"], "seq": 100 + idx,
            "ref": item["cut_no"], "coupon_id": item["coupon_id"],
            "detail": f"已裁开裁：{item['cover_format']} / {item['lot']}",
        })
    for corr in corrections:
        ledger_events.append({
            "kind": cutplan.EVENT_RETEST, "at": corr["at"], "seq": corr["seq"],
            "ref": corr["record_id"], "coupon_id": corr["coupon_id"], "detail": corr["note"],
        })

    return {
        "rows": rows, "result": result, "records": records, "checksum": checksum, "run_id": run_id,
        "cut_order": cut_order, "corrections": corrections, "ledger_events": ledger_events,
        "baseline_plan": baseline,
    }


def build_recut_concurrency(scenario: dict, main_report: dict) -> list[dict]:
    """补裁阶段（11:20–11:45）复测与裁切并发的入账先后对账。

    主对账在 11:00 完成并给出 4 个余位的新排方案；补裁期间又有两条
    复测入账，分别落在两块新裁块开裁之前（其中一条与开裁同一时刻，
    以台账序号定先后）。这里用内核原语按各开裁时点回读更正状态并复判。
    """
    rows, records = scenario["rows"], scenario["records"]
    all_corrections = list(scenario["corrections"])
    replan_items = main_report["replan"]["new_items"]

    # 补裁期间的两条晚到复测（数值相对主对账有效量测做确定性微调，
    # 均不改变版式适配结论，用于演示并发判序而非再次失格）。
    tweak_specs = {
        "NEW-02": {"coupon": "coupon-03-06", "at": at(11, 24), "seq": 20,
                   "field": "rebound", "delta": +0.15,
                   "record_id": "RET-20261202-06",
                   "note": "补裁前复测微调：11:24 入账，早于 NEW-02 的 11:28 开裁"},
        "NEW-03": {"coupon": "coupon-07-07", "at": at(11, 35), "seq": 21,
                   "field": "gap", "delta": +0.10,
                   "record_id": "RET-20261202-07",
                   "note": "与 NEW-03 开裁同为 11:35:00；复测台账 seq=21 先于开裁 seq=22"},
    }
    recut_schedule = {"NEW-01": at(11, 20), "NEW-02": at(11, 28),
                      "NEW-03": at(11, 35), "NEW-04": at(11, 42)}
    extra_events = []
    concurrency_rows = []

    for item in replan_items:
        new_no = item["new_cut_no"]
        opened_at = recut_schedule[new_no]
        extra = None
        spec = tweak_specs.get(new_no)
        if spec:
            cid, post_at, seq = spec["coupon"], spec["at"], spec["seq"]
            base_coupon = next(c for c in main_report["coupons"] if c["id"] == cid)
            if spec["field"] == "rebound":
                value = round(base_coupon["effective_rebound_deg"] + spec["delta"], 2)
                corr = {"record_id": spec["record_id"], "coupon_id": cid,
                        "at": post_at, "seq": seq, "corrected_rebound_deg": value,
                        "note": spec["note"]}
            else:
                value = round(base_coupon["effective_gap_mm"] + spec["delta"], 3)
                corr = {"record_id": spec["record_id"], "coupon_id": cid,
                        "at": post_at, "seq": seq, "corrected_gap_mm": value,
                        "note": spec["note"]}
            all_corrections.append(corr)
            extra = corr
            extra_events.append({"kind": cutplan.EVENT_RETEST, "at": post_at, "seq": seq,
                                 "ref": corr["record_id"], "coupon_id": cid, "detail": spec["note"]})
        cut_seq = 22 if new_no == "NEW-03" else 30 + int(new_no[-2:])
        extra_events.append({"kind": cutplan.EVENT_CUT_OPENED, "at": opened_at, "seq": cut_seq,
                            "ref": new_no, "coupon_id": item["coupon_id"],
                            "detail": f"余位补裁开裁：{item['cover_format']} / {item['lot']}"})

        state_at_open = cutplan.build_error_pairs(rows, records, all_corrections, at=opened_at)
        coupon_at_open = next(c for c in state_at_open["coupons"] if c["id"] == item["coupon_id"])
        fit_at_open = cutplan.format_fit(
            coupon_at_open["effective_gap_mm"], coupon_at_open["effective_rebound_deg"],
            coupon_at_open["board_mm"], item["cover_format"], cutplan.CutPolicy(),
        )
        if extra and extra["at"] == opened_at:
            ordering = "same_timestamp_ledger_seq_decides_retest_first"
        elif extra:
            ordering = "retest_first_by_ledger_order"
        else:
            ordering = "no_concurrent_retest"
        concurrency_rows.append({
            "new_cut_no": new_no,
            "coupon_id": item["coupon_id"],
            "lot": item["lot"],
            "cover_format": item["cover_format"],
            "opened_at": opened_at,
            "retest_record": extra["record_id"] if extra else None,
            "retest_posted_at": extra["at"] if extra else None,
            "ordering": ordering,
            "corrections_effective_at_open": coupon_at_open["corrections_applied"],
            "fit_at_open": {
                "fits": fit_at_open["fits"], "fit_margin": fit_at_open["fit_margin"],
                "effective": fit_at_open["effective"], "failure_reasons": fit_at_open["failure_reasons"],
            },
            "basis_decision": "按入账先后以更正后依据开裁，复判仍达标，凭补裁单确认"
            if fit_at_open["fits"] else "开裁依据含未决更正，转复核重排",
        })

    merged = cutplan.merge_ledger(scenario["ledger_events"] + extra_events)
    cutoff = cutplan.to_utc(at(11, 0))
    recut_ledger = [e for e in merged if (cutplan.to_utc(e["at"]) or cutoff) >= cutoff]
    return {"rows": concurrency_rows, "ledger": recut_ledger, "extra_corrections": all_corrections[5:]}


def build_report(output_dir: Path | None = None) -> dict:
    scenario = build_scenario()
    policy = cutplan.CutPolicy()
    main_report = cutplan.reconcile_shift(
        scenario["rows"], scenario["records"], scenario["cut_order"],
        scenario["corrections"], scenario["ledger_events"],
        policy=policy, remaining_slots=CAPACITY - ALREADY_CUT, as_of=T_RECONCILE,
    )
    # 主对账 as_of=11:00：折叠时点过滤掉 11:00 之后事件（本情景主更正均在 10:52 前）。
    concurrency = build_recut_concurrency(scenario, main_report)
    # 更正前的版式包络矩阵，用于对照晚到复测对 90% 判定的影响。
    original_pairs = cutplan.build_error_pairs(scenario["rows"], scenario["records"], None)
    envelope_original = cutplan.lot_format_envelope_matrix(original_pairs, policy)

    report = {
        "title": "梧岫装订 c18 切样单复测对账与版式覆盖最大化演练报告",
        "scenario": f"{SAMPLE_FILE} · 2026-12-02 白班（+08:00）确定性演练",
        "generated_at": T_REPORT,
        "data_basis": {
            "sample_file": SAMPLE_FILE,
            "fixture_seed": 76919,
            "rows": len(scenario["rows"]),
            "lots": sorted({r["lot"] for r in scenario["rows"]}),
            "model": {"name": "PLSRegression", "components": 2, "scale": True},
            "dataset_sha256": scenario["checksum"],
            "approved_run_id": scenario["run_id"],
            "metrics": scenario["result"]["metrics"],
            "approval": scenario["cut_order"]["basis"]["handoff_gate"],
        },
        "rule_parameters": {
            "lot_valid_ratio": ">= 90% (exact integer compare passed*10 >= 9*n; n=15 -> >=14)",
            "dual_error_bands": {"gap_mm": policy.gap_error_band_mm,
                                 "rebound_deg": policy.rebound_error_band_deg},
            "format_envelopes": [
                {"format": f, "gap_limit_mm": g, "rebound_limit_deg": r, "min_board_mm": t}
                for f, g, r, t in cutplan.FORMATS
            ],
            "one_cut_per_lot": True,
            "capacity": CAPACITY,
            "already_cut": ALREADY_CUT,
            "remaining_slots": CAPACITY - ALREADY_CUT,
            "ordering_rule": "merge ledger by (at UTC, seq, original index); equal timestamp -> ledger posting sequence",
        },
        "model_error_overview": {
            "holdout_lots": scenario["result"]["diagnostics"]["holdout_lots"],
            "holdout_coupons": scenario["result"]["diagnostics"]["holdout_coupons"],
        },
        "lot_gates": main_report["lot_gates"],
        "envelope_crosscheck": main_report["envelope_matrix"],
        "envelope_crosscheck_original": envelope_original,
        "ledger": main_report["ledger"],
        "cut_order_readback": {
            "order_no": scenario["cut_order"]["order_no"],
            "capacity": CAPACITY,
            "basis": scenario["cut_order"]["basis"],
            "items": main_report["cut_order_items"],
            "summary": main_report["reconciliation"],
        },
        "replan": main_report["replan"],
        "final_plan": main_report["final_plan"],
        "recut_concurrency": concurrency,
        "reproducibility": {
            "kernel": "src.domain.cutplan (pure functions, no DB/network)",
            "demo": "backend/scripts/cut_reconcile_demo.py",
            "tests": "backend/tests/test_cut_domain.py",
        },
    }
    report["conclusion"] = build_conclusion(report, concurrency)
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "cut-report.json").write_text(
            cutplan.dumps_report(report), encoding="utf-8",
        )
        (output_dir / "cut-report.md").write_text(render_markdown(report), encoding="utf-8")
    return report


def build_conclusion(report: dict, concurrency: dict) -> dict:
    fp = report["final_plan"]
    rec = report["cut_order_readback"]["summary"]
    rp = report["replan"]
    disq_nos = [d["cut_no"] for d in rec["disqualified_items"]]
    new_desc = "、".join(
        f"`{x['new_cut_no']}`→{x['cover_format']}(`{x['coupon_id']}`/{x['lot']},m={x['fit_margin']:+.4f})"
        for x in rp["new_items"]
    )
    return {
        "held_lots_valid_after_retests": report["lot_gates"]["valid_held_lots"],
        "frozen_cut": fp["frozen_cut"],
        "frozen_valid": rec["valid_cut_count"],
        "frozen_disqualified_deducted": rec["disqualified_count"],
        "disqualified": rec["disqualified_items"],
        "remaining_slots_filled": rp["slots_filled"],
        "new_cuts": [
            {"new_cut_no": c["new_cut_no"], "coupon_id": c["coupon_id"], "lot": c["lot"],
             "cover_format": c["cover_format"], "fit_margin": c["fit_margin"]}
            for c in rp["new_items"]
        ],
        "formats_with_valid_specimen_final": fp["covered_formats"],
        "format_valid": fp["format_valid"],
        "objective": rp["objective"],
        "recut_concurrency_confirmed": [
            row["new_cut_no"] for row in concurrency["rows"] if row["fit_at_open"]["fits"]
        ],
        "statement": (
            f"三条留出批次 {('、'.join('`'+x+'`' for x in report['lot_gates']['valid_held_lots']))} "
            f"经复测更正后双项误差对达标率均为 15/15（≥九成），均为有效试样批次；"
            f"已裁 {fp['frozen_cut']} 块中 {rec['disqualified_count']} 块"
            f"（{('、'.join('`'+x+'`' for x in disq_nos))}）经晚到复测更正后失格，"
            f"仍占原版式名额与纸板批次、有效数扣减为 {rec['valid_cut_count']}；"
            f"余下 {rp['remaining_slots']} 个名额在未占用批次中精确重排，"
            f"新排 {rp['slots_filled']} 块（{new_desc}），最终有有效试样的版式为 "
            f"{('、'.join('`'+f+'`' for f in fp['covered_formats']))}（三种版式全部覆盖，达到上限 3）；"
            f"补裁并发 {len(concurrency['rows'])} 单按入账先后回读开裁依据，全部凭更正后依据确认。"
        ),
    }


# --- Markdown 渲染 ----------------------------------------------------------

def _hhmm(iso_text: str | None) -> str:
    if not iso_text:
        return "—"
    moment = datetime.fromisoformat(iso_text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(CST).strftime("%H:%M:%S")


def _fmt_ids(ids: list[str]) -> str:
    return "、".join(f"`{x}`" for x in ids) if ids else "—"


def render_markdown(report: dict) -> str:
    lines: list[str] = []
    add = lines.append
    add(f"# {report['title']}")
    add("")
    add(f"- 情景：{report['scenario']}")
    db = report["data_basis"]
    add(f"- 数据：`{db['sample_file']}`（fixture 种子 {db['fixture_seed']}，{db['rows']} 行 / "
        f"{len(db['lots'])} 批次）；输入 SHA-256 `{db['dataset_sha256'][:16]}…`")
    m = db["metrics"]
    add(f"- 获批模型：PLS(components={db['model']['components']})，"
        f"留出缝隙 MAE **{m['holdout_gap_mae_mm']:.6f} mm** ≤ 0.70，"
        f"回弹 MAE {m['holdout_rebound_mae_deg']:.6f}°；run `{db['approved_run_id']}` 已批准")
    rp_ = report["rule_parameters"]
    add(f"- 批次有效口径：{rp_['lot_valid_ratio']}；双项误差带 缝隙 ≤ "
        f"{rp_['dual_error_bands']['gap_mm']} mm、反弹 ≤ {rp_['dual_error_bands']['rebound_deg']}°")
    add(f"- 版式包络：" + "；".join(
        f"{e['format']}（缝隙≤{e['gap_limit_mm']}，反弹≤{e['rebound_limit_deg']}，板厚≥{e['min_board_mm']}）"
        for e in rp_["format_envelopes"]))
    add(f"- 名额：切样单容量 {rp_['capacity']}，已裁 {rp_['already_cut']}，余下可重排 {rp_['remaining_slots']}；每批限裁一块")
    add("")

    add("## 1. 留出批次的成对误差与九成达标判定")
    add("")
    add("误差对方向为 `有效实测(含复测更正) − 获批预测`；成对加回 "
        "`预测 + 误差` 恢复当前有效口径的缝隙/回弹。每批 15 对，至少 14 对双项同时在带内。")
    add("")
    add("| 留出批次 | 供应点 | 双项达标对 | 达标率 | 所需最少 | 有效试样 | 未达标误差对 |")
    add("|---|---|---|---|---|---|---|")
    for lot_id, info in report["lot_gates"]["lots"].items():
        if not info["held_out"]:
            continue
        failed = "、".join(
            f"`{f['id']}`(Δg={f['abs_error_gap_mm']},Δr={f['abs_error_rebound_deg']})"
            for f in info["failed_pairs"]
        ) or "—"
        add(f"| `{lot_id}` | {info['supplier']} | {info['dual_pass_count']}/15 "
            f"| {info['pass_ratio']*100:.1f}% | {info['required_pass_count']} "
            f"| {'✅ 有效' if info['valid_specimen_batch'] else '⛔ 无效'} | {failed} |")
    add("")
    add("复测更正后的三条留出批次均为 15/15。更正明细见台账与第 3 节。")
    add("")

    add("## 2. 版式包络口径交叉核对（加回值 vs 各版式试验包络）")
    add("")
    add("若把“两项达标”直接按版式包络解释，下表为复测更正**后**有效加回值的 90% 双项达标对数"
        "（仅缝隙+反弹两项；板厚在选块时作为第三条件）；单元格括号给出更正前计数，"
        "可对照晚到复测的影响。主结论采用题面“误差对”口径，本矩阵保证两种解释均可复算：")
    add("")
    add("| 批次 | flush_album | pocket_book | case_binding |")
    add("|---|---|---|---|")
    orig_matrix = report.get("envelope_crosscheck_original", {}).get("matrix", {})
    for lot_id, mat in report["envelope_crosscheck"]["matrix"].items():
        if not mat["held_out"]:
            continue
        cells = []
        for f in cutplan.FORMAT_KEYS:
            cell = mat["formats"][f]
            orig_count = orig_matrix.get(lot_id, {}).get("formats", {}).get(f, {}).get(
                "dual_pass_count", cell["dual_pass_count"])
            mark = "✅" if cell["valid_at_90pct"] else "·"
            change = "" if orig_count == cell["dual_pass_count"] else f"（更正前 {orig_count}）"
            cells.append(f"{cell['dual_pass_count']}/15{mark}{change}")
        add(f"| `{lot_id}` | {cells[0]} | {cells[1]} | {cells[2]} |")
    add("")

    add("## 3. 入账台账（复测与裁切并发按入账先后排序）")
    add("")
    add("| 序号 | 时间(+08) | 事件 | 单据/记录 | 样块 | 说明 |")
    add("|---|---|---|---|---|---|")
    for e in report["ledger"]:
        add(f"| {e['ledger_index']} | {_hhmm(e['at'])} | `{e['kind']}` | `{e['ref']}` "
            f"| {e['coupon_id'] or '—'} | {e['detail']} |")
    add("")

    add("## 4. 切样单回读与已裁冻结对账")
    add("")
    add(f"回读单据 `{report['cut_order_readback']['order_no']}`，开裁依据 run "
        f"`{report['cut_order_readback']['basis']['run_id']}`（SHA-256 "
        f"`{report['cut_order_readback']['basis']['dataset_sha256'][:16]}…`，components=2）。"
        "已裁条目冻结原版式名额与纸板批次；晚到复测更正后重判有效性，失格扣减有效数但不释放占用。")
    add("")
    add("| 切样单号 | 状态 | 样块 | 批次 | 版式 | 更正后裕度 | 最终有效 | 失格原因 | 并发先后判定 |")
    add("|---|---|---|---|---|---|---|---|---|")
    for i in report["cut_order_readback"]["items"]:
        order = i["ordering"]["verdict"] if i["ordering"] else "—"
        reasons = "、".join(i["failure_reasons"]) or "—"
        valid = "✅" if i["valid_after_correction"] else "⛔ 失格"
        add(f"| `{i['cut_no']}` | {i['status']} | `{i['coupon_id']}` | `{i['lot']}` "
            f"| {i['cover_format']} | {i['fit_margin']:+.4f} | {valid} | {reasons} | `{order}` |")
    add("")
    s = report["cut_order_readback"]["summary"]
    add(f"对账汇总：已裁 **{s['cut_count']}** 块，有效 **{s['valid_cut_count']}** 块，"
        f"失格扣减 **{s['disqualified_count']}** 块（{_fmt_ids([d['cut_no'] for d in s['disqualified_items']])}）；"
        f"已裁批次占用 {_fmt_ids(s['cut_lots_occupied'])}；"
        f"冻结有效覆盖版式 {_fmt_ids(s['frozen_covered_formats'])}。")
    add("")

    add("## 5. 余下名额重排：版式覆盖最大化（每批限裁一块）")
    add("")
    rp_ = report["replan"]
    add(f"可用余位 {rp_['remaining_slots']}，DP 精确分配新排 **{rp_['slots_filled']}** 块"
        f"（未填满 {rp_['slots_unfilled']}）；目标 "
        f"`(有效版式数={rp_['objective']['covered_format_count']}, "
        f"新排块数={rp_['objective']['assigned_new_count']}, "
        f"裕度和={rp_['objective']['total_fit_margin']})`。"
        f"已裁占用批次 {_fmt_ids(s['cut_lots_occupied'])} 不再参与；每批至多一块。")
    add("")
    add("| 新裁单号 | 样块 | 批次 | 版式 | 三项最小裕度 | 留出批次门槛 | 复测依据 |")
    add("|---|---|---|---|---|---|---|")
    for c in rp_["new_items"]:
        gate = "90% 通过" if c["validation_lot"] else "训练批次（模型拟合批）"
        corr = "、".join(c["corrections_applied"]) or "原始量测/加回一致"
        add(f"| `{c['new_cut_no']}` | `{c['coupon_id']}` | `{c['lot']}` | {c['cover_format']} "
            f"| {c['fit_margin']:+.4f} | {gate} | {corr} |")
    add("")
    add("版式覆盖明细：")
    add("")
    add("| 版式 | 冻结有效切单 | 新排切单 | 是否有有效试样 |")
    add("|---|---|---|---|")
    for f in cutplan.FORMAT_KEYS:
        d = rp_["coverage_detail"][f]
        add(f"| {f} | {', '.join('`'+x+'`' for x in d['frozen_valid_cut_nos']) or '—'} "
            f"| {', '.join('`'+x+'`' for x in d['new_cut_nos']) or '—'} "
            f"| {'✅ 是' if d['has_valid_specimen'] else '⛔ 否'} |")
    add("")

    add("## 6. 补裁并发回读（复测与裁切按入账先后）")
    add("")
    add("| 补裁单 | 样块/批次/版式 | 开裁(+08) | 并发复测 | 入账 vs 开裁 | 开裁时复判 | 处置 |")
    add("|---|---|---|---|---|---|---|")
    for row in report["recut_concurrency"]["rows"]:
        ret = f"`{row['retest_record']}` @{_hhmm(row['retest_posted_at'])}" if row["retest_record"] else "—"
        fit = "✅ 达标" if row["fit_at_open"]["fits"] else "⛔ 不达标"
        add(f"| `{row['new_cut_no']}` | `{row['coupon_id']}`/`{row['lot']}`/{row['cover_format']} "
            f"| {_hhmm(row['opened_at'])} | {ret} | `{row['ordering']}` "
            f"| {fit}（裕度 {row['fit_at_open']['fit_margin']:+.4f}） | {row['basis_decision']} |")
    add("")
    add("补裁阶段台账（11:00 后）：")
    add("")
    add("| 序号 | 时间(+08) | 事件 | 单据 | 样块 |")
    add("|---|---|---|---|---|")
    for e in report["recut_concurrency"]["ledger"]:
        add(f"| {e['ledger_index']} | {_hhmm(e['at'])} | `{e['kind']}` | `{e['ref']}` | {e['coupon_id'] or '—'} |")
    add("")

    add("## 7. 最终结论")
    add("")
    c = report["conclusion"]
    add(f"- 有效留出批次：{_fmt_ids(c['held_lots_valid_after_retests'])}"
        "（每个批次 ≥90% 误差对双项达标）。")
    add(f"- 已裁冻结 {c['frozen_cut']} 块：有效 {c['frozen_valid']}，"
        f"失格扣减 {c['frozen_disqualified_deducted']}"
        f"（{_fmt_ids([d['cut_no'] for d in c['disqualified']])}）；失格块仍占原版式名额与纸板批次。")
    add(f"- 余位重排新裁 {c['remaining_slots_filled']} 块："
        + "、".join(f"`{x['new_cut_no']}`→{x['cover_format']}(`{x['coupon_id']}`/{x['lot']},"
                    f"m={x['fit_margin']:+.4f})" for x in c["new_cuts"]))
    add(f"- 最终有有效试样的版式：**{_fmt_ids(c['formats_with_valid_specimen_final'])}**"
        f"（三种版式全覆盖，覆盖率 {len(c['formats_with_valid_specimen_final'])}/3，为该名额下的最大值）。")
    add(f"- 补裁并发 {len(c['recut_concurrency_confirmed'])} 单按入账先后回读依据并确认："
        f"{_fmt_ids(c['recut_concurrency_confirmed'])}。")
    add("")
    add(f"> {c['statement']}")
    add("")
    add("> 本报告由 `backend/scripts/cut_reconcile_demo.py` 调用 `src.domain.cutplan` 确定性生成；"
        "规则测试见 `backend/tests/test_cut_domain.py`，可 `cd backend && python -m pytest tests/` 复算。")
    add("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="c18 切样单复测对账演练")
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR), help="报告输出目录")
    args = parser.parse_args(argv)
    output_dir = Path(args.output_dir)
    report = build_report(output_dir)

    c = report["conclusion"]
    print("== 梧岫 c18 切样单复测对账演练 ==")
    print(f"获批模型缝隙 MAE={report['data_basis']['metrics']['holdout_gap_mae_mm']:.6f} "
          f"(门槛 0.70)，run={report['data_basis']['approved_run_id']}")
    print(f"留出批次有效: {c['held_lots_valid_after_retests']}")
    ro = report["cut_order_readback"]["summary"]
    print(f"已裁 {ro['cut_count']}：有效 {ro['valid_cut_count']}，失格扣减 {ro['disqualified_count']} "
          f"{[d['cut_no'] for d in ro['disqualified_items']]}")
    rp = report["replan"]
    print(f"余位 {rp['remaining_slots']} 重排 {rp['slots_filled']} 块；"
          f"目标 {rp['objective']}")
    print(f"最终有效版式 {c['formats_with_valid_specimen_final']}")
    print(f"补裁并发确认 {c['recut_concurrency_confirmed']}")
    print(f"产物: {output_dir / 'cut-report.json'}")
    print(f"      {output_dir / 'cut-report.md'}")

    # 硬断言：演练情景必须满足题面关键结论，防止脚本/内核漂移。
    assert report["lot_gates"]["valid_held_lots"] == [
        "board-lot-01", "board-lot-05", "board-lot-09"]
    assert ro["disqualified_count"] == 2
    assert rp["slots_filled"] == 4
    assert report["final_plan"]["covered_formats"] == [
        "flush_album", "pocket_book", "case_binding"]
    assert all(row["fit_at_open"]["fits"] for row in report["recut_concurrency"]["rows"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
