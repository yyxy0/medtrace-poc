from datetime import datetime, timezone
from typing import List
import uuid
from fastapi import FastAPI, Header, HTTPException
from app.models import (
    ConsentGrantRequest,
    ConsentRecord,
    ConsentStatus,
    DoseEventRequest,
    DoseEventResponse,
    ExchangeRequest,
    ExchangeResponse,
    MedicationEntry,
)
from app.pipeline import check_consent, process_partner_exchange
from app.store import db

app = FastAPI(
    title="MedTrace Core & Integration Platform POC",
    version="1.0.0",
    description="Python FastAPI POC implementing BR-01 to BR-16, OpenAPI 3.1 contracts, and Event Outbox.",
)


@app.post("/v1/exchanges", response_model=ExchangeResponse, status_code=202)
def submit_exchange(
    req: ExchangeRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
):
    if idempotency_key in db.idempotency_keys:
        return db.idempotency_keys[idempotency_key]

    try:
        response = process_partner_exchange(req)
        db.idempotency_keys[idempotency_key] = response
        return response
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "AUDIT_UNAVAILABLE", "message": str(exc), "correlation_id": "corr-err"},
        )


@app.get("/v1/exchanges/{exchange_id}")
def get_exchange_status(exchange_id: str):
    if exchange_id not in db.exchanges:
        raise HTTPException(status_code=404, detail="Exchange not found")
    return db.exchanges[exchange_id]


@app.get("/v1/patients/{mt_patient_id}/medications", response_model=List[MedicationEntry])
def get_reconciled_medications(mt_patient_id: str, requester_id: str = "clinician-01"):
    # Enforce consent check on clinical read (BR-03, BR-06)
    if not check_consent(mt_patient_id, requester_id, "clinical_read") and requester_id != mt_patient_id:
        raise HTTPException(status_code=403, detail="Consent not granted for clinical read")

    db.append_audit(
        actor_id=requester_id,
        action="medications.read",
        entity_ref=mt_patient_id,
        outcome="allowed",
        correlation_id=f"corr-{uuid.uuid4().hex[:8]}",
        mt_patient_id=mt_patient_id,
    )
    return [m for m in db.medication_entries if m.mt_patient_id == mt_patient_id]


@app.post("/v1/schedules/{schedule_id}/dose-events", response_model=DoseEventResponse, status_code=201)
def log_dose_event(
    schedule_id: str,
    payload: DoseEventRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
):
    if schedule_id not in db.reminder_schedules:
        raise HTTPException(status_code=404, detail="Reminder schedule not found")

    if idempotency_key in db.idempotency_keys:
        saved = db.idempotency_keys[idempotency_key]
        if saved["scheduled_at"] != payload.scheduled_at or saved["dose_status"] != payload.dose_status:
            raise HTTPException(status_code=409, detail="Idempotency-Key reused with conflicting payload")
        return DoseEventResponse(**saved)

    schedule = db.reminder_schedules[schedule_id]
    now = datetime.now(timezone.utc)
    event_record = {
        "dose_event_id": f"dose-{uuid.uuid4().hex[:8]}",
        "schedule_id": schedule_id,
        "scheduled_at": payload.scheduled_at,
        "dose_status": payload.dose_status,
        "logged_at": now,
    }
    db.dose_events[event_record["dose_event_id"]] = event_record
    db.idempotency_keys[idempotency_key] = event_record

    # Publish AsyncAPI dose.logged.v1 event
    db.published_events.append(
        {
            "event_id": str(uuid.uuid4()),
            "event_type": "dose.logged.v1",
            "schema_version": 1,
            "occurred_at": now.isoformat(),
            "correlation_id": f"corr-{uuid.uuid4().hex[:8]}",
            "mt_patient_id": schedule["mt_patient_id"],
            "data": {
                **event_record,
                "scheduled_at": payload.scheduled_at.isoformat(),
                "logged_at": now.isoformat(),
            },
        }
    )

    return DoseEventResponse(**event_record)


@app.post("/v1/consents", response_model=ConsentRecord, status_code=201)
def grant_consent(req: ConsentGrantRequest):
    consent_id = f"cons-{uuid.uuid4().hex[:6]}"
    record = ConsentRecord(
        consent_id=consent_id,
        mt_patient_id=req.mt_patient_id,
        grantee_id=req.grantee_id,
        scope=req.scope,
        status=ConsentStatus.GRANTED,
        granted_at=datetime.now(timezone.utc),
    )
    db.consents[consent_id] = record
    return record


@app.patch("/v1/consents/{consent_id}", response_model=ConsentRecord)
def revoke_consent(consent_id: str):
    if consent_id not in db.consents:
        raise HTTPException(status_code=404, detail="Consent not found")
    record = db.consents[consent_id]
    record.status = ConsentStatus.REVOKED
    record.revoked_at = datetime.now(timezone.utc)
    return record