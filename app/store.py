from datetime import datetime, timezone
from typing import Dict, List, Optional
import uuid
from app.models import AuditEvent, ConsentRecord, ConsentStatus, MedicationEntry


class MedTraceDataStore:
    """
    Simulates database-per-service schema isolation (AD-1):
    - identity_schema: patients & patient_links
    - consent_schema: consents
    - audit_schema: append-only audit_events (BR-08)
    - health_record_schema: health_records & prescriptions
    - medication_schema: reconciled medication_entries
    - reminder_schema: reminder_schedules & dose_events
    """

    def __init__(self):
        self.reset()

    def reset(self):
        # Identity Schema
        self.patients: Dict[str, dict] = {
            "mt-pat-1001": {"full_name": "Juan Dela Cruz", "birth_date": "1985-04-12"},
        }
        self.patient_links: Dict[tuple, dict] = {
            ("hosp-qc-01", "HOSP-9981"): {
                "mt_patient_id": "mt-pat-1001",
                "match_status": "auto_matched",
            }
        }

        # Consent Schema (BR-03, BR-04)
        self.consents: Dict[str, ConsentRecord] = {
            "cons-001": ConsentRecord(
                consent_id="cons-001",
                mt_patient_id="mt-pat-1001",
                grantee_id="hosp-qc-01",
                scope="exchange_write",
                status=ConsentStatus.GRANTED,
                granted_at=datetime.now(timezone.utc),
            ),
            "cons-002": ConsentRecord(
                consent_id="cons-002",
                mt_patient_id="mt-pat-1001",
                grantee_id="pharm-mercury-01",
                scope="exchange_write",
                status=ConsentStatus.GRANTED,
                granted_at=datetime.now(timezone.utc),
            ),
        }

        # Append-Only Audit Log (BR-08)
        self._audit_events: List[AuditEvent] = []

        # Health Record & Prescription Schema
        self.exchanges: Dict[str, dict] = {}
        self.health_records: List[dict] = []
        self.prescriptions: Dict[str, dict] = {}

        # Medication Schema
        self.medication_entries: List[MedicationEntry] = []

        # Reminder & Dose Event Schema
        self.reminder_schedules: Dict[str, dict] = {
            "sched-501": {
                "schedule_id": "sched-501",
                "mt_patient_id": "mt-pat-1001",
                "medication": "Metformin 500mg",
                "dose_times": ["08:00", "20:00"],
                "channel": "push",
                "active": True,
            }
        }
        self.dose_events: Dict[str, dict] = {}
        self.idempotency_keys: Dict[str, dict] = {}

        # Event Outbox / Broker Log (Kafka simulation)
        self.published_events: List[dict] = []

        # Simulated failure flag for resilience testing (Section 6.9)
        self.audit_service_available: bool = True

    def append_audit(
        self,
        actor_id: str,
        action: str,
        entity_ref: str,
        outcome: str,
        correlation_id: str,
        mt_patient_id: Optional[str] = None,
    ) -> AuditEvent:
        if not self.audit_service_available:
            raise RuntimeError("Audit Service unavailable: protected operation blocked (BR-08)")

        event = AuditEvent(
            audit_id=f"aud-{uuid.uuid4().hex[:8]}",
            mt_patient_id=mt_patient_id,
            actor_id=actor_id,
            action=action,
            entity_ref=entity_ref,
            outcome=outcome,
            correlation_id=correlation_id,
            event_time=datetime.now(timezone.utc),
        )
        self._audit_events.append(event)
        return event

    @property
    def audit_log(self) -> List[AuditEvent]:
        # Return shallow copy to enforce append-only immutability
        return list(self._audit_events)


db = MedTraceDataStore()