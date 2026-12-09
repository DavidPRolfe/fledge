-- The pull requests a run opened, so the run page can link them.
CREATE TABLE pull_requests (
    run_id uuid NOT NULL REFERENCES runs (id),
    url text NOT NULL,
    state text NOT NULL CHECK (state IN ('draft', 'open', 'merged', 'closed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, url)
);
