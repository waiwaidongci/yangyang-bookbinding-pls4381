"""切样单对账接口的 HTTP 契约测试（依赖覆盖鉴权，不启动数据库/Redis）。"""

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.security import current_user


@pytest.fixture()
def client():
    app.dependency_overrides[current_user] = lambda: {
        "id": "00000000-0000-0000-0000-000000000001",
        "username": "analyst", "role": "analyst",
    }
    yield TestClient(app)
    app.dependency_overrides.clear()


def _safe_payload():
    obs = {
        "id": "c1", "supplier": "SUP", "lot": "L1", "board_mm": 2.6,
        "moisture_pct": 6.6, "bend_n": 33.0, "warp_mm": 2.5,
        "grain_delta_n": 11.0, "absorb_s": 50.0,
        "prototype_gap_mm": 2.5, "hinge_rebound_deg": 16.0,
    }
    rec = {
        "id": "c1", "lot": "L1", "supplier": "SUP", "board_mm": 2.6,
        "predicted_gap_mm": 3.0, "predicted_rebound_deg": 17.0,
        "validation_lot": True, "review": False, "outside_fit_ranges": False,
    }
    cut_order = {
        "order_no": "ORD-TEST", "capacity": 1,
        "basis": {"run_id": "run-test", "dataset_sha256": "a" * 64, "components": 2},
        "items": [{
            "cut_no": "Q1", "coupon_id": "c1", "lot": "L1",
            "cover_format": "case_binding", "status": "cut",
            "opened_at": "2026-12-02T09:00:00+08:00",
        }],
    }
    return {"observations": [obs], "model_records": [rec], "cut_order": cut_order}


def test_workflow_lists_cut_reconciliation_block():
    # 不进入 TestClient 上下文，避免触发需要数据库/JWT 的 lifespan 启动。
    resp = TestClient(app).get("/api/workflow")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cut_reconciliation"]["route"] == "/api/cut-reconciliation/report"
    assert len(body["cut_reconciliation"]["formats"]) == 3


def test_rules_endpoint_returns_parameters(client):
    resp = client.get("/api/cut-reconciliation/rules")
    assert resp.status_code == 200
    body = resp.json()
    assert body["lot_valid_ratio"] == 0.9
    assert body["gap_error_band_mm"] == 0.7
    assert body["rebound_error_band_deg"] == 2.0
    assert [f["cover_format"] for f in body["formats"]] == [
        "flush_album", "pocket_book", "case_binding"]


def test_report_endpoint_returns_reconciliation(client):
    resp = client.post("/api/cut-reconciliation/report", json=_safe_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["final_plan"]["covered_formats"] == ["case_binding"]
    assert body["final_plan"]["valid_items"] == 1
    assert body["lot_gates"]["lots"]["L1"]["valid_specimen_batch"] is True
    assert body["cut_order_items"][0]["valid_after_correction"] is True


def test_report_endpoint_maps_rule_error_to_422(client):
    payload = _safe_payload()
    payload["corrections"] = [{
        "record_id": "R1", "coupon_id": "ghost",
        "at": "2026-12-02T10:00:00+08:00", "corrected_gap_mm": 2.0,
    }]
    resp = client.post("/api/cut-reconciliation/report", json=payload)
    assert resp.status_code == 422
    assert resp.json()["code"] == "correction_unknown_coupon"


def test_report_endpoint_maps_lot_double_cut_to_409(client):
    payload = _safe_payload()
    payload["cut_order"]["items"].append(dict(payload["cut_order"]["items"][0],
                                               cut_no="Q2", coupon_id="c1"))
    resp = client.post("/api/cut-reconciliation/report", json=payload)
    assert resp.status_code == 409
    assert resp.json()["code"] == "lot_double_cut"


def test_report_endpoint_requires_authentication():
    # 不覆盖依赖、不带令牌：现有鉴权在缺凭据时直接 401（不触碰数据库）。
    resp = TestClient(app).post("/api/cut-reconciliation/report", json=_safe_payload())
    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


def test_report_endpoint_rejects_unknown_policy_field(client):
    payload = _safe_payload()
    payload["policy"] = {"gate_basis": "bogus"}
    resp = client.post("/api/cut-reconciliation/report", json=payload)
    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_policy"
