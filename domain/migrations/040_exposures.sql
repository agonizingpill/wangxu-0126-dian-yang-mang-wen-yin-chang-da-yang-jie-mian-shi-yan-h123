CREATE TABLE exposures_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    allocation_key TEXT NOT NULL CHECK(length(allocation_key) BETWEEN 1 AND 400),
actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 400),
converted INTEGER NOT NULL CHECK (converted IN (0,1)),
rank INTEGER NOT NULL,
score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
allocations_ref TEXT NOT NULL,
allocations_revision INTEGER NOT NULL,
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES exposures_revisions (ref, revision),
FOREIGN KEY (allocations_ref,allocations_revision) REFERENCES allocations_revisions (ref, revision)
);
CREATE INDEX exposures_unwithdrawn_reference ON exposures_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX exposures_by_timestamp ON exposures_revisions (recorded_at, ref, revision);
CREATE VIEW exposures_current AS
    SELECT r.* FROM exposures_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM exposures_revisions AS v WHERE v.ref=r.ref
    );
