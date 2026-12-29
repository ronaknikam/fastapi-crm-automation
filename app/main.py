import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

APP_NAME = "Lead Follow-up Automation API"
DB_PATH = os.getenv("DB_PATH", "leads.db")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER")
CRM_WEBHOOK_URL = os.getenv("CRM_WEBHOOK_URL")
REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "8"))

app = FastAPI(title=APP_NAME, version="1.0.0")


class LeadRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str = Field(min_length=7, max_length=25)
    source: str = Field(default="website", max_length=50)
    consent_to_sms: bool = False


class LeadResponse(BaseModel):
    lead_id: str
    status: str
    sms_status: str
    crm_status: str
    detail: str


def db_connection():
    return sqlite3.connect(DB_PATH)


def initialize_db():
    with closing(db_connection()) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                lead_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                sms_status TEXT NOT NULL,
                crm_status TEXT NOT NULL
            )
        """)
        conn.commit()


@app.on_event("startup")
def startup():
    initialize_db()


async def send_sms(to_number: str, message: str) -> str:
    """Send through Twilio when configured; otherwise run safely in demo mode."""
    if not all([TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER]):
        print(f"[MOCK SMS] to={to_number} message={message}")
        return "mocked"

    url = (
        f"https://api.twilio.com/2010-04-01/Accounts/"
        f"{TWILIO_ACCOUNT_SID}/Messages.json"
    )
    data = {"To": to_number, "From": TWILIO_FROM_NUMBER, "Body": message}

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        response = await client.post(
            url,
            data=data,
            auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
        )
        response.raise_for_status()
        return "sent"


async def notify_crm(payload: dict) -> str:
    """Send the lead to a configured CRM webhook; mock when no URL is set."""
    if not CRM_WEBHOOK_URL:
        print(f"[MOCK CRM WEBHOOK] {payload}")
        return "mocked"

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        response = await client.post(CRM_WEBHOOK_URL, json=payload)
        response.raise_for_status()
        return "sent"


@app.get("/health")
async def health():
    return {"status": "ok", "service": APP_NAME}


@app.post("/leads", response_model=LeadResponse)
async def create_lead(
    lead: LeadRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
):
    """
    Accept a lead, send an SMS only with explicit consent, and notify a CRM.
    Reusing the same Idempotency-Key will not create another lead or send again.
    """
    if not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Idempotency-Key cannot be empty")

    lead_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    # Persist the idempotency key before external calls so client retries do not
    # create duplicate lead records or repeat side effects.
    with closing(db_connection()) as conn:
        try:
            conn.execute(
                """INSERT INTO leads
                   (lead_id, idempotency_key, name, phone, source, created_at,
                    sms_status, crm_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (lead_id, idempotency_key, lead.name, lead.phone, lead.source,
                 created_at, "not_attempted", "pending"),
            )
            conn.commit()
            is_new = True
        except sqlite3.IntegrityError:
            is_new = False

        if not is_new:
            row = conn.execute(
                """SELECT lead_id, sms_status, crm_status
                   FROM leads WHERE idempotency_key = ?""",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=500, detail="Could not load existing lead")
            return LeadResponse(
                lead_id=row[0],
                status="already_processed",
                sms_status=row[1],
                crm_status=row[2],
                detail="Duplicate request detected; external actions were not repeated.",
            )

    sms_status = "skipped_no_consent"
    crm_status = "sent"

    if lead.consent_to_sms:
        message = (
            f"Hi {lead.name}, thanks for your enquiry. "
            "A team member will be in touch shortly. Reply STOP to opt out."
        )
        try:
            sms_status = await send_sms(lead.phone, message)
        except httpx.HTTPError:
            sms_status = "failed"
    else:
        # Do not send marketing or follow-up texts without consent.
        sms_status = "skipped_no_consent"

    crm_payload = {
        "lead_id": lead_id,
        "name": lead.name,
        "phone": lead.phone,
        "source": lead.source,
        "consent_to_sms": lead.consent_to_sms,
        "created_at": created_at,
    }
    try:
        crm_status = await notify_crm(crm_payload)
    except httpx.HTTPError:
        crm_status = "failed"

    with closing(db_connection()) as conn:
        conn.execute(
            "UPDATE leads SET sms_status = ?, crm_status = ? WHERE lead_id = ?",
            (sms_status, crm_status, lead_id),
        )
        conn.commit()

    overall = "completed" if crm_status != "failed" and sms_status != "failed" else "partial_failure"
    return LeadResponse(
        lead_id=lead_id,
        status=overall,
        sms_status=sms_status,
        crm_status=crm_status,
        detail="Lead accepted. Check individual integration statuses.",
    )
