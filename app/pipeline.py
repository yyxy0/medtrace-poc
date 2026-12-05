from datetime import datetime, timezone
import uuid
from app.models import (
    ConsentStatus,
    ExchangeRequest,
    ExchangeResponse,
    ExchangeStatus,
    MedicationEntry,
    RecordType,
)
from app.store import db


def resolve_patient_identity(req: ExchangeRequest) -> tuple[str | None, str]:
    """
    Step 2 of BR-09: Patient Identity Service (BR-01, BR-02).
    Returns (mt_patient_id, match_status).
    Uncertain matches are held for staff review and never auto-merged.
    """
    link = db.patient_links.get((req.partner_id, req.local_patient_id))
    if link:
        return link["mt_patient_id"], link["match_status"]

    # Check demographic confidence
    full_name = req.patient_demographics.get("full_name", "").strip().lower()
    birth_date = req.patient_demographics.get("birth_date", "").strip()

    for mt_id, pdata in db.patients.items():
        if pdata["full_name"].lower() == full_name and pdata["birth_date"] == birth_date:
            db.patient_links[(req.partner_id, req.local_patient_id)] = {
                "mt_patient_id": mt_id,
                "match_status": "auto_matched",
            }
            return mt_id, "auto_matched"

    # Partial or uncertain match -> Hold for Staff Review Console (BR-02)
    return None, "uncertain"


def check_consent(mt_patient_id: str, grantee_id: str, scope: str) -> bool:
    """Step 3 of BR-09: Consent and Access Service check (BR-03, BR-04)."""
    for c in db.consents.values():
        if (
            c.mt_patient_id == mt_patient_id
            and c.grantee_id == grantee_id
            and c.scope == scope
            and c.status == ConsentStatus.GRANTED
        ):
            return True
    return False


def reconcile_medication(mt_patient_id: str, prescription_id: str, payload: dict) -> MedicationEntry:
    """
    Medication Service reconciliation (BR-10, BR-11):
    Flags duplicate therapy or dosage conflicts without overwriting clinician authority.
    """
    med_name = payload.get("medication", "Unknown Medication")
    dosage = payload.get("dosage", "")
    conflict_flag = False
    conflict_reason = None

    for existing in db.medication_entries:
        if existing.mt_patient_id == mt_patient_id and existing.status == "active":
            if existing.medication.lower() == med_name.lower():
                conflict_flag = True
                if existing.dosage.lower() != dosage.lower():
                    conflict_reason = f"Dosage conflict with active entry ({existing.dosage} vs {dosage})"
                else:
                    conflict_reason = f"Duplicate therapy detected for {med_name}"

    entry = MedicationEntry(
        entry_id=f"med-{uuid.uuid4().hex[:8]}",
        mt_patient_id=mt_patient_id,
        prescription_id=prescription_id,
        medication=med_name,
        dosage=dosage,
        status="active",
        conflict_flag=conflict_flag,
        conflict_reason=conflict_reason,
        reconciled_at=datetime.now(timezone.utc),
    )
    db.medication_entries.append(entry)

    if conflict_flag:
        db.published_events.append(
            {
                "event_id": str(uuid.uuid4()),
                "event_type": "medication.conflict_flagged.v1",
                "mt_patient_id": mt_patient_id,
                "data": {"entry_id": entry.entry_id, "reason": conflict_reason},
            }
        )

    return entry


