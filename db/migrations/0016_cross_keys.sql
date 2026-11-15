-- DC: M 7.3 step 16. Deferred in migration order, checked immediately on write.
ALTER TABLE ops.run ADD CONSTRAINT run_conversation_fk
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.run ADD CONSTRAINT run_agent_run_fk
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.run ADD CONSTRAINT run_conversation_agent_fk
    FOREIGN KEY (workspace_id, conversation_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, conversation_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.run_event ADD CONSTRAINT run_event_conversation_fk
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT;

ALTER TABLE ops.model_call ADD CONSTRAINT model_call_agent_run_fk
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.model_call ADD CONSTRAINT model_call_tool_call_fk
    FOREIGN KEY (workspace_id, tool_call_id) REFERENCES conv.tool_call(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.model_call ADD CONSTRAINT model_call_agent_tool_fk
    FOREIGN KEY (workspace_id, agent_run_id, tool_call_id) REFERENCES conv.tool_call(workspace_id, agent_run_id, id) ON DELETE RESTRICT;
ALTER TABLE ops.model_call ADD CONSTRAINT model_call_reading_fk
    FOREIGN KEY (reading_id) REFERENCES core.reading(id) ON DELETE RESTRICT;

ALTER TABLE ops.spend_entry ADD CONSTRAINT spend_entry_agent_run_fk
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE acq.link_ref ADD CONSTRAINT link_ref_found_in_record_fk
    FOREIGN KEY (found_in_record_id) REFERENCES core.record(id) ON DELETE RESTRICT;
ALTER TABLE acq.fetch_request ADD CONSTRAINT fetch_request_conversation_fk
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT;
