CREATE TABLE fuses_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    exposure_key TEXT NOT NULL CHECK(length(exposure_key) BETWEEN 1 AND 400),
failures INTEGER NOT NULL CHECK (failures BETWEEN 0 AND 100),
threshold INTEGER NOT NULL CHECK (threshold BETWEEN 1 AND 100),
rank INTEGER NOT NULL,
score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
exposures_ref TEXT NOT NULL,
exposures_revision INTEGER NOT NULL,
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES fuses_revisions (ref, revision),
FOREIGN KEY (exposures_ref,exposures_revision) REFERENCES exposures_revisions (ref, revision)
);
CREATE INDEX fuses_unwithdrawn_reference ON fuses_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX fuses_by_timestamp ON fuses_revisions (recorded_at, ref, revision);
CREATE VIEW fuses_current AS
    SELECT r.* FROM fuses_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM fuses_revisions AS v WHERE v.ref=r.ref
    );


CREATE TABLE proof_assignments (
    day TEXT NOT NULL,
    lane TEXT NOT NULL,
    reader TEXT NOT NULL CHECK(length(reader)=64),
    campaign TEXT NOT NULL,
    variant TEXT NOT NULL,
    PRIMARY KEY(day,lane,reader)
);
CREATE INDEX proof_campaign_quota ON proof_assignments(campaign,day);
