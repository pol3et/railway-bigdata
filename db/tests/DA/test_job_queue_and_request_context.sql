-- PD-D requires a queue independently of the resource lane, and immutable
-- request attribution must survive status updates.
SELECT pg_temp.seed_run('queue-fixture');
SELECT pg_temp.assert_true((SELECT queue_key='scheduled' AND request_id IS NOT NULL FROM ops.run),
    'run records queue and request context');
SELECT pg_temp.assert_true((SELECT queue_key='scheduled' FROM ops.processor), 'processor declares queue');
SELECT pg_temp.expect_error($q$UPDATE ops.run SET queue_key='interactive'$q$,'55000');
SELECT pg_temp.expect_error($q$UPDATE ops.run SET request_id=uuidv7()$q$,'55000');
