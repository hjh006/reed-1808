CREATE TABLE IF NOT EXISTS sessions(
 sid uuid PRIMARY KEY, auth text NOT NULL, state jsonb NOT NULL, expires timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS calls(
 id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), model text NOT NULL,
 result text NOT NULL, tokens int, elapsed_us bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS review(
 id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), kind text NOT NULL, mode text NOT NULL, cited boolean NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox(
 seq bigserial PRIMARY KEY, payload jsonb NOT NULL, delivered boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS inbox(id uuid PRIMARY KEY, digest text NOT NULL);
CREATE TABLE IF NOT EXISTS audit(at timestamptz DEFAULT now(), what text NOT NULL);
CREATE TABLE IF NOT EXISTS desk(
 id text PRIMARY KEY, city text NOT NULL, label text NOT NULL, hop int NOT NULL, quota int NOT NULL CHECK(quota>=0)
);
INSERT INTO desk VALUES('r1','岚汐','风铃点',700,2),('r2','岚汐','松石点',350,1),('r3','岚汐','休息点',100,0),('m1','雾屿','浅滩点',550,2) ON CONFLICT DO NOTHING;
