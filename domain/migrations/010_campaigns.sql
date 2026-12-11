CREATE TABLE campaigns_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    client TEXT NOT NULL CHECK(length(client) BETWEEN 1 AND 400),
quota INTEGER NOT NULL CHECK (quota BETWEEN 1 AND 10000),
rank INTEGER NOT NULL,
score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES campaigns_revisions (ref, revision)
);
CREATE INDEX campaigns_unwithdrawn_reference ON campaigns_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX campaigns_by_timestamp ON campaigns_revisions (recorded_at, ref, revision);
CREATE VIEW campaigns_current AS
    SELECT r.* FROM campaigns_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM campaigns_revisions AS v WHERE v.ref=r.ref
    );
