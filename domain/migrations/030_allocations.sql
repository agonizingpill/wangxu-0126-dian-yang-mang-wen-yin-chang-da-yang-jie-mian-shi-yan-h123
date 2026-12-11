CREATE TABLE allocations_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    variant_key TEXT NOT NULL CHECK(length(variant_key) BETWEEN 1 AND 400),
percent INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 100),
exclusive INTEGER NOT NULL CHECK (exclusive IN (0,1)),
rank INTEGER NOT NULL,
score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
variants_ref TEXT NOT NULL,
variants_revision INTEGER NOT NULL,
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES allocations_revisions (ref, revision),
FOREIGN KEY (variants_ref,variants_revision) REFERENCES variants_revisions (ref, revision)
);
CREATE INDEX allocations_unwithdrawn_reference ON allocations_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX allocations_by_timestamp ON allocations_revisions (recorded_at, ref, revision);
CREATE VIEW allocations_current AS
    SELECT r.* FROM allocations_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM allocations_revisions AS v WHERE v.ref=r.ref
    );
