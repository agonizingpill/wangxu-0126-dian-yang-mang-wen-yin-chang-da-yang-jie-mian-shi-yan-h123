CREATE TABLE variants_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    campaign_key TEXT NOT NULL CHECK(length(campaign_key) BETWEEN 1 AND 400),
label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 400),
active INTEGER NOT NULL CHECK (active IN (0,1)),
rank INTEGER NOT NULL,
score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
campaigns_ref TEXT NOT NULL,
campaigns_revision INTEGER NOT NULL,
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES variants_revisions (ref, revision),
FOREIGN KEY (campaigns_ref,campaigns_revision) REFERENCES campaigns_revisions (ref, revision)
);
CREATE INDEX variants_unwithdrawn_reference ON variants_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX variants_by_timestamp ON variants_revisions (recorded_at, ref, revision);
CREATE VIEW variants_current AS
    SELECT r.* FROM variants_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM variants_revisions AS v WHERE v.ref=r.ref
    );
