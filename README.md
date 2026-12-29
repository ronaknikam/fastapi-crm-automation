# Lead Follow-up Automation API

A small, portfolio-ready demonstration of a backend service for an insurance lead workflow. It accepts a lead over REST, optionally sends an SMS through Twilio, and forwards the lead to a CRM webhook.

**Important:** This is a personal demonstration project created to show API integration patterns. It is not a claim that this exact system was built at a previous employer. Keep it separate from employer/client code and data.

## What it demonstrates

- FastAPI REST endpoint with request validation.
- Outbound integration with the Twilio SMS REST API.
- Outbound integration with a generic CRM webhook.
- HTTP timeouts and error handling.
- SQLite persistence and an `Idempotency-Key` to prevent duplicate lead creation and repeated external actions on client retries.
- Safe mock mode when credentials are not configured.
- SMS is skipped unless the request explicitly includes `consent_to_sms: true`.

## Architecture

```text
Website / Lead Source
        |
        | POST /leads + Idempotency-Key
        v
   FastAPI service
        |
        +----> Validate request (Pydantic)
        |
        +----> SQLite: store lead + idempotency key
        |
        +----> Twilio REST API (only with SMS consent)
        |
        +----> CRM webhook (lead data)
        |
        v
 JSON response with per-integration statuses
```

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

The app runs in mock mode by default. No SMS is sent and no external CRM is contacted unless you configure credentials and a webhook URL.

Open:
- API docs: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

## Test the lead endpoint

```bash
curl -X POST "http://127.0.0.1:8000/leads" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-lead-001" \
  -d '{
    "name": "Alex Morgan",
    "phone": "+15551234567",
    "source": "website",
    "consent_to_sms": true
  }'
```

Repeat the exact request with the same `Idempotency-Key`. The API returns the existing lead and does not repeat the SMS or CRM call.

Try changing the key to `demo-lead-002` to create a new demo lead.

## Configure real integrations (optional)

Copy `.env.example` to `.env` and add:
- `TWILIO_ACCOUNT_SID`
- `TWILIO_AUTH_TOKEN`
- `TWILIO_FROM_NUMBER`
- `CRM_WEBHOOK_URL`

Restart the server after changing environment variables. Use a Twilio test setup or a controlled test number. Do not commit `.env`, credentials, real customer data, or client secrets.

## Example response

```json
{
  "lead_id": "generated-uuid",
  "status": "completed",
  "sms_status": "mocked",
  "crm_status": "mocked",
  "detail": "Lead accepted. Check individual integration statuses."
}
```

## Reliability and Idempotency

The API uses idempotency keys to prevent duplicate lead processing when clients retry requests due to network failures or timeouts.

Each request key is stored with a unique database constraint. If the same key is received again, the API returns the existing lead record instead of repeating the processing workflow or external integration calls.

## Production Considerations

Before production deployment, the system can be extended with:

1. PostgreSQL or Supabase for shared database storage.
2. Transactional outbox and background workers for reliable external API processing.
3. Authentication, rate limiting, and structured logging.
4. Webhook signature verification.
5. SMS consent tracking and opt-out handling.
6. Safe retry mechanisms for uncertain provider responses.
7. Automated testing, Docker, and CI/CD.

## Production improvements

This is intentionally a compact demo, not a complete production system. Before production use:
1. Replace SQLite with PostgreSQL/Supabase and enforce idempotency with a unique constraint.
2. Use a transactional outbox and background worker so a process crash cannot lose a pending CRM/SMS job.
3. Add authenticated endpoints, rate limiting, structured logs, metrics, and tracing.
4. Add webhook signature verification and validate provider callbacks.
5. Store consent source, timestamp, and opt-out status; honor STOP/opt-out events and applicable messaging laws.
6. Handle uncertain provider outcomes carefully. Do not blindly retry an SMS after a timeout because the provider may have accepted it even if the response was lost.
7. Add automated tests and deploy with Docker/CI.

