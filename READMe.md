# MedTrace — Proof of Concept (POC)

Thin-slice Python (`FastAPI` + `Pydantic v2`) implementation validating the high-risk architectural assumptions of the **MedTrace Patient Health Records & Medication Tracking Platform** (Section 9 & Section 15.4).

## Architecture & Business Rules Validated
* **BR-01 & BR-02 (Patient Identity & Safe Matching):** Links local hospital/pharmacy IDs to a single canonical `mt_patient_id`; holds uncertain matches for human review without auto-merging.
* **BR-03 & BR-04 (Consent Enforcement):** Verifies active patient consent prior to every data ingestion or clinical read; revocations take effect immediately.
* **BR-08 (Immutable Audit Trail):** Enforces fail-closed append-only audit logging prior to committing clinical records.
* **BR-09 (Fixed Ingestion Pipeline):** Orchestrates `Canonical Mapping -> Patient Match -> Consent Check -> Audit Intent -> Persistence -> Event Outbox`.
* **BR-10 & BR-11 (Medication Reconciliation):** Reconciles prescriptions against pharmacy fills and flags duplicate therapies or dosage conflicts.
* **Idempotent Dose Logging:** Implements OpenAPI 3.1 `Idempotency-Key` semantics and publishes AsyncAPI 3.0 `dose.logged.v1` events.

## Quickstart

### 1. Install Dependencies
    python -m venv venv
    source venv/bin/activate  # On Windows: venv\Scripts\activate
    pip install -r requirements.txt

### 2. Run the API Server (OpenAPI 3.1 Swagger UI at `/docs`)
    uvicorn app.main:app --reload

### 3. Execute Automated Verification Tests (Section 6.9)
    pytest -v