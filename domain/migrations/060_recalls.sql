-- 060 撤样登记与撤样单：质量熔断确认某款有错后，按“当场实际领过该款”的工位逐张派单。
-- 同一场活动(campaign)、同一撤样款(variant)、同一工位(workstation) 至多一张撤样单，
-- 原回执照抄五次或领样重试都不会重复派单。

CREATE TABLE recalls_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    campaign TEXT NOT NULL CHECK(length(campaign) BETWEEN 1 AND 80),
    variant TEXT NOT NULL CHECK(length(variant) BETWEEN 1 AND 80),
    trigger_ref TEXT NOT NULL CHECK(length(trigger_ref) BETWEEN 1 AND 80),
    reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 400),
    policy TEXT NOT NULL DEFAULT 'recall' CHECK(policy IN ('recall','notify_only')),
    rank INTEGER NOT NULL,
    score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100),
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1)
);

CREATE INDEX recalls_by_campaign ON recalls_revisions (campaign, ref, revision DESC);
CREATE INDEX recalls_by_timestamp ON recalls_revisions (recorded_at, ref, revision);

CREATE VIEW recalls_current AS
    SELECT r.* FROM recalls_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM recalls_revisions AS v WHERE v.ref=r.ref
    );

CREATE TABLE recall_orders (
    ref TEXT PRIMARY KEY CHECK(length(ref) BETWEEN 1 AND 80),
    recall_ref TEXT NOT NULL CHECK(length(recall_ref) BETWEEN 1 AND 80),
    recall_revision INTEGER NOT NULL CHECK(recall_revision > 0),
    campaign TEXT NOT NULL CHECK(length(campaign) BETWEEN 1 AND 80),
    variant TEXT NOT NULL CHECK(length(variant) BETWEEN 1 AND 80),
    workstation TEXT NOT NULL CHECK(length(workstation) BETWEEN 1 AND 400),
    reader_hash TEXT NOT NULL CHECK(length(reader_hash) = 64),
    day TEXT NOT NULL CHECK(length(day) BETWEEN 1 AND 10),
    lane TEXT NOT NULL CHECK(length(lane) BETWEEN 1 AND 80),
    confirmed_by TEXT NOT NULL CHECK(length(confirmed_by) BETWEEN 1 AND 80),
    status TEXT NOT NULL DEFAULT 'dispatched'
        CHECK(status IN ('issued','dispatched','acknowledged','cancelled')),
    dispatched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (campaign, variant, workstation),
    FOREIGN KEY (recall_ref, recall_revision)
        REFERENCES recalls_revisions (ref, revision)
);

CREATE INDEX recall_orders_by_campaign_variant
    ON recall_orders (campaign, variant, ref);
CREATE INDEX recall_orders_by_workstation
    ON recall_orders (workstation);
CREATE INDEX recall_orders_by_recall
    ON recall_orders (recall_ref, recall_revision);

-- 界面方案共用的底板：丙与甲同底板但验样未完成时，按底板牵连审慎降级。
CREATE TABLE variant_base_plates (
    campaign TEXT NOT NULL CHECK(length(campaign) BETWEEN 1 AND 80),
    variant TEXT NOT NULL CHECK(length(variant) BETWEEN 1 AND 80),
    base_plate TEXT NOT NULL CHECK(length(base_plate) BETWEEN 1 AND 120),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (campaign, variant)
);

-- 领样台账此前只保存 reader 的哈希；保留原始工位号，撤样单才能写明发给哪个工位。
ALTER TABLE proof_assignments ADD COLUMN reader_key TEXT;
