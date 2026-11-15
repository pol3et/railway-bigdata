SELECT pg_temp.seed_run('paid:once','queued');
SELECT pg_temp.expect_error($q$SELECT pg_temp.seed_run('paid:once','queued')$q$,'23505');
UPDATE ops.run SET status='held';
SELECT pg_temp.expect_error($q$SELECT pg_temp.seed_run('paid:once','queued')$q$,'23505');
UPDATE ops.run SET status='running';
SELECT pg_temp.expect_error($q$SELECT pg_temp.seed_run('paid:once','queued')$q$,'23505');
UPDATE ops.run SET status='succeeded';
SELECT pg_temp.expect_error($q$SELECT pg_temp.seed_run('paid:once','queued')$q$,'23505');
SELECT pg_temp.seed_run('retryable','failed');
SELECT pg_temp.seed_run('retryable','queued');
SELECT pg_temp.assert_true((SELECT count(*) FROM ops.run WHERE idempotency_key='retryable')=2,
    'failed attempt does not block retry');
SELECT pg_temp.seed_run('cancelled','cancelled');
SELECT pg_temp.seed_run('cancelled','queued');
SELECT pg_temp.expect_error($q$SELECT pg_temp.seed_run('bad-state','invented')$q$,'23514');
