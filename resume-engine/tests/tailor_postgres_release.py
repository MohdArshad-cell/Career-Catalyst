"""Run independent PostgreSQL connections in an isolated disposable Docker container."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from time import sleep

OWNER = "00000000-0000-0000-0000-000000000001"
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def docker(*args, data=None):
    return subprocess.run(["docker", *args], input=data, encoding="utf-8", capture_output=True,
                          timeout=45, check=True).stdout.strip()


def verify():
    # No host mounts, network or published ports. Only a private Unix socket is needed.
    container = docker("run", "--pull=never", "--rm", "--network", "none", "-d",
                       "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "postgres:15-alpine",
                       "-c", "listen_addresses=")

    def sql(statement):
        return docker("exec", "-i", container, "psql", "-XqAt", "-U", "postgres",
                      "-v", "ON_ERROR_STOP=1", data=statement)

    def claim(key, attempt=None):
        return json.loads(sql(f"SELECT claim_resume_generation('{OWNER}', repeat('{key}',64), "
                              f"'{attempt or key}', repeat('{key}',64))"))

    def transition(job, action, result=None):
        return sql(f"SELECT transition_tailor_job('{OWNER}', '{job['job_id']}', "
                   f"'{job['lease_token']}', '{action}', '{json.dumps(result)}')")

    try:
        for _ in range(60):
            # Wait for the final database, after the temporary initialization server exits.
            if docker("exec", container, "cat", "/proc/1/comm") == "postgres":
                try:
                    if sql("SELECT 1") == "1":
                        break
                except subprocess.CalledProcessError:
                    pass
            sleep(.5)
        else:
            raise RuntimeError("PostgreSQL startup timeout")
        sql("""CREATE ROLE anon;
               CREATE ROLE authenticated;
               CREATE ROLE service_role;
               CREATE TABLE user_resumes(id uuid PRIMARY KEY, user_id uuid, resume_text text);
               CREATE TABLE token_ledger(user_id uuid PRIMARY KEY, tokens_balance int,
                   transaction_type text, action text, amount int);""")
        for migration in sorted(MIGRATIONS.glob("00[1-6]_*.sql")):
            sql(migration.read_text(encoding="utf-8"))
        sql(f"INSERT INTO token_ledger VALUES ('{OWNER}', 3, NULL, NULL, NULL)")
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(claim, ["a"] * 20))
            assert sum(job["status"] == "joined" for job in claims) == 19
            first, = [job for job in claims if job["status"] == "claimed"]
            jobs = [first, claim("b")]
            holds = list(pool.map(lambda job: transition(job, "hold"), jobs))
            assert sorted(holds) == ["held", "insufficient"]
            job = jobs[holds.index("held")]
            assert transition(job, "dispatch") == "dispatched"
            assert transition(job, "verified_ready", {}) == "unverified"
            assert sql("SELECT tokens_balance FROM token_ledger") == "3"
            result = {"mode": "ai_verified", "pdf_base64": "fixture", "latex_code": "fixture",
                      "report": {"pdf_text_check": "passed"}, "verified_edits": [{"id": "b1"}]}
            outcomes = list(pool.map(lambda _: transition(job, "verified_ready", result), range(8)))
            assert outcomes == ["ready"] * 8
            assert sql("SELECT count(*) FROM tailor_billing_events") == "1"
            assert sql("SELECT tokens_balance FROM token_ledger") == "0"
            retry = claim("c")
            assert transition(retry, "hold") == "insufficient"
            assert transition(retry, "fail") == "failed"
            sql("UPDATE token_ledger SET tokens_balance=6")
            assert claim("c")["status"] == "failed"
            attempts = list(pool.map(lambda n: claim("c", f"retry-{n}"), range(8)))
            fresh, = [item for item in attempts if item["status"] == "claimed"]
            assert transition(retry, "hold") == "unavailable"
            assert transition(fresh, "hold") == "held"
            assert transition(fresh, "fail", {"reason":"quota"}) == "failed"
            resumed = claim("c", "after-quota")
            assert transition(resumed, "hold") == "held"
            assert transition(resumed, "dispatch") == "dispatched"
            assert transition(resumed, "fail", {"reason":"provider"}) == "failed"
            assert claim("c", "after-quota")["status"] == "failed"
            assert claim("c", "after-dispatch")["status"] == "claimed"
            assert claim("c", "after-quota")["status"] == "conflict"
            invalid = claim("d")
            assert transition(invalid, "hold") == "held"
            assert transition(invalid, "dispatch") == "dispatched"
            assert transition(invalid, "fail", {"reason":"validation"}) == "failed"
            assert claim("d")["failure_reason"] == "validation"
            assert claim("d", "invalid")["status"] == "claimed"
            interrupted = claim("e")
            sql(f"UPDATE tailor_jobs SET lease_until=now()-interval '1 second' WHERE id='{interrupted['job_id']}'")
            assert claim("e","resume")["status"] == "claimed"
            assert transition(interrupted, "hold") == "unavailable"
            checkpoint = claim("f")
            assert transition(checkpoint, "hold") == "held"
            assert transition(checkpoint, "dispatch") == "dispatched"
            jid, lease = checkpoint["job_id"], checkpoint["lease_token"]
            approved = json.dumps(result["verified_edits"])
            assert sql(f"SELECT checkpoint_tailor_edits('{OWNER}','{jid}','{lease}','{approved}')") == "t"
            assert transition(checkpoint, "fail") == "unavailable"
            assert claim("f","rerender")["status"] == "joined"
            assert json.loads(sql(f"SELECT tailor_render_checkpoint('{OWNER}','{jid}')"))["edits"] == result["verified_edits"]
            assert transition(checkpoint, "verified_ready", result) == "ready"
            assert claim("f","ready")["status"] == "ready"
            sql(f"UPDATE tailor_jobs SET result_expires_at=now()-interval '1 second' WHERE id='{jid}'")
            assert claim("f","expired")["status"] == "expired"
            assert transition(checkpoint,"fail") == "unavailable"
            sql(f"UPDATE tailor_jobs SET approved_edits_expires_at=now()-interval '1 second' WHERE id='{jid}'")
            assert claim("f","expired")["status"] == "expired"
            assert claim("f","new-generation")["status"] == "claimed"
            assert sql("SELECT count(*) FROM tailor_billing_events") == "2"
        print("PASS: 20 claims, 2 competing holds, 8 finalizations, exactly one debit")
    finally:
        docker("stop", "--timeout", "3", container)


if __name__ == "__main__":
    verify()
