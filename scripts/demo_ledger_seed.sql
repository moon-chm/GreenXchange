-- DEMO ONLY: 7 sample entries for the GXC reward ledger of one account.
--
-- Read before running:
--   * The ledger is append-only (a database trigger blocks UPDATE and DELETE), so these rows
--     CANNOT be removed afterwards without disabling that trigger.
--   * These credits do not come from reviewed evidence. They are labelled DEMO_SEED in
--     trigger_event so they can always be told apart from real rewards.
--   * Run this against the database you want to show the demo on (for the live site that is the
--     Render PostgreSQL database), for example from the Render "psql" shell:
--         \set email 'you@example.com'
--         \i scripts/demo_ledger_seed.sql
--   * Run it once. Run scripts/seed_demo_data.py first so the plants exist.

BEGIN;

WITH u AS (SELECT id FROM users WHERE email = lower(:'email')),
rows(n, days_ago, points, event, plant_name, snapshot) AS (
  VALUES
    (1, 45,  50, 'DEMO_SEED: new plant approved',            'Neem by the gate',  50),
    (2, 38,  10, 'DEMO_SEED: growth photo approved',         'Neem by the gate',  60),
    (3, 30,  10, 'DEMO_SEED: growth photo approved',         'Neem by the gate',  70),
    (4, 24,  10, 'DEMO_SEED: growth photo approved',         'Neem by the gate',  80),
    (5, 20,  50, 'DEMO_SEED: new plant approved',            'Balcony Tulsi',    130),
    (6, 12, -30, 'DEMO_SEED: MARKETPLACE_REDEEM_TREE PLANTER', NULL,             100),
    (7,  5,  10, 'DEMO_SEED: growth photo approved',         'Balcony Tulsi',    110)
)
INSERT INTO reward_transactions (id, user_id, plant_id, points, trigger_event, balance_snapshot, created_at)
SELECT gen_random_uuid(),
       u.id,
       (SELECT p.id FROM plants p WHERE p.owner_id = u.id AND p.common_name = rows.plant_name LIMIT 1),
       rows.points,
       rows.event,
       rows.snapshot,
       now() - (rows.days_ago || ' days')::interval
FROM u, rows
ORDER BY rows.n;

-- Check: the balance should now include +110 from these rows.
SELECT coalesce(sum(points), 0) AS balance_after
FROM reward_transactions WHERE user_id = (SELECT id FROM users WHERE email = lower(:'email'));

COMMIT;
