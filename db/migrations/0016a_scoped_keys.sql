-- DC integration correction: preserve the original immutable migrations and
-- surrogate primary keys; provide C's workspace-inclusive reference keys.
SET LOCAL ROLE data_owner;
ALTER TABLE serve.result_input ADD CONSTRAINT result_input_scoped_key
    UNIQUE (workspace_id, result_id, output_row_key, output_column, input_record_id, role);
ALTER TABLE serve.report_item ADD CONSTRAINT report_item_scoped_key
    UNIQUE (workspace_id, report_id, version, item_key);
RESET ROLE;
