-- TC / K9: source-reported contributions make no claim of commitment/finality.
SET ROLE data_owner;
ALTER TABLE fact.money_flow DROP CONSTRAINT money_flow_kind_check;
ALTER TABLE fact.money_flow ADD CONSTRAINT money_flow_kind_check CHECK(kind IN (
 'budget','planned_disbursement','commitment','award_value','contract_value','amendment',
 'payment','expenditure','final_value','contribution_reported'));
RESET ROLE;
