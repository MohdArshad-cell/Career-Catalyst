"""Account-scoped, one-hour replay for verified reports. Redis never holds readable resumes."""
import base64
from contextlib import contextmanager
from datetime import date
import hashlib
import hmac
import json
import os

from cryptography.fernet import Fernet
from fastapi import HTTPException
from redis.exceptions import RedisError

from .ai_gateway import CACHE_FAMILY
from .tailor import telemetry
from .tailor.ingest import PARSER_VERSION
from .tailor.jobs import digest

VERSIONS = {"ai_evaluate": "match-v3", "ai_ats_xray": "health-v1", "ai_coverletter": "letter-v5"}


def normalized(text):
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def report_key(owner, operation, request):
    fields = [owner, operation, VERSIONS[operation], PARSER_VERSION,
                   normalized(request.resume_text), normalized(getattr(request, "job_description", "")),
                   request.source_revision, CACHE_FAMILY if operation != "ai_ats_xray" else "local",
                   date.today().isoformat() if operation == "ai_coverletter" else None]
    if operation == "ai_coverletter":
        fields.extend([request.editor, request.company.strip(), request.role.strip(), request.recipient.strip(),
                       str(request.tailor_job_id or ""), str(request.resume_id or ""), request.profile_version,
                       normalized(request.edited_resume_text)])
    return digest(fields)


def codec(key):
    # Bind ciphertext to this owner and content. Derive a separate key per report.
    secret = os.environ["SUPABASE_SERVICE_KEY"].encode()
    material = hmac.digest(secret, b"career-review:v1:" + key.encode(), hashlib.sha256)
    return Fernet(base64.urlsafe_b64encode(material))


@contextmanager
def tool_submission(redis, owner, action, request):
    """Guard short reconnects for legacy tools without a durable report ledger."""
    key = digest([owner, action, request.model_dump(mode="json")])
    cache = "tool:v1:" + key
    cipher = codec(key)
    lock = redis.lock(cache + ":building", timeout=120)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "This request is already in progress.")
    try:
        hit = redis.get(cache)
        if hit in ("pending", b"pending"):
            raise HTTPException(409, "Payment confirmation is pending. Check your balance before retrying.")
        if hit:
            yield json.loads(cipher.decrypt(hit)), None
            return

        def save(result, charge):
            # Reserve a short replay guard *before* debit, including ambiguous
            # database timeouts. Never return a paid result before confirmation.
            payload = cipher.encrypt(json.dumps(result, ensure_ascii=False).encode())
            if not redis.set(cache, "pending", nx=True, ex=120):
                raise HTTPException(409, "This request is already being processed.")
            try:
                balance = charge()
            except HTTPException as error:
                if error.status_code == 402:
                    redis.delete(cache)
                raise
            try:
                redis.set(cache, payload, ex=60)
            except RedisError:
                telemetry.count("cache_unavailable")
            return balance

        yield None, save
    finally:
        try:
            lock.release()
        except RedisError:
            telemetry.count("lock_expiry")


def run_report(database, redis, owner, operation, request, action_id, generate):
    key = report_key(owner, operation, request)
    free = operation == "ai_ats_xray"
    cache = "report:v1:" + key
    cipher = codec(key)

    def publish(payload=None):
        row = telemetry.timed("db", database.rpc("review_result", {
            "p_owner": owner, "p_operation": operation, "p_key": key, "p_payload": payload,
        }).execute).data
        if row["status"] == "insufficient":
            raise HTTPException(402, "Insufficient available credits for a new result.")
        if row["status"] not in ("cached", "new" if payload is None else "saved"):
            raise HTTPException(503, "Could not confirm the report. Retry the same request.")
        return row

    def replay(payload):
        verified = json.loads(cipher.decrypt(payload))
        telemetry.count("cache_hits")
        telemetry.label("cache", "verified_report")
        return dict(verified, cached=True, charged_credits=0)

    if free:
        try:
            hit = redis.get(cache)
            if hit:
                return replay(hit)
        except RedisError:
            pass
        result = generate()
        try:
            redis.set(cache, cipher.encrypt(json.dumps(result).encode()), ex=3600)
        except RedisError:
            telemetry.count("cache_unavailable")
        return dict(result, cached=False, charged_credits=0)

    # Keys prevent accidental reuse for changed inputs. Content identity also
    # covers a double click or reconnect that produced two different keys.
    if action_id:
        binding = "review:action:" + digest([owner, operation, action_id])
        if not redis.set(binding, key, nx=True, ex=3600) and redis.get(binding) not in (key, key.encode()):
            raise HTTPException(409, "This action belongs to different inputs. Start a new request.")
    lock = redis.lock(cache + ":building", timeout=120, blocking_timeout=0)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "This report is being prepared. Reopen it with the same inputs shortly.")
    try:
        current = publish()
        if current["status"] == "cached":
            return replay(current["payload"])
        if operation == "ai_coverletter" and (draft := redis.get(cache)):
            return replay(draft)
        result = generate()
        telemetry.label("ai_outcome", result.get("status", "verified"))
        if operation == "ai_coverletter" and (
                result.get("status") != "ai" or not result.get("pdf_base64") or not result.get("docx_base64")):
            # Reconnects can replay a free draft. Editing and export use the ticket, never generation.
            try:
                redis.set(cache, cipher.encrypt(json.dumps(result).encode()), ex=3600)
            except RedisError:
                telemetry.count("cache_unavailable")
            return dict(result, cached=False, charged_credits=0)
        if operation == "ai_evaluate" and result["score"] is None:
            return dict(result, cached=False, charged_credits=0)
        payload = cipher.encrypt(json.dumps(result, ensure_ascii=False).encode()).decode()
        saved = publish(payload)
        if saved["status"] == "cached":
            return replay(saved["payload"])
        telemetry.count("credit_delta", -saved["charged"])
        return dict(result, cached=False, charged_credits=saved["charged"])
    finally:
        try:
            lock.release()
        except RedisError:
            telemetry.count("lock_expiry")
