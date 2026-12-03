-- What each agent turn consumed, as its harness reported it. One row per
-- turn, against the step that ran it, so a step that fails after several
-- turns keeps the usage of the turns before.
CREATE TABLE usage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES runs (id),
    call_id uuid NOT NULL REFERENCES calls (id),
    agent text NOT NULL,
    model text,
    -- Every input token, including the cached ones.
    input_tokens bigint NOT NULL,
    cached_input_tokens bigint NOT NULL,
    output_tokens bigint NOT NULL,
    -- NULL when the harness reports tokens only.
    cost_usd numeric(12, 6),
    at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX usage_run_id ON usage (run_id);

-- When the run's pull request merged.
ALTER TABLE runs ADD COLUMN merged_at timestamptz;
