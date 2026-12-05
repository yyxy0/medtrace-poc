from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class RecordType(str, Enum):
    VISIT = "visit"
    DIAGNOSIS = "diagnosis"
    LAB_RESULT = "lab_result"
    PRESCRIPTION = "prescription"
    FILL = "fill"
    SCANNED_PAPER = "scanned_paper"


class DoseStatus(str, Enum):
    TAKEN = "taken"
    MISSED = "missed"
    DELAYED = "delayed"


class ConsentStatus(str, Enum):
    GRANTED = "granted"
    REVOKED = "revoked"


class ExchangeStatus(str, Enum):
    PENDING = "pending"
    HELD = "held"
    REJECTED = "rejected"
    COMPLETED = "completed"


class ExchangeRequest(BaseModel):
    partner_id: str
    source_record_id: str
    source_version: int = 1
    local_patient_id: str
    record_type: RecordType
    patient_demographics: Dict[str, Any] = Field(
        default_factory=dict,
        description="Used for identity matching when local_patient_id is unlinked",
    )
    payload: Dict[str, Any]


class ExchangeResponse(BaseModel):
    exchange_id: str
    status: ExchangeStatus
    reason_code: Optional[str] = None
    correlation_id: str
    mt_patient_id: Optional[str] = None


class MedicationEntry(BaseModel):
    entry_id: str
    mt_patient_id: str
    prescription_id: Optional[str] = None
    medication: str
    dosage: str
    status: str = "active"
    fill_status: str = "unfilled"
    conflict_flag: bool = False
    conflict_reason: Optional[str] = None
    reconciled_at: datetime


class DoseEventRequest(BaseModel):
    scheduled_at: datetime
    dose_status: DoseStatus


class DoseEventResponse(BaseModel):
    dose_event_id: str
    schedule_id: str
    scheduled_at: datetime
    dose_status: DoseStatus
    logged_at: datetime


class ConsentGrantRequest(BaseModel):
    mt_patient_id: str
    grantee_id: str
    scope: str  # e.g., "clinical_read", "exchange_write", "missed_dose_alert"


class ConsentRecord(BaseModel):
    consent_id: str
    mt_patient_id: str
    grantee_id: str
    scope: str
    status: ConsentStatus
    granted_at: datetime
    revoked_at: Optional[datetime] = None


class AuditEvent(BaseModel):
    audit_id: str
    mt_patient_id: Optional[str]
    actor_id: str
    action: str
    entity_ref: str
    outcome: str
    correlation_id: str
    event_time: datetime