def process_partner_exchange(req: ExchangeRequest) -> ExchangeResponse:
    """
    Executes the fixed BR-09 ingestion sequence:
    1. Canonical Mapping -> 2. Patient Matching -> 3. Consent Check -> 4. Audit Log -> 5. Shared Persistence
    """
    exchange_id = f"exc-{uuid.uuid4().hex[:8]}"
    correlation_id = f"corr-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()

    # Step 2: Patient Matching (BR-01, BR-02)
    mt_patient_id, match_status = resolve_patient_identity(req)
    if match_status == "uncertain" or not mt_patient_id:
        db.append_audit(
            actor_id=req.partner_id,
            action="exchange.ingest",
            entity_ref=exchange_id,
            outcome="held_uncertain_match",
            correlation_id=correlation_id,
        )
        result = ExchangeResponse(
            exchange_id=exchange_id,
            status=ExchangeStatus.HELD,
            reason_code="UNCERTAIN_PATIENT_MATCH",
            correlation_id=correlation_id,
        )
        db.exchanges[exchange_id] = {**result.model_dump(), "updated_at": now}
        return result

    # Step 3: Consent Verification (BR-03)
    if not check_consent(mt_patient_id, req.partner_id, "exchange_write"):
        db.append_audit(
            actor_id=req.partner_id,
            action="exchange.ingest",
            entity_ref=exchange_id,
            outcome="rejected_no_consent",
            correlation_id=correlation_id,
            mt_patient_id=mt_patient_id,
        )
        result = ExchangeResponse(
            exchange_id=exchange_id,
            status=ExchangeStatus.REJECTED,
            reason_code="CONSENT_DENIED_OR_MISSING",
            correlation_id=correlation_id,
            mt_patient_id=mt_patient_id,
        )
        db.exchanges[exchange_id] = {**result.model_dump(), "updated_at": now}
        return result

    # Step 4: Append-Only Audit Intent (BR-08) - blocks write if Audit Service is down
    audit_intent = db.append_audit(
        actor_id=req.partner_id,
        action=f"record.write.{req.record_type.value}",
        entity_ref=exchange_id,
        outcome="intent_authorized",
        correlation_id=correlation_id,
        mt_patient_id=mt_patient_id,
    )

    # Step 5: Persist to Owning Service Schema & Publish Outbox Event
    if req.record_type == RecordType.PRESCRIPTION:
        rx_id = req.payload.get("prescription_id", f"rx-{uuid.uuid4().hex[:6]}")
        existing_rx = db.prescriptions.get(rx_id)
        # Prevent stale source versions from overwriting newer state (Section 6.9)
        if existing_rx and existing_rx["source_version"] > req.source_version:
            db.append_audit(
                actor_id=req.partner_id,
                action="prescription.write",
                entity_ref=rx_id,
                outcome="ignored_stale_version",
                correlation_id=correlation_id,
                mt_patient_id=mt_patient_id,
            )
            result = ExchangeResponse(
                exchange_id=exchange_id,
                status=ExchangeStatus.REJECTED,
                reason_code="STALE_SOURCE_VERSION",
                correlation_id=correlation_id,
                mt_patient_id=mt_patient_id,
            )
            db.exchanges[exchange_id] = {**result.model_dump(), "updated_at": now}
            return result

        db.prescriptions[rx_id] = {
            "prescription_id": rx_id,
            "mt_patient_id": mt_patient_id,
            "partner_id": req.partner_id,
            "source_version": req.source_version,
            **req.payload,
        }
        reconcile_medication(mt_patient_id, rx_id, req.payload)
        db.published_events.append(
            {
                "event_id": str(uuid.uuid4()),
                "event_type": "prescription.issued.v1",
                "mt_patient_id": mt_patient_id,
                "correlation_id": correlation_id,
                "data": db.prescriptions[rx_id],
            }
        )

    elif req.record_type == RecordType.FILL:
        rx_id = req.payload.get("prescription_id")
        if rx_id and rx_id in db.prescriptions:
            db.prescriptions[rx_id]["fill_status"] = req.payload.get("fill_status", "filled")
            db.prescriptions[rx_id]["fill_date"] = now
            for entry in db.medication_entries:
                if entry.prescription_id == rx_id:
                    entry.fill_status = "filled"
                    entry.reconciled_at = datetime.now(timezone.utc)

    else:
        db.health_records.append(
            {
                "record_id": f"rec-{uuid.uuid4().hex[:8]}",
                "mt_patient_id": mt_patient_id,
                "partner_id": req.partner_id,
                "record_type": req.record_type.value,
                "content": req.payload,
                "recorded_at": now,
            }
        )

    # Record completion audit entry
    db.append_audit(
        actor_id=req.partner_id,
        action=f"record.write.{req.record_type.value}",
        entity_ref=audit_intent.audit_id,
        outcome="completed",
        correlation_id=correlation_id,
        mt_patient_id=mt_patient_id,
    )

    result = ExchangeResponse(
        exchange_id=exchange_id,
        status=ExchangeStatus.COMPLETED,
        correlation_id=correlation_id,
        mt_patient_id=mt_patient_id,
    )
    db.exchanges[exchange_id] = {**result.model_dump(), "updated_at": now}
    return result