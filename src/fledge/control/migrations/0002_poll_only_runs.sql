-- Runs now come only from a trigger's poll, one per workflow and item. Runs
-- launched by hand are deleted with everything recorded against them, since
-- they may repeat an item and would break the unique key.
DELETE FROM events
WHERE run_id IN (SELECT id FROM runs WHERE origin = 'manual');
DELETE FROM guidance
WHERE run_id IN (SELECT id FROM runs WHERE origin = 'manual');
DELETE FROM calls
WHERE run_id IN (SELECT id FROM runs WHERE origin = 'manual');
DELETE FROM runs WHERE origin = 'manual';

ALTER TABLE runs DROP COLUMN origin;

DROP INDEX runs_workflow_external_id;
ALTER TABLE runs
ADD CONSTRAINT runs_workflow_external_id UNIQUE (workflow, external_id);
