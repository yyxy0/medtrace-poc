import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.store import db

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
    db.reset()
    yield


def test_case_1_prescription_and_pharmacy_fill_reconciliation():
    """Verification Case 1 (Section 6.9): Prescription + Pharmacy Fill -> Reconciled List + Audit Trail."""
    rx_res = client.post(
        "/v1/exchanges",
        headers={"Idempotency-Key": "key-rx-01"},
        json={
            "partner_id": "hosp-qc-01",
            "source_record_id": "src-rx-100",
            "local_patient_id": "HOSP-9981",
            "record_type": "prescription",
            "payload": {
                "prescription_id": "rx-900",
                "medication": "Atorvastatin",
                "dosage": "20mg once daily",
            },
        },
    )
    assert rx_res.status_code == 202
    assert rx_res.json()["status"] == "completed"

    fill_res = client.post(
        "/v1/exchanges",
        headers={"Idempotency-Key": "key-fill-01"},
        json={
            "partner_id": "pharm-mercury-01",
            "source_record_id": "src-fill-100",
            "local_patient_id": "PHARM-4421",
            "patient_demographics": {"full_name": "Juan Dela Cruz", "birth_date": "1985-04-12"},
            "record_type": "fill",
            "payload": {"prescription_id": "rx-900", "fill_status": "filled"},
        },
    )
    assert fill_res.status_code == 202
    assert fill_res.json()["status"] == "completed"

    # Verify reconciled medication list shows filled status
    meds = client.get("/v1/patients/mt-pat-1001/medications?requester_id=mt-pat-1001").json()
    assert len(meds) == 1
    assert meds[0]["medication"] == "Atorvastatin"
    assert meds[0]["fill_status"] == "filled"
    assert len(db.audit_log) >= 4


def test_case_2_uncertain_patient_match_held():
    """Verification Case 2 (BR-02): Uncertain patient match is held for review and never auto-merged."""
    res = client.post(
        "/v1/exchanges",
        headers={"Idempotency-Key": "key-uncertain-01"},
        json={
            "partner_id": "hosp-qc-01",
            "source_record_id": "src-999",
            "local_patient_id": "UNKNOWN-777",
            "patient_demographics": {"full_name": "Juan D. Cruz", "birth_date": "1985-04-12"},
            "record_type": "lab_result",
            "payload": {"test": "HbA1c", "value": "6.4%"},
        },
    )
    assert res.status_code == 202
    body = res.json()
    assert body["status"] == "held"
    assert body["reason_code"] == "UNCERTAIN_PATIENT_MATCH"
    assert len(db.health_records) == 0


def test_case_3_revoked_consent_blocks_exchange():
    """Verification Case 3 (BR-03, BR-04): Revoking consent immediately blocks subsequent exchanges."""
    revoke = client.patch("/v1/consents/cons-001")
    assert revoke.status_code == 200

    res = client.post(
        "/v1/exchanges",
        headers={"Idempotency-Key": "key-revoked-01"},
        json={
            "partner_id": "hosp-qc-01",
            "source_record_id": "src-102",
            "local_patient_id": "HOSP-9981",
            "record_type": "visit",
            "payload": {"notes": "Follow-up consultation"},
        },
    )
    assert res.status_code == 202
    assert res.json()["status"] == "rejected"
    assert res.json()["reason_code"] == "CONSENT_DENIED_OR_MISSING"


def test_case_4_idempotent_dose_logging():
    """Verification Case 4 (Section 6.6): Duplicate dose requests return identical result without duplicate rows."""
    payload = {"scheduled_at": "2026-12-05T08:00:00Z", "dose_status": "taken"}
    r1 = client.post(
        "/v1/schedules/sched-501/dose-events",
        headers={"Idempotency-Key": "dose-idem-1"},
        json=payload,
    )
    r2 = client.post(
        "/v1/schedules/sched-501/dose-events",
        headers={"Idempotency-Key": "dose-idem-1"},
        json=payload,
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["dose_event_id"] == r2.json()["dose_event_id"]
    assert len(db.dose_events) == 1


def test_case_5_audit_service_unavailable_blocks_write():
    """Verification Case 5 (BR-08): If Audit Service is unavailable, protected operations fail closed."""
    db.audit_service_available = False
    res = client.post(
        "/v1/exchanges",
        headers={"Idempotency-Key": "key-audit-down"},
        json={
            "partner_id": "hosp-qc-01",
            "source_record_id": "src-103",
            "local_patient_id": "HOSP-9981",
            "record_type": "visit",
            "payload": {"notes": "Should fail closed"},
        },
    )
    assert res.status_code == 503
    assert len(db.health_records) == 0