-- Disposable database only. Roll back all synthetic writes.
BEGIN;
DO $$
BEGIN
    ASSERT (SELECT status FROM enqueue_step('regression', 'ingest', 1, 'normal', 'url')) = 'queued';
    PERFORM enqueue_step('regression', 'ingest', 1, 'normal', 'url');
    ASSERT (SELECT step FROM claim_step()) = 'ingest';
    ASSERT NOT EXISTS (SELECT FROM claim_step());
    PERFORM finish_step('regression', 'ingest', 1, 'succeeded', 'articles');
    ASSERT (SELECT status FROM step_result('regression', 'ingest', 1)) = 'succeeded';
    PERFORM enqueue_step('regression', 'generate', 1, 'normal', 'url');
    ASSERT (SELECT artifact FROM claim_step()) = 'articles';
    PERFORM finish_step('regression', 'generate', 1, 'transient', NULL);
    PERFORM enqueue_step('regression', 'generate', 2, 'normal', 'url');
    ASSERT (SELECT attempt FROM claim_step()) = 2;
    PERFORM finish_step('regression', 'generate', 2, 'contract', NULL);
    BEGIN
        PERFORM enqueue_step('regression', 'generate', 3, 'normal', 'url');
        RAISE ASSERT_FAILURE USING MESSAGE = 'Contract error allowed another attempt';
    EXCEPTION WHEN raise_exception THEN NULL;
    END;
    ASSERT NOT has_table_privilege('cadence_flow','public.steps','SELECT');
    ASSERT NOT has_function_privilege('cadence_flow','public.claim_step()','EXECUTE');
END $$;
ROLLBACK;
