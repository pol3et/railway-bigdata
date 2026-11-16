-- Registered statistics inputs extend the known v2 payload schema.
-- Drain statistics workers; queued legacy payloads and identities stay unchanged.
SET LOCAL ROLE data_owner;
LOCK TABLE ops.processor,ops.run IN SHARE ROW EXCLUSIVE MODE;
ALTER TABLE ops.processor DISABLE TRIGGER reject_change;
DO $upgrade$
DECLARE shapes jsonb:=$schemas${
  "previous": {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://railway.invalid/contracts/jobs/acq.stats_parse.payload.schema.json",
    "title": "JobAcqStatsParsePayload",
    "oneOf": [
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at"
        ],
        "additionalProperties": false
      },
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          },
          "fetch_id": {
            "type": "string",
            "format": "uuid"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at",
          "fetch_id"
        ],
        "additionalProperties": false
      }
    ],
    "type": "object",
    "additionalProperties": false,
    "patternProperties": {
      "^(artifact_sha|parser_id|parser_version|config_digest|source_id|captured_at|fetch_id)$": {}
    }
  },
  "current": {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://railway.invalid/contracts/jobs/acq.stats_parse.payload.schema.json",
    "title": "JobAcqStatsParsePayload",
    "oneOf": [
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at"
        ],
        "additionalProperties": false
      },
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          },
          "input_manifest_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at",
          "input_manifest_sha"
        ],
        "additionalProperties": false
      },
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          },
          "fetch_id": {
            "type": "string",
            "format": "uuid"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at",
          "fetch_id"
        ],
        "additionalProperties": false
      },
      {
        "type": "object",
        "properties": {
          "artifact_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "parser_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "parser_version": {
            "type": "string",
            "minLength": 1,
            "maxLength": 120
          },
          "config_digest": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          },
          "source_id": {
            "type": "string",
            "format": "uuid"
          },
          "captured_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          },
          "fetch_id": {
            "type": "string",
            "format": "uuid"
          },
          "input_manifest_sha": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$"
          }
        },
        "required": [
          "artifact_sha",
          "parser_id",
          "parser_version",
          "config_digest",
          "source_id",
          "captured_at",
          "fetch_id",
          "input_manifest_sha"
        ],
        "additionalProperties": false
      }
    ],
    "type": "object",
    "additionalProperties": false,
    "patternProperties": {
      "^(artifact_sha|parser_id|parser_version|config_digest|source_id|captured_at|fetch_id|input_manifest_sha)$": {}
    }
  }
}$schemas$::jsonb; existing jsonb;
BEGIN
 IF EXISTS(SELECT FROM ops.run WHERE processor_key='acq.stats_parse@1' AND status='running') THEN
  RAISE EXCEPTION 'REGISTRY_JOBS_RUNNING'; END IF;
 SELECT payload_schema INTO existing FROM ops.processor WHERE processor_key='acq.stats_parse@1';
 IF NOT FOUND OR existing=shapes->'current' THEN RETURN; END IF;
 IF existing IS DISTINCT FROM shapes->'previous' THEN
  RAISE EXCEPTION 'REGISTRY_SCHEMA_DRIFT: acq.stats_parse@1 payload_schema'; END IF;
 UPDATE ops.processor SET payload_schema=shapes->'current' WHERE processor_key='acq.stats_parse@1';
END $upgrade$;
ALTER TABLE ops.processor ENABLE TRIGGER reject_change;
RESET ROLE;
