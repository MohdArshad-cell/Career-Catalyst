"""Offline SDK wire tests. Every HTTP request terminates at a MockTransport."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from threading import Event
from time import monotonic
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fakeredis import FakeRedis
from fastapi import HTTPException
import httpx
from redis.exceptions import ConnectionError as RedisDown

from app.services.ai_gateway import gateway, gemini, registry, quota
from app.services.evaluate_service import Requirements
from app.services.tailor import telemetry

PRIMARY, BACKUP = registry.LITE
KEY = "private-fixture-credential"
ENV = dict(GOOGLE_API_KEYS=KEY, AI_PROJECT_IDS="team", AI_FALLBACK_MODELS=BACKUP,
           AI_RPM="50", AI_RPD="100", AI_USER_LIMITS='{"rpm":40}')
LIMIT = {"rpm": 30, "input_tpm": 50000, "rpd": 1}
OK = '{"requirements":[]}'


def reply(text=OK, reason="STOP"):
    return httpx.Response(200, json={"candidates": [
        {"content": {"parts": [{"text": text}], "role": "model"}, "finishReason": reason}],
        "usageMetadata": {"promptTokenCount": 41, "candidatesTokenCount": 13, "thoughtsTokenCount": 3}})


def error(code, message="private candidate@example.org", retry=None):
    return httpx.Response(code, json={"error": {"code": code, "message": message}},
                          headers={"Retry-After": str(retry)} if retry else {})


class Transport(TestCase):
    @classmethod
    def setUpClass(cls):
        # Use the pinned SDK's real serialization, timeout, retry and response handling.
        cls.sdk = gemini.client("offline-http-" + cls.__name__)
        client = cls.sdk._api_client._httpx_client
        client._mounts.clear()
        client._transport = httpx.MockTransport(lambda request: cls.handle(request))

    def setUp(self):
        self.db = FakeRedis(decode_responses=True)
        self.sent = []
        self.queue = []
        self.configure()
        self.enterContext(patch.object(gateway, "settings", side_effect=lambda: self.cfg))
        self.enterContext(patch.object(gateway, "get_redis_client", return_value=self.db))
        self.enterContext(patch.object(gemini, "client", return_value=self.sdk))
        type(self).handle = self.respond

    def configure(self, **options):
        self.cfg = registry.configure({**ENV, **options})

    def respond(self, request):
        self.sent.append(request)
        item = self.queue.pop(0) if self.queue else reply()
        if isinstance(item, Exception):
            raise item
        return item(request) if callable(item) else item

    def run_ai(self, **kwargs):
        return gateway.generate(**{"service": "ats_scanner", "payload": {"job_lines": [[0, "private JD"]]},
                                   "response_schema": Requirements, "owner_id": "owner", **kwargs})

    def failed(self, status, **kwargs):
        with self.assertRaises(gateway.GatewayError) as caught:
            self.run_ai(**kwargs)
        self.assertEqual(caught.exception.status_code, status)
        return caught.exception.result

    def daily(self):
        return self.db.hgetall(self.db.keys("*:project:20*")[0])

    def circuit(self, name=PRIMARY):
        return self.db.keys("*health:" + name)[0]


class Routing(Transport):
    def test_wire_and_reconciliation(self):
        result = self.run_ai()
        self.assertEqual((result.model_used, result.attempts, result.data.requirements), (PRIMARY, 1, []))
        self.assertEqual((result.input_tokens, result.output_tokens, result.thinking_tokens), (41, 13, 3))
        self.assertEqual(self.daily()["tokens"], "57")
        self.assertGreater(self.db.ttl(self.db.keys("*project:minute")[0]), 0)
        self.assertEqual(self.daily()["requests"], "1")
        config = json.loads(self.sent[0].content)["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertNotIn("responseJsonSchema", config)
        self.assertNotIn("responseSchema", config)
        self.assertEqual(config["maxOutputTokens"], 4096)
        self.assertNotIn("thinkingConfig", config)

    def test_scanner_validates_json_locally(self):
        self.queue = [reply('{"requirements":[{"line":"0","terms":["Java"],"priority":"required","basis":"work"}]}')]
        self.assertEqual(self.failed(502).parsing, "malformed")
        self.assertEqual(len(self.sent), 1)

    def test_filters(self):
        for field in (dict(enabled=False), dict(text=False), dict(structured=False),
                      dict(max_input=5), dict(max_output=10), dict(allowed_services=["linkedin"])):
            with self.subTest(field=field):
                self.configure(AI_MODEL_CONFIG=json.dumps({PRIMARY: field}))
                self.assertEqual(self.run_ai().model_used, BACKUP)

    def test_primary_precedes_preferences_across_services(self):
        self.configure(AI_MODEL_CONFIG=json.dumps({PRIMARY: {"priority": 5}}),
                       AI_SERVICE_POLICIES=json.dumps({"ats_scanner": {"preferred": [BACKUP]}}))
        for service, policy in self.cfg.policies.items():
            models = registry.routes(self.cfg, service, policy.structured, 100, policy.output, hint=BACKUP)
            self.assertEqual([m.model_id for m in models], ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])
        self.assertEqual(self.run_ai(model_hint=BACKUP).model_used, PRIMARY)

    def test_no_eligible_model_or_expired_deadline(self):
        self.configure(AI_MODEL_CONFIG=json.dumps({m: {"structured": False} for m in registry.SUPPORTED}))
        self.assertEqual(self.failed(503).error_category, "no_eligible_model")
        self.configure()
        self.assertEqual(self.failed(504, deadline=monotonic()).attempts, 0)
        self.assertFalse(self.sent)

    def test_plain_text_and_output_limit(self):
        self.queue = [reply("hello")]
        result = self.run_ai(service="text", response_schema=None, output_limit=19)
        self.assertEqual(result.data, "hello")
        config = json.loads(self.sent[0].content)["generationConfig"]
        self.assertEqual(config["maxOutputTokens"], 19)
        self.assertNotIn("responseJsonSchema", config)

    def test_invalid_settings(self):
        for options in ({"AI_MAX_ATTEMPTS": 3}, {"AI_PRIMARY_MODEL": "unknown", "AI_FALLBACK_MODELS": ""},
                        {"AI_PRIMARY_MODEL": "", "AI_FALLBACK_MODELS": ""}, {"GOOGLE_API_KEYS": ""},
                        {"AI_ALLOW_PAID_MODELS": "true"}, {"AI_OVERALL_TIMEOUT_SECONDS": 0},
                        {"AI_SERVICE_POLICIES": '{"fake":{}}'}, {"AI_INPUT_TPM": -1},
                        {"AI_REQUEST_TIMEOUT_SECONDS": 0}, {"AI_RPD": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.configure(**options)

    def test_credentials_and_project_mapping(self):
        self.configure(GOOGLE_API_KEYS="a,b,a,c", AI_PROJECT_IDS="one,one,one,two")
        a, b, c = self.cfg.keys
        self.assertEqual(a.project, b.project)
        self.assertNotEqual(b.project, c.project)
        self.assertEqual(a.project, registry.alias("project:one"))
        self.configure(GOOGLE_API_KEYS="a,a,b", AI_PROJECT_IDS="one,two,three")
        self.assertEqual({k.project for k in self.cfg.keys}, {"shared"})
        self.assertEqual(registry.credentials({"GOOGLE_API_KEY": KEY})[0].secret, KEY)
        self.assertNotIn(KEY, repr(registry.credentials(ENV)))

    def test_model_restricted_to_approved_project(self):
        self.configure(GOOGLE_API_KEYS="a,b", AI_PROJECT_IDS="one,two",
                       AI_MODEL_CONFIG=json.dumps({PRIMARY: {"projects": ["two"]}}))
        self.run_ai()
        self.assertEqual(self.daily()["rpd:" + registry.alias("project:two")], "1")


class ExtendedModels(Transport):
    def test_model_parameters_on_sdk_wire(self):
        for name, expected in zip(registry.SUPPORTED, [None, "MINIMAL", None, "LOW", "MINIMAL", "LOW"], strict=True):
            with self.subTest(model=name):
                self.configure(AI_PRIMARY_MODEL=name, AI_FALLBACK_MODELS="",
                               AI_MODEL_CONFIG=json.dumps({name: {"projects": ["team"]}}))
                result = self.run_ai(service="cover_letter")
                self.assertTrue(result.usage_reported)
                self.assertGreater(result.input_estimate, result.input_tokens)
                request = self.sent[-1]
                self.assertTrue(request.url.path.endswith(name + ":generateContent"))
                config = json.loads(request.content)["generationConfig"]
                self.assertEqual(config.get("thinkingConfig", {}).get("thinking_level"), expected)
                self.assertFalse(set(config) & {"temperature", "topK", "topP"})
                self.assertIn("responseJsonSchema", config)

    def test_retirement_applies_without_restart(self):
        with patch.object(registry, "datetime") as clock:
            clock.now.return_value = datetime(2027, 5, 1, tzinfo=timezone.utc)
            result = self.run_ai()
        self.assertEqual(result.excluded_models, {PRIMARY: "retired"})
        self.assertEqual(result.model_used, BACKUP)
        self.assertFalse(result.fallback_available)

    def test_unavailable_entries_isolated(self):
        self.configure(AI_PRIMARY_MODEL="unsupported", AI_FALLBACK_MODELS=f"gemini-helium,gemini-4-hydrogen,{PRIMARY}",
                       AI_MODEL_CONFIG=json.dumps({"gemini-4-hydrogen": {"projects": ["team"], "thinking_level": "minimal"}}))
        self.assertEqual(self.run_ai().model_used, PRIMARY)
        self.assertEqual([m.model_id for m in self.cfg.models], [PRIMARY])
        self.configure(AI_SERVICE_POLICIES=json.dumps({"ats_scanner": {"allowed_models": ["unsupported"]}}))
        self.assertEqual(self.failed(503).attempts, 0)

    def test_two_cooling_models_and_max_two_sends(self):
        self.configure(AI_FALLBACK_MODELS=f"{BACKUP},gemini-helium,gemini-3.6-flash,gemini-3.8-flash",
                       AI_MODEL_CONFIG=json.dumps({name: {"projects": ["team"]} for name in registry.SUPPORTED}))
        budget = quota.ProviderBudget(self.db, "tailor", self.cfg.limits, self.cfg.user)
        for name in registry.LITE:
            self.db.hset(budget.prefix + "health:" + name, "until_ms", 4102444800000)
        result = self.run_ai()
        self.assertEqual((result.model_used, result.attempts), ("gemini-helium", 1))
        self.assertEqual(set(result.excluded_models), set(registry.LITE))
        self.queue = [error(503), error(502), reply()]
        self.assertEqual(self.failed(503).attempts, 2)
        self.assertEqual(len(self.sent), 3)


class Failures(Transport):
    def test_controlled_fallback_and_single_dispatch_callback(self):
        for code in (408, 500, 502, 503, 504):
            with self.subTest(code=code):
                self.db.flushdb()
                self.queue = [error(code), reply()]
                dispatch = MagicMock(return_value=True)
                result = self.run_ai(dispatch=dispatch)
                self.assertEqual((result.model_used, result.attempts, result.fallback_used), (BACKUP, 2, True))
                dispatch.assert_called_once()
                self.assertEqual(self.daily()["requests"], "2")
                self.assertGreater(int(self.daily()["tokens"]), 4096)
                self.assertIn(PRIMARY, self.sent[-2].url.path)
                self.assertIn(BACKUP, self.sent[-1].url.path)
        self.assertEqual(len(self.sent), 10)

    def test_no_third_request_and_configured_cap(self):
        self.queue = [error(503), error(503), error(503)]
        self.assertEqual(self.failed(503).attempts, 2)
        self.configure(AI_MAX_ATTEMPTS=1)
        self.assertEqual(self.failed(503).attempts, 1)
        self.assertEqual(len(self.sent), 3)

    def test_no_schema_retry_private_telemetry(self):
        self.queue = [error(400, "response schema " + KEY + " private candidate@example.org")]
        with self.assertLogs("uvicorn.error", level="INFO") as logs, telemetry.baseline("tailor"):
            failure = self.failed(502)
        self.assertEqual(failure.error_category, "response_schema")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.run_ai(service="application_question").model_used, PRIMARY)
        self.assertEqual(self.db.hget(self.circuit(), "failures"), "0")
        body = str(logs.output) + str(self.db.keys()) + repr(failure)
        for secret in (KEY, "private", "candidate@example.org", "owner"):
            self.assertNotIn(secret, body)
        self.assertEqual(str(logs.output).count(failure.request_id), 3)

    def test_credential_denial_does_not_disable_model(self):
        self.configure(GOOGLE_API_KEYS="a,b", AI_PROJECT_IDS="one,one")
        self.queue = [error(401)]
        self.assertEqual(self.failed(502).attempts, 1)
        self.assertEqual(self.run_ai().model_used, PRIMARY)
        self.assertEqual(self.run_ai().model_used, PRIMARY)
        self.assertEqual(gemini.client.call_args_list[-1].args[0], "b")

    def test_project_restriction_propagates_to_backup(self):
        self.queue = [error(403, "project disabled")]
        self.failed(502)
        self.assertEqual(self.failed(503).attempts, 0)
        self.assertEqual(len(self.sent), 1)

    def test_hung_http_call_never_overlaps_backup(self):
        self.configure(AI_REQUEST_TIMEOUT_SECONDS=1)
        release = Event()

        def slow(request):
            release.wait(3)
            return reply()

        self.queue = [slow]
        try:
            self.assertEqual(self.failed(504).error_category, "inflight_timeout")
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(self.daily()["requests"], "1")
        finally:
            release.set()

    def test_access_denial_is_scoped(self):
        self.queue = [error(403)]
        self.assertEqual(self.failed(502).attempts, 1)
        self.assertEqual(self.run_ai().model_used, BACKUP)
        self.assertEqual(len(self.db.keys("*denied:*")), 1)

    def test_missing_model_uses_backup_immediately(self):
        self.queue = [error(404)]
        result = self.run_ai()
        self.assertEqual((result.attempts, result.model_used), (2, BACKUP))
        self.assertEqual(result.fallback_reason, "primary_404")
        self.assertEqual(self.run_ai().attempts, 1)
        self.assertIn(BACKUP, self.sent[-1].url.path)

    def test_retry_after_and_shared_quota(self):
        for code, detail in [(429, "RequestsPerMinute"), (503, "busy")]:
            self.db.flushdb()
            self.queue = [error(code, detail, 456)]
            self.assertEqual(self.failed(code).retry_after_seconds, 456)
            self.assertEqual(self.failed(429, service="cover_letter", owner_id="user2").attempts, 0)
            self.assertGreater(self.db.ttl(self.db.keys("*project:cooldown")[0]), 450)
        self.assertEqual(len(self.sent), 2)

    def test_daily_429(self):
        self.queue = [error(429, "GenerateRequestsPerDayPerProject", 2)]
        failure = self.failed(429)
        self.assertEqual(failure.error_category, "daily")
        self.assertGreaterEqual(failure.retry_after_seconds,
                                quota.pacific_day(datetime.now(timezone.utc))[1]//1000)
        self.assertFalse(self.db.keys("*health:*"))
        self.assertEqual(len(self.sent), 1)

    def test_transport_failure(self):
        self.queue = [httpx.ConnectError("secret"), reply()]
        self.assertEqual(self.run_ai().attempts, 2)
        self.assertEqual(self.daily()["requests"], "2")
        self.db.flushdb()
        # A read timeout does not prove processing stopped on the server.
        self.queue = [httpx.ReadTimeout("secret"), reply()]
        self.assertEqual(self.failed(504).attempts, 1)
        self.assertEqual(self.daily()["requests"], "1")

    def test_no_retry_on_invalid_or_blocked_content(self):
        for response in (reply("malformed"), reply(""), reply(reason="MAX_TOKENS"),
                         reply(reason="SAFETY"), reply("{}"), httpx.Response(200, json={})):
            self.queue = [response]
            self.assertEqual(self.failed(502).attempts, 1)
        self.assertEqual(len(self.sent), 6)

    def test_dispatch_veto_and_redis_failure(self):
        self.assertEqual(self.failed(409, dispatch=lambda: False).attempts, 0)
        with patch.object(self.db, "eval", side_effect=RedisDown()):
            self.assertEqual(self.failed(503).attempts, 0)
        self.assertFalse(self.sent)

    def test_open_half_open_single_probe_and_recovery(self):
        self.queue = [error(503), reply(), error(503), reply()]
        self.run_ai()
        self.run_ai()
        key = self.circuit()
        self.assertEqual(self.db.hget(key, "consecutive"), "2")
        self.assertEqual(self.run_ai().model_used, BACKUP)
        self.db.hset(key, "until_ms", 1)
        entered, release = Event(), Event()

        def hold(request):
            entered.set()
            release.wait(4)
            return reply()

        self.queue = [hold]
        with ThreadPoolExecutor(2) as pool:
            probe = pool.submit(self.run_ai)
            self.assertTrue(entered.wait(2))
            try:
                self.assertEqual(self.run_ai(owner_id="another").model_used, BACKUP)
            finally:
                release.set()
            self.assertEqual(probe.result().model_used, PRIMARY)
        self.assertEqual(self.db.hget(key, "state"), "healthy")
        self.assertEqual(self.db.hget(key, "consecutive"), "0")
        self.assertEqual(self.run_ai().model_used, PRIMARY)


class FallbackDiagnostics(Transport):
    def test_startup_once_and_no_secret_values(self):
        self.addCleanup(registry.settings.cache_clear)
        for overrides, warning in [
            ({"AI_FALLBACK_MODELS": ""}, "no_backup_configured"),
            ({"AI_GATEWAY_ENABLED": "false"}, "remote_generation_disabled"),
            ({"AI_FALLBACK_MODELS": KEY}, "unsupported_model"),
            ({"AI_PROJECT_IDS": "first,second"}, "missing_or_invalid_mapping"),
            ({"AI_SERVICE_POLICIES": '{"resume_tailor":{"attempts":1}}'}, "attempt_limit_reached"),
        ]:
            registry.settings.cache_clear()
            with patch.dict(os.environ, {**ENV, **overrides}, clear=True), self.assertLogs(
                    "uvicorn.error", level="INFO") as logs:
                registry.settings()
                registry.settings()
            messages = [r.getMessage() for r in logs.records]
            summaries = [json.loads(m) for m in messages if m.startswith("{")]
            self.assertEqual(len(summaries), 1)
            self.assertEqual(summaries[0]["event"], "ai_gateway_initialized")
            self.assertIn(warning, str(messages))
            self.assertNotIn(KEY, str(messages))
            self.assertNotIn("first,second", str(messages))

    def test_all_registered_services_with_fallback(self):
        for service, policy in self.cfg.policies.items():
            with self.subTest(service=service):
                self.db.flushdb()
                self.queue = [error(503), reply()]
                result = self.run_ai(service=service, response_schema=Requirements if policy.structured else None)
                self.assertTrue(result.fallback_enabled)
                self.assertTrue(result.fallback_available)
                self.assertEqual(result.eligible_model_count, 2)
                self.assertEqual((result.model_used, result.attempts), (BACKUP, 2))
                self.assertEqual(result.fallback_reason, "primary_503")
                self.assertTrue(result.fallback_attempted and result.fallback_used)
                self.assertIsNone(result.fallback_skip_reason)

    def test_static_restrictions_are_distinct(self):
        def backup(**options):
            return {"AI_MODEL_CONFIG": json.dumps({BACKUP: options})}

        for options, reason in [
            ({"AI_FALLBACK_MODELS": ""}, "no_backup_configured"),
            ({"AI_FALLBACK_ENABLED": "false"}, "fallback_disabled"),
            ({"AI_MAX_ATTEMPTS": 1}, "attempt_limit_reached"),
            ({"AI_SERVICE_POLICIES": '{"ats_scanner":{"fallback":false}}'}, "fallback_disabled"),
            (backup(enabled=False), "model_unavailable"),
            (backup(allowed_services=["cover_letter"]), "service_restricted"),
            (backup(structured=False), "schema_incompatible"),
            (backup(max_output=50), "output_limit"),
            (backup(max_input=50), "input_limit")
        ]:
            with self.subTest(reason=reason):
                self.db.flushdb()
                self.configure(**options)
                self.queue = [error(503)]
                result = self.failed(503)
                self.assertEqual(result.attempts, 1)
                self.assertFalse(result.fallback_attempted or result.fallback_available)
                self.assertEqual(result.fallback_skip_reason, reason)

    def test_shared_mapping_does_not_disable_model_fallback(self):
        for labels in ("", "one", "one,one"):
            self.db.flushdb()
            self.configure(GOOGLE_API_KEYS="a,b", AI_PROJECT_IDS=labels)
            self.queue = [error(503)]
            result = self.run_ai()
            self.assertTrue(result.fallback_used)
            self.assertEqual(len({k.project for k in self.cfg.keys}), 1)
            self.assertEqual(self.daily()["requests"], "2")

    def test_dynamic_restrictions(self):
        self.queue = [error(429, "per minute", 80)]
        self.assertEqual(self.failed(429).fallback_skip_reason, "provider_retry_after")
        self.assertEqual(self.failed(429).fallback_skip_reason, "shared_cooldown")
        self.db.flushdb()
        self.queue = [error(400)]
        self.assertEqual(self.failed(502).fallback_skip_reason, "non_retryable")
        self.assertEqual(self.failed(504, deadline=monotonic()).fallback_skip_reason, "insufficient_deadline")
        self.db.flushdb()
        self.configure(AI_RPD=1)
        self.queue = [error(503)]
        self.assertEqual(self.failed(429).fallback_skip_reason, "quota_exhausted")
        self.assertEqual(self.daily()["requests"], "1")

    def test_unavailable_backup_and_recovered_primary(self):
        self.configure(AI_PRIMARY_MODEL=BACKUP, AI_FALLBACK_MODELS="", AI_FAILURE_THRESHOLD=1, AI_MAX_ATTEMPTS=1)
        self.queue = [error(503)]
        self.failed(503)
        self.configure()
        self.queue = [error(503)]
        blocked = self.failed(503)
        self.assertEqual(blocked.fallback_skip_reason, "model_unavailable")
        self.assertEqual(blocked.fallback_model, BACKUP)
        self.assertEqual(blocked.attempts, 1)
        normal = self.run_ai()
        self.assertEqual(normal.model_used, PRIMARY)
        self.assertFalse(normal.fallback_attempted)
        self.assertIsNone(normal.fallback_skip_reason)


class SharedBudget(Transport):
    def test_cancellation_is_idempotent_and_cannot_refund_reconciled_usage(self):
        budget = quota.ProviderBudget(self.db, "tailor", self.cfg.limits, self.cfg.user)
        _, unused = budget.admit("owner", 500, output_tokens=200)
        _, sent = budget.admit("owner", 500, output_tokens=200)
        budget.reconcile(sent, 41, 0, output_tokens=13, thinking_tokens=3)
        for ticket in (unused, unused, sent):
            budget.cancel(ticket, "circuit")
        self.assertEqual(self.daily()["requests"], "1")
        self.assertEqual(self.daily()["tokens"], "57")
        self.assertEqual(self.db.zcard(sent.keys[1]), 1)

    def test_pre_send_abort_refunds_every_scope(self):
        self.configure(AI_PROJECT_LIMITS=json.dumps({"team": LIMIT}), TAILOR_RPM="1", TAILOR_RPD="1")
        self.failed(409, service="resume_tailor", dispatch=lambda: False)
        with patch.object(gemini, "send", return_value=(None, gemini.Failure(0, "capacity"), False)):
            self.failed(503, service="resume_tailor")
        self.assertFalse(self.sent)
        for key in self.db.keys("*:20??-??-??"):
            for field in ("requests", "tokens", "spend", "assigned", "mapped"):
                self.assertEqual(int(self.db.hget(key, field) or 0), 0)
        self.assertFalse(self.db.keys("*:minute"))
        self.assertTrue(self.run_ai(service="resume_tailor").success)

    def test_daily_exhaustion_overrides_minute_and_preserves_other_services(self):
        self.configure(TAILOR_RPM="1", TAILOR_RPD="1")
        first = self.run_ai(service="resume_tailor")
        self.assertEqual((first.remaining_rpm, first.remaining_rpd), (0, 0))
        with self.assertRaises(gateway.DailyRequestLimit) as blocked:
            self.run_ai(service="resume_tailor")
        result = blocked.exception.result
        self.assertEqual((result.quota_scope, result.error_category, result.attempts), ("service", "rpd", 0))
        self.assertEqual((result.remaining_rpm, result.remaining_rpd), (0, 0))
        self.assertEqual(blocked.exception.headers["X-RateLimit-Window"], "daily")
        self.assertEqual(self.daily()["requests"], "1")
        self.assertTrue(self.run_ai(service="cover_letter").success)

    def test_successful_transport_stays_counted_after_failed_pdf(self):
        from test_tailor_stability import workflow
        from test_tailor_quality import MIXED
        from app.services.tailor import service
        from uuid import UUID

        self.queue.append(reply(json.dumps(MIXED)))
        with (workflow() as case, patch.object(gateway, "ProviderBudget", quota.ProviderBudget),
              patch.object(gemini, "client", return_value=self.sdk),
              patch.object(service, "get_redis_client", return_value=self.db)):
            with patch.object(service, "render", side_effect=RuntimeError()), self.assertRaises(HTTPException) as error:
                case.submit()
            saved = UUID(error.exception.headers["X-Tailor-Job-Id"])
            self.assertEqual(case.submit(job_id=saved, review_only=True)["charged_credits"], 0)
            self.assertEqual(self.daily()["requests"], "1")
            self.assertEqual(self.daily()["tokens"], "57")
            self.assertEqual(len(self.sent), 1)

    def test_legacy_limits_are_service_only_and_wait_uses_expiry(self):
        self.cfg = registry.configure(dict(GOOGLE_API_KEY=KEY, TAILOR_RPM="1", TAILOR_RPD="2"))
        self.run_ai(service="resume_tailor")
        key = self.db.keys("*:service:resume_tailor:minute")[0]
        member, = self.db.zrange(key, 0, -1)
        self.db.zadd(key, {member: self.db.time()[0] * 1000 - 42000})
        rejection = self.failed(429, service="resume_tailor")
        self.assertEqual(rejection.quota_scope, "service")
        self.assertTrue(15 <= rejection.retry_after_seconds <= 19)
        for service in ("ats_scanner", "cover_letter", "interview", "outreach"):
            self.assertTrue(self.run_ai(service=service).success)
        self.assertEqual(self.failed(429).quota_scope, "application")
        self.assertEqual(len(self.sent), 5)

    def test_project_and_user_limits(self):
        self.configure(AI_RPD=1, GOOGLE_API_KEYS="one,two", AI_PROJECT_IDS="team,team")
        self.run_ai()
        self.assertEqual(self.failed(429, owner_id="second").error_category, "rpd")
        self.db.flushdb()
        self.configure(AI_USER_LIMITS='{"rpm":1}')
        self.run_ai()
        self.assertEqual(self.failed(429, service="cover_letter").error_category, "rpm")
        self.assertTrue(self.run_ai(owner_id="second").success)

    def test_optional_budgets(self):
        for config, reason in [
            (dict(AI_GLOBAL_BUDGET='{"output_tpm":4100}'), "tpm"),

            (dict(AI_SERVICE_POLICIES=json.dumps({"ats_scanner": {"limits": LIMIT}})), "rpd"),
            (dict(AI_PROJECT_LIMITS=json.dumps({"team": LIMIT})), "rpd"),
            (dict(AI_QUOTA_POOLS=json.dumps({"flash": LIMIT}),
                  AI_MODEL_CONFIG=json.dumps({name: {"pool": "flash"} for name in registry.SUPPORTED})), "rpd")
        ]:
            with self.subTest(config=config):
                self.db.flushdb()
                self.configure(**config)
                self.run_ai()
                self.assertEqual(self.failed(429, owner_id="other").error_category, reason)

    def test_daily_token_cap_after_reconciliation(self):
        self.configure(AI_GLOBAL_BUDGET='{"daily_tokens":6000}')
        self.run_ai()
        # The reconciled first call used 57 tokens. Another 2,000 tokens would
        # leave less than the next 4,096-token output reservation alone.
        self.db.hincrby(self.db.keys("*:project:20*")[0], "tokens", 2000)
        self.assertEqual(self.failed(429).error_category, "daily_tokens")

    def test_model_quota_and_fallback_on_another_request(self):
        self.configure(AI_MODEL_CONFIG=json.dumps({PRIMARY: {"limits": LIMIT}}))
        self.assertEqual(self.run_ai().model_used, PRIMARY)
        result = self.run_ai()
        self.assertEqual((result.model_used, result.attempts), (BACKUP, 1))

    def test_legacy_keys_and_rolling_input(self):
        budget = quota.ProviderBudget(self.db, "tailor", self.cfg.limits, self.cfg.user)
        key = budget.prefix + "project:" + quota.pacific_day(datetime.now(timezone.utc))[0]
        self.db.hset(key, mapping={"requests": 99, "assigned": 99, "mapped": 0})
        self.run_ai()
        self.assertEqual(self.failed(429).attempts, 0)
        self.db.flushdb()
        self.db.zadd(budget.prefix + "project:minute", {"old:59999": self.db.time()[0] * 1000})
        self.assertEqual(self.failed(429).error_category, "tpm")

    def test_dst_reset(self):
        for month, day, hours in [(3, 8, 23), (11, 1, 25)]:
            now = datetime(2026, month, day, tzinfo=quota.PACIFIC).astimezone(timezone.utc)
            self.assertEqual(quota.pacific_day(now)[1], hours * 3600000)
            limit = quota.Limits(50, 5000, 1)
            budget = quota.ProviderBudget(self.db, "test", limit, limit)
            self.assertEqual(budget.admit("owner", 50, now=now)[0], "admitted")
            self.assertEqual(budget.admit("owner", 50, now=now)[0], "rpd")

    def test_concurrent_services_share_rpm(self):
        self.configure(AI_RPM=2)
        services = ["resume_tailor", "ats_scanner", "cover_letter", "application_question"]

        def worker(service):
            try:
                return self.run_ai(service=service, owner_id=service).success
            except gateway.GatewayError as e:
                self.assertEqual(e.status_code, 429)
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(worker, services)), 2)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.daily()["requests"], "2")

    def test_concurrent_duplicate_across_workers(self):
        entered, release = Event(), Event()

        def hold(request):
            entered.set()
            release.wait(5)
            return reply()

        self.queue = [hold]
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.run_ai, service="application_question")
            self.assertTrue(entered.wait(2))
            try:
                self.assertEqual(self.failed(409, service="application_question").attempts, 0)
                self.assertTrue(self.run_ai(service="application_question", owner_id="second").success)
            finally:
                release.set()
            self.assertTrue(first.result().success)
        self.assertEqual(len(self.sent), 2)


class Integration(Transport):
    def test_unknown_debit_outcome_blocks_repeat(self):
        from app.models import EvaluateRequest
        from app.services.review_results import tool_submission
        request = EvaluateRequest(resume_text="Example Candidate", job_description="Engineer")
        charge = MagicMock(side_effect=TimeoutError)
        with patch.dict(os.environ, SUPABASE_SERVICE_KEY="offline"):
            for expected in (TimeoutError, HTTPException):
                with self.assertRaises(expected) as caught:
                    with tool_submission(self.db, "owner", "interview", request) as (_, save):
                        save({"result": "example"}, charge)
            self.assertEqual(caught.exception.status_code, 409)
            charge.assert_called_once()

    def test_tailor_fallback_and_export_charge(self):
        from test_tailor_stability import workflow
        from test_tailor_quality import GOOD, MIXED, REVERSED
        from app.services.tailor import service

        for second, cost in [(reply(json.dumps(MIXED)), 3), (error(503), 0)]:
            self.db.flushdb()
            self.queue = [error(503), second]
            with workflow() as case, patch.object(gateway, "ProviderBudget", quota.ProviderBudget), \
                    patch.object(service, "get_redis_client", return_value=self.db), \
                    patch.object(gemini, "client", return_value=self.sdk), \
                    patch.object(gateway, "settings", return_value=self.cfg):
                with self.assertLogs("uvicorn.error", level="INFO") as logs:
                    if cost:
                        result = case.submit()
                        self.assertEqual(result["charged_credits"], cost)
                    else:
                        with self.assertRaises(HTTPException) as failure:
                            case.submit()
                        self.assertEqual(failure.exception.status_code, 503)
                        self.assertFalse(case.row)
                event = next(json.loads(row.getMessage()) for row in logs.records
                             if '"event":"ai_gateway_result"' in row.getMessage())
                self.assertEqual(event["service"], "resume_tailor")
                self.assertEqual(event["provider_attempts"], 2)
                self.assertTrue(event["fallback_attempted"])
                self.assertEqual(event["fallback_used"], bool(cost))
                self.assertEqual(event["fallback_model"], BACKUP)
                self.assertEqual(event["fallback_reason"], "primary_503")
                self.assertIsNone(event["fallback_skip_reason"])
                self.assertEqual(case.actions, ["hold", "dispatch", "verified_ready" if cost else "fail"])
                self.assertEqual(self.daily()["requests"], "2")
                if cost:
                    pdf_text = case.read_pdf(result)
                    self.assertIn(GOOD, pdf_text)
                    self.assertIn(REVERSED, pdf_text)
                    self.assertEqual(case.submit()["charged_credits"], 0)
                    self.assertEqual(case.submit(job_id=result["job_id"], export_format="docx")["charged_credits"], 0)
                    self.assertEqual(self.daily()["requests"], "2")

    def test_scanner_local_recovery_and_privacy(self):
        from app.services.evaluate_service import execute_evaluate_chain
        from test_tailor_quality import RESUME
        self.queue = [error(400, "response schema"), reply(json.dumps({"requirements": [
            {"line": 0, "terms": ["Java"], "priority": "required", "basis": "knowledge"}]}))]
        job = "Required experience with Java and backend development."
        self.assertEqual(execute_evaluate_chain(RESUME, job, owner="owner")["status"], "local")
        self.assertEqual(execute_evaluate_chain(RESUME, job, owner="owner")["status"], "verified")
        self.assertEqual(len(self.sent), 2)
        for request in self.sent:
            self.assertIn("job_lines", request.content.decode())
            self.assertNotIn("Example Candidate", request.content.decode())
            self.assertNotIn("Example Labs", request.content.decode())

    def test_cover_letter_body_and_malformed_reply(self):
        from app.services.cover_letter_service import execute_cover_letter_chain
        from test_tailor_quality import RESUME, ROLE
        draft = {"opening": "I am interested in this position.",
                 "body_paragraphs": ["I reduced latency by 90%.", "I designed an entirely new solution."],
                 "closing": "Thank you for considering my application."}
        self.queue = [reply(json.dumps(draft)), reply('{"body_paragraphs":[')]
        result = execute_cover_letter_chain(RESUME, ROLE, owner="owner")
        self.assertTrue(result["pdf_base64"])
        self.assertIn("\n\n".join(draft["body_paragraphs"]), result["text"])
        with self.assertRaises(HTTPException) as error:
            execute_cover_letter_chain(RESUME, ROLE, owner="owner")
        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(len(self.sent), 2)
        request = json.loads(self.sent[0].content)
        self.assertNotIn("candidate@example.org", str(request))
        schema = request["generationConfig"]["responseJsonSchema"]
        self.assertEqual(set(schema["properties"]), {"opening", "body_paragraphs", "closing"})

    def test_application_follow_up_recovery_and_local_only(self):
        from app.services.tailor import application_question as questions
        req = questions.ApplicationQuestionRequest(
            question="Can you shorten this?", job_description="Build Java applications.",
            tailored_latex=r"\section{Experience} Built Java applications.",
            previous_question="What is your experience?", previous_answer="I built Java applications.")
        self.queue = [error(503), reply('{"answer":"I built Java applications.","clarification":""}')]
        with patch.multiple(questions, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True):
            self.assertEqual(questions.draft_answer(req, "owner")[1], 1)
            self.assertIn("previous_answer", self.sent[1].content.decode())
            with self.assertRaises(HTTPException):
                questions.draft_answer(req.model_copy(update={"local_only": True}), "owner")
            self.assertEqual(len(self.sent), 2)

    def test_cached_review_ledger_and_local_xray(self):
        from app.services.review_results import run_report
        from app.services.ats_xray_service import execute_ats_xray_chain
        from app.models import EvaluateRequest
        from test_tailor_quality import RESUME, ROLE
        req = EvaluateRequest(resume_text=RESUME, job_description=ROLE)
        db, saved = MagicMock(), {}

        def rpc(name, params):
            if params["p_payload"]:
                saved.update(status="cached", payload=params["p_payload"])
                state = {"status": "saved", "charged": 1}
            else:
                state = saved or {"status": "new"}
            return MagicMock(execute=lambda: MagicMock(data=state))

        db.rpc.side_effect = rpc
        def build():
            self.run_ai()
            return {"score": 70}

        with patch.dict(os.environ, SUPABASE_SERVICE_KEY="mock-only"):
            def report():
                return run_report(db, self.db, "a", "ai_evaluate", req, None, build)
            self.assertEqual(report()["charged_credits"], 1)
            self.assertEqual(report()["charged_credits"], 0)
            self.assertEqual(len(self.sent), 1)
            execute_ats_xray_chain(RESUME)
            self.assertEqual(len(self.sent), 1)

    def test_editor_failure_and_explicit_sample(self):
        from app.models import CoverLetterRequest
        from app.services import letter_editor
        from test_tailor_quality import RESUME
        req = CoverLetterRequest(resume_text=RESUME, job_description="Develop REST APIs using Java and Spring Boot.",
                                 editor=True)
        with patch.dict(os.environ, COVER_LETTER_EDITOR_MODE="live"), patch(
                "app.services.cover_letter_service.export", return_value={"pdf_base64": "fixture", "docx_base64": "fixture"}):
            self.queue = [error(400)]
            with self.assertRaises(HTTPException):
                letter_editor.compose(req, "owner")
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(letter_editor.compose(req, "owner", sample=True)["status"], "sample")
            self.assertEqual(len(self.sent), 1)


class Endpoints(Transport):
    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient
        with patch.dict(os.environ, SUPABASE_URL="https://test.example.invalid",
                        SUPABASE_SERVICE_KEY="offline", GOOGLE_API_KEYS=KEY), patch("supabase.create_client"):
            from app import main
        self.main = main
        self.enterContext(patch.dict(os.environ, SUPABASE_SERVICE_KEY="offline"))
        self.enterContext(patch.object(main, "redis_client", self.db))
        self.enterContext(patch.object(main, "log_generation"))
        self.charge = self.enterContext(patch.object(main, "deduct_token_and_log", return_value=12))
        self.api = self.enterContext(TestClient(main.app))
        self.addCleanup(main.app.dependency_overrides.clear)

    def authenticate(self):
        self.main.app.dependency_overrides[self.main.verify_user_and_tokens] = lambda: {
            "user_id": "verified", "current_tokens": 12}

    def test_same_account_vault_to_downloads_and_interview(self):
        """One session and Redis clock. No quota resets between endpoints."""
        import base64
        from hashlib import sha256
        from uuid import uuid4
        import pymupdf
        from app.services.tailor import service
        from app.services.tailor.ingest import import_text, PARSER_VERSION
        from test_tailor_replay import CASES
        from test_tailor_stability import workflow

        self.assertIn(self.api.get("/api/profile/resume").status_code, (401, 403))
        user = {"user_id": "owner", "current_tokens": 15}
        for guard in (self.main.verify_user_only, self.main.verify_user_and_tokens):
            self.main.app.dependency_overrides[guard] = lambda: user
        self.cfg = registry.configure(dict(GOOGLE_API_KEY=KEY, TAILOR_RPM="2", TAILOR_RPD="10"))
        fixture = CASES["java"]
        source = fixture["resume"]
        job = "Required: Java and Kafka.\nPreferred: Rust."
        profile = dict(source_version=1, revision=1, parser_version=PARSER_VERSION, warnings=[],
                       profile=import_text(source), content_digest=sha256(source.encode()).hexdigest())
        vault = dict(id=str(uuid4()), resume_name="Synthetic", resume_text=source, tailor_source_version=1)
        store = MagicMock()
        self.enterContext(patch.object(self.main, "supabase", store))
        self.enterContext(patch.dict(os.environ, SUPABASE_SERVICE_KEY="offline-test"))
        query = store.table.return_value
        for name in ("select", "eq", "order", "limit"):
            getattr(query, name).return_value = query
        query.execute.return_value.data = [vault]
        saved = self.api.get("/api/profile/resume").json()["resumes"][0]
        query.execute.return_value.data = [dict(vault, resume_profiles=[profile])]
        charges = []

        def ledger(name, params):
            self.assertEqual(name, "review_result")
            if params["p_payload"]:
                charges.append(params["p_operation"])
                state = {"status": "saved", "charged": 1}
            else:
                state = {"status": "new"}
            return MagicMock(execute=lambda: MagicMock(data=state))

        store.rpc.side_effect = ledger
        original = dict(resume_text=saved["resume_text"], job_description=job)

        def post(route, payload):
            response = self.api.post("/api/ai/" + route, json=payload)
            self.assertEqual(response.status_code, 200, response.text[:180])
            return response.json()

        self.queue = [reply(json.dumps(fixture["response"]))]
        with (workflow() as case, patch.object(gateway, "ProviderBudget", quota.ProviderBudget),
              patch.object(service, "get_redis_client", return_value=self.db),
              patch.object(gemini, "client", return_value=self.sdk),
              patch.object(gateway, "settings", return_value=self.cfg)):
            result = post("tailor", dict(resume_id=saved["id"], profile_version=1,
                                        processing_consent=True, job_description=job))
            self.assertIn("Reduced billing errors by 18%", case.read_pdf(result))
            self.assertEqual(case.actions, ["hold", "dispatch", "verified_ready"])
            self.assertEqual(result["charged_credits"], 3)
        self.queue = [reply(json.dumps({"requirements": [
            dict(line=i, terms=[skill], priority=p, basis="knowledge")
            for i, skill, p in [(0, "Java", "required"), (0, "Kafka", "required"), (1, "Rust", "preferred")]]}))]
        report = post("evaluate", original)["evaluation_result"]
        self.assertEqual(report["status"], "verified")
        self.assertTrue(0 < report["score"] < 100)
        self.assertIn("Rust", report["missing_keywords"])
        self.assertTrue(report["actions"])
        self.assertEqual(post("ats-xray", {"resume_text": source})["xray_data"]["charged_credits"], 0)
        letter = dict(opening="I am interested in this position.", closing="Thank you for considering my application.",
                      body_paragraphs=[
                          "I implemented invoice validation using Java and PostgreSQL, reducing billing errors by 18%.",
                          "I also built a replay service for billing events using Java and Kafka.",
                          "I managed 80 engineers at ImaginaryCorp."])
        self.queue = [reply(json.dumps(letter))]
        export = post("coverletter", original)["cover_letter"]
        with pymupdf.open(stream=base64.b64decode(export["pdf_base64"]), filetype="pdf") as pdf:
            text = " ".join(pdf[0].get_text().split())
            self.assertIn("billing errors by 18%", text)
            self.assertIn("replay service", text)
            self.assertIn("ImaginaryCorp", text)
        self.assertEqual(export["mode"], "ai")
        self.assertTrue(export["complete"])
        self.assertEqual(export["charged_credits"], 1)
        self.assertEqual(charges, ["ai_evaluate", "ai_coverletter"])
        interview = dict(analysis=dict(core_objective="Billing", top_hard_skills=["Java"], top_soft_skills=[]),
                         questions=[dict(category="Technical", question="How do you validate invoices?",
                                         answer="Check each amount.", follow_up="How do you test this?")])
        self.queue = [reply(json.dumps(interview))]
        self.assertEqual(post("interview", original)["interview_data"], interview)
        self.assertEqual(post("interview", original)["charged_credits"], 0)
        self.charge.assert_called_once()
        self.queue = [reply(json.dumps(dict(original="Built services", rewritten="Developed services",
                                           improvement_notes="Clearer wording")))]
        self.assertEqual(self.api.post("/api/free/rewrite-bullet", json={"bullet_text": "Built services"}).status_code, 200)
        self.assertEqual(len(self.sent), 5)
        self.assertEqual(self.daily()["requests"], "5")
        self.assertEqual(self.failed(429).quota_scope, "application")

    def test_complex_tailor_download_primary_and_fallback(self):
        from test_tailor_backend import COMPLEX_JOB, COMPLEX_RESUME, COMPLEX_MIXED, PAIRS, COMPLEX_SUMMARY
        from test_tailor_stability import workflow
        from app.services.tailor import service

        self.main.app.dependency_overrides[self.main.verify_user_only] = lambda: {"user_id": "owner"}
        upload = self.api.post("/api/tailor/import", files={"file": ("example.txt", COMPLEX_RESUME.encode(), "text/plain")})
        self.assertEqual(upload.status_code, 200)
        for fallback in (False, True):
            self.db.flushdb()
            self.sent.clear()
            self.queue = ([error(503)] if fallback else []) + [reply(json.dumps(COMPLEX_MIXED))]
            with (workflow() as case,
                  patch.object(gateway, "ProviderBudget", quota.ProviderBudget),
                  patch.object(service, "get_redis_client", return_value=self.db),
                  patch.object(gemini, "client", return_value=self.sdk),
                  patch.object(gateway, "settings", return_value=self.cfg),
                  patch.object(self.main, "supabase", case.db)):
                payload = dict(resume_text=upload.json()["source"], job_description=COMPLEX_JOB,
                               processing_consent=True, template_name="classic")
                with self.assertLogs("uvicorn.error", level="INFO") as logs:
                    response = self.api.post("/api/ai/tailor", json=payload)
                self.assertEqual(response.status_code, 200, response.json().get("detail"))
                result = response.json()
                event = next(json.loads(row.getMessage().split(" ", 1)[1]) for row in logs.records
                             if row.getMessage().startswith("tailor_metrics "))
                self.assertEqual(event["bullet_edits"], 6)
                self.assertNotIn("rejected_edits", event)
                self.assertEqual(event["fallback_used"], fallback)
                self.assertNotIn("Example Labs", str(logs.output))
                self.assertEqual(len(self.sent), 1 + int(fallback))
                wire = json.loads(self.sent[-1].content)
                schema = wire["generationConfig"]["responseJsonSchema"]
                self.assertEqual(set(schema["properties"]["edits"]["items"]["properties"]), {"id", "text"})
                self.assertNotIn("anchor", str(wire))
                self.assertEqual(result["charged_credits"], 3)
                self.assertTrue(result["summary_accepted"])
                pdf = case.read_pdf(result)
                for _, rewritten in PAIRS:
                    self.assertIn(rewritten, pdf)
                self.assertIn(COMPLEX_SUMMARY, pdf)
                for edit in COMPLEX_MIXED["edits"]:
                    self.assertIn(edit["text"], pdf)
                self.assertIn("Certified AWS architect.", pdf)
                self.assertLess(pdf.index("Career Catalyst"), pdf.index("StreamFlow"))
                self.assertEqual(case.actions, ["hold", "dispatch", "verified_ready"])

    def test_legacy_tools_preserve_auth_and_prices(self):
        def example(node):
            kind = node["type"]
            if kind == "object":
                return {key: example(value) for key, value in node["properties"].items()}
            if kind == "array":
                return [example(node["items"])]
            return 1 if kind == "integer" else "synthetic"

        def complete(request):
            schema = json.loads(request.content)["generationConfig"]["responseJsonSchema"]
            return reply(json.dumps(example(schema)))

        self.assertIn(self.api.post("/api/ai/interview", json={"job_description": "test"}).status_code, (401, 403))
        self.assertFalse(self.sent)
        self.authenticate()
        for route, payload, wrapper, price in [
                ("interview", {"job_description": "test"}, "interview_data", 3),
                ("linkedin", {"linkedin_content": "test"}, "linkedin_data", 2),
                ("outreach", {"resume_text": "test", "job_description": "test"}, "outreach_data", 1),
                ("roadmap", {"resume_text": "test", "target_goal": "test"}, "roadmap_data", 2),
                ("project-visualizer", {"project_description": "test", "ai_model": "unapproved"},
                 "visualizer_data", 1)]:
            with self.subTest(route=route):
                self.queue = [error(503), complete] if route == "interview" else [complete]
                response = self.api.post("/api/ai/" + route, json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(wrapper, response.json())
                self.charge.assert_called_once()
                self.assertEqual(self.charge.call_args.kwargs["cost"], price)
                self.charge.reset_mock()
        self.assertEqual(len(self.sent), 6)
        self.assertNotIn("unapproved", self.sent[-1].url.path)

    def test_legacy_rejection_no_charge(self):
        self.authenticate()
        empty = dict(analysis=dict(core_objective="Billing", top_hard_skills=[], top_soft_skills=[]), questions=[])
        for payload, status in [([error(503), error(503)], 503), ([reply("{}")], 502),
                                ([reply(json.dumps(empty))], 502)]:
            self.queue = payload
            response = self.api.post("/api/ai/interview", json={"job_description": "test"})
            self.assertEqual(response.status_code, status)
            self.charge.assert_not_called()
        self.assertEqual(len(self.sent), 4)

    def test_free_tools_and_model_listing(self):
        with patch.object(registry, "settings", return_value=self.cfg):
            result = self.api.get("/api/ai/project-visualizer/models")
            self.assertEqual(result.json(), {"models": [PRIMARY, BACKUP]})
        self.assertFalse(self.sent)
        for route, payload, response in [
                ("rewrite-bullet", {"bullet_text": "writing reports"},
                 {"original": "writing reports", "rewritten": "Wrote reports.", "improvement_notes": "Verb"}),
                ("resignation-letter", {"employee_name": "Alex", "company_name": "Co", "last_date": "Friday"},
                 {"subject_line": "Notice", "letter_body": "An example"})]:
            self.queue = [reply(json.dumps(response))]
            self.assertEqual(self.api.post("/api/free/" + route, json=payload).json(), response)
        self.assertEqual(len(self.sent), 2)
        self.charge.assert_not_called()

    def test_question_fallback_billed_once(self):
        from app.services.tailor import application_question as qa
        self.authenticate()
        with patch.multiple(qa, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True):
            self.queue = [error(503), reply('{"answer":"I built Java applications.","clarification":""}')]
            response = self.api.post("/api/ai/application-question", json={
                "tailored_latex": r"\section{Experience} Built Java applications.",
                "job_description": "Build Java applications.", "question": "Provide an example."})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["charged_credits"], 1)
            self.charge.assert_called_once()
            self.assertEqual(len(self.sent), 2)

    def test_application_answer_provider_failure(self):
        from app.services.tailor import application_question as qa
        self.authenticate()
        payload = {"tailored_latex": r"\section{Experience} Built Java applications.",
                   "job_description": "Build Java applications.", "question": "What makes you a good fit?"}
        with patch.multiple(qa, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True):
            self.queue = [error(503), error(503)]
            response = self.api.post("/api/ai/application-question", json=payload)
            self.assertEqual(response.status_code, 503)
            self.charge.assert_not_called()

    def test_application_answer_preserves_original_figures(self):
        from app.services.tailor import application_question as qa
        self.authenticate()
        with patch.multiple(qa, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True):
            self.queue = [reply('{"answer":"I built 37 Java applications.","clarification":""}')]
            response = self.api.post("/api/ai/application-question", json={
                "tailored_latex": r"\section{Experience} Built Java applications.",
                "job_description": "Build Java applications.", "question": "Provide an example."})
            self.assertEqual(response.json()["answer"], "I built 37 Java applications.")
            self.charge.assert_called_once()
