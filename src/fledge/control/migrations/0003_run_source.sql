-- Where a run's work came from, as the web view shows it: the trigger's kind
-- and label, and the item's short ref. Stored per run so old runs still read
-- correctly after a trigger is renamed or removed. Not every source has a
-- page to link to, so url becomes optional.
ALTER TABLE runs
    ADD COLUMN source_kind text,
    ADD COLUMN source_label text,
    ADD COLUMN ref text,
    ALTER COLUMN url DROP NOT NULL;

-- Until now the GitHub issues trigger was the only built-in one, and its
-- runs are recognisable by their issue URL.
UPDATE runs
SET
    source_kind = 'github.issue',
    source_label = 'GitHub issue',
    ref = regexp_replace(
        url, '^https://github\.com/([^/]+/[^/]+)/issues/([0-9]+)$', '\1#\2'
    )
WHERE url ~ '^https://github\.com/[^/]+/[^/]+/issues/[0-9]+$';

-- Runs from any other trigger cannot be identified after the fact, so they
-- are labelled with their workflow's name.
UPDATE runs
SET source_kind = 'unknown', source_label = workflow
WHERE source_kind IS NULL;

ALTER TABLE runs
    ALTER COLUMN source_kind SET NOT NULL,
    ALTER COLUMN source_label SET NOT NULL;
