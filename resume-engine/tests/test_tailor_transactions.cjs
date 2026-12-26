const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const assert = require('node:assert/strict');

test('profile revisions and credit transactions in disposable PostgreSQL', {
    skip: !process.env.TAILOR_TEST_PGLITE,
}, async () => {
    const { PGlite } = require(process.env.TAILOR_TEST_PGLITE);
    const db = new PGlite();
    const owner = '00000000-0000-0000-0000-000000000001';
    const other = '00000000-0000-0000-0000-000000000002';
    const resume = '00000000-0000-0000-0000-000000000003';
    const claim = async (hash, key = null, payload = hash) => (
        await db.query('SELECT claim_tailor_job($1,$2,$3,$4) AS result',
            [owner, hash, key, payload])
    ).rows[0].result;
    const transition = async (job, action, user = owner, result = null) => (
        await db.query('SELECT transition_tailor_job($1,$2,$3,$4,$5) AS state',
            [user, job.job_id, job.lease_token, action, result])
    ).rows[0].state;
    const migrate = name => db.exec(readFileSync(join(__dirname, '../migrations', name), 'utf8'));

    try {
        await db.exec(`
            CREATE ROLE anon;
            CREATE ROLE authenticated;
            CREATE ROLE service_role;
            CREATE TABLE user_resumes(id uuid PRIMARY KEY, user_id uuid, resume_text text);
            CREATE TABLE token_ledger(user_id uuid PRIMARY KEY, tokens_balance int,
                transaction_type text, action text, amount int);
        `);
        await migrate('001_resume_profiles.sql');
        await migrate('002_tailor_jobs_and_credits.sql');
        await migrate('003_tailor_result_expiry.sql');
        await migrate('004_tailor_rewrite_checkpoint.sql');
        await migrate('005_tailor_recovery.sql');
        await db.query("INSERT INTO user_resumes VALUES ($1,$2,'original')", [resume, owner]);
        await db.query('INSERT INTO token_ledger VALUES ($1,3,null,null,null)', [owner]);

        await assert.rejects(db.exec('SET ROLE authenticated; SELECT * FROM resume_profiles'));
        await db.exec('SET ROLE service_role');
        const profile = async (user, text, version, hash) => (
            await db.query("SELECT revision FROM write_resume_profile($1,$2,$3,$4,'2','{}','[]',$5)",
                [user, resume, text, hash, version])
        ).rows;
        const firstHash = 'a'.repeat(64);
        const secondHash = 'b'.repeat(64);
        assert.deepEqual(await profile(other, 'original', 1, firstHash), []);
        assert.deepEqual(await profile(owner, 'original', 1, firstHash), [{ revision: 1 }]);
        assert.deepEqual(await profile(owner, 'original', 1, firstHash), [{ revision: 1 }]);
        await db.exec("RESET ROLE; UPDATE user_resumes SET resume_text='corrected'");
        assert.deepEqual(await profile(owner, 'original', 1, firstHash), []);
        assert.deepEqual(await profile(owner, 'corrected', 2, secondHash), [{ revision: 2 }]);
        await db.exec('DELETE FROM user_resumes');
        assert.deepEqual((await db.query('SELECT * FROM resume_profiles')).rows, []);

        const submits = await Promise.all(Array.from({ length: 20 }, () => claim(firstHash, 'submit-1')));
        const [job] = submits.filter(result => result.status === 'claimed');
        assert.ok(job);
        assert.equal(submits.filter(result => result.status === 'joined').length, 19);
        assert.deepEqual(await claim(firstHash, 'submit-1', 'changed'), { status: 'conflict' });

        const second = await claim(secondHash, 'submit-2');
        const holds = await Promise.all([transition(job, 'hold'), transition(second, 'hold')]);
        assert.deepEqual(holds.slice().sort(), ['held', 'insufficient']);
        const held = holds[0] === 'held' ? job : second;
        assert.equal(await transition(held, 'dispatch', other), 'unavailable');
        assert.equal((await db.query("SELECT apply_credit_delta($1,-1,'other') AS balance", [owner])).rows[0].balance, null);
        assert.equal(await transition(held, 'dispatch'), 'dispatched');
        assert.equal(await transition(held, 'dispatch'), 'unavailable');
        assert.equal(await transition(held, 'verified_ready'), 'unverified');
        const verified = { mode: 'ai_verified', report: { pdf_text_check: 'passed' },
            pdf_base64: 'fixture', latex_code: 'fixture', verified_edits: [{ id: 'fixture.1' }] };
        const checkpoint = (await db.query('SELECT checkpoint_tailor_edits($1,$2,$3,$4) AS saved',
            [owner, held.job_id, held.lease_token, JSON.stringify(verified.verified_edits)])).rows[0];
        assert.equal(checkpoint.saved, true);
        const resumeRender = (await db.query('SELECT tailor_render_checkpoint($1,$2) AS result',
            [owner, held.job_id])).rows[0].result;
        assert.equal(resumeRender.state, 'dispatched');
        assert.deepEqual(resumeRender.edits, verified.verified_edits);
        assert.equal(await transition(held, 'verified_ready', owner, verified), 'ready');
        assert.equal(await transition(held, 'verified_ready'), 'ready');
        assert.equal((await db.query('SELECT count(*)::int AS events FROM tailor_billing_events')).rows[0].events, 1);
        assert.equal((await db.query('SELECT tokens_balance FROM token_ledger')).rows[0].tokens_balance, 0);
        await db.exec("UPDATE tailor_jobs SET result_expires_at = now() - interval '1 minute' WHERE state = 'ready'");
        await db.query('SELECT reconcile_tailor_jobs()');
        const expired = (await db.query("SELECT state, verified_result FROM tailor_jobs WHERE id = $1", [held.job_id])).rows[0];
        assert.deepEqual(expired, { state: 'expired', verified_result: null });
        const restored = (await db.query('SELECT get_tailor_approved_edits($1,$2) AS edits', [owner, held.job_id])).rows[0].edits;
        assert.deepEqual(restored, verified.verified_edits);
        const unauthorized = (await db.query('SELECT get_tailor_approved_edits($1,$2) AS edits', [other, held.job_id])).rows[0].edits;
        assert.equal(unauthorized, null);
        assert.equal(await transition(held, 'verified_ready', owner, verified), 'unavailable');
        assert.equal((await db.query('SELECT count(*)::int AS events FROM tailor_billing_events')).rows[0].events, 1);
    } finally {
        await db.close();
    }
});
