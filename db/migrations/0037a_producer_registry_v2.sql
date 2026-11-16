-- Drain acquisition workers before applying; re-register manifests and restart after.
-- Existing queued payloads and every non-schema processor field remain unchanged.
SET LOCAL ROLE data_owner;
LOCK TABLE ops.processor, ops.run IN SHARE ROW EXCLUSIVE MODE;
-- Same transactional migration exception as 0018e; restored before commit.
ALTER TABLE ops.processor DISABLE TRIGGER reject_change;
DO $upgrade$
DECLARE change jsonb; existing jsonb;
BEGIN
  IF EXISTS (SELECT 1 FROM ops.run WHERE status='running' AND processor_key IN
    ('acq.fetch@1','acq.stats_parse@1','acq.projects_parse@1','acq.notice_parse@1')) THEN
    RAISE EXCEPTION 'REGISTRY_JOBS_RUNNING';
  END IF;
  FOR change IN SELECT value FROM jsonb_array_elements($schemas$[
  {
    "key": "acq.fetch@1",
    "field": "result_schema",
    "before": {
      "type": "object",
      "properties": {
        "kind": {
          "enum": [
            "new_bytes",
            "unchanged_hash",
            "not_modified",
            "gone"
          ]
        },
        "artifact_sha": {
          "type": "string"
        },
        "byte_count": {
          "type": "integer"
        },
        "http_status": {
          "type": "integer"
        },
        "headers_subset": {
          "type": "object"
        },
        "injection_suspect": {
          "type": "boolean"
        },
        "handoff": {
          "anyOf": [
            {
              "type": "object",
              "properties": {
                "artifact_sha256": {
                  "type": "string"
                },
                "media_type": {
                  "type": "string"
                },
                "source_url": {
                  "type": "string"
                },
                "captured_at": {
                  "type": "string"
                },
                "retention": {
                  "enum": [
                    "original_bytes"
                  ]
                },
                "display": {
                  "enum": [
                    "full",
                    "excerpt"
                  ]
                },
                "rights_case": {
                  "enum": [
                    "R3"
                  ]
                },
                "priority_class": {
                  "type": "string"
                },
                "trigger": {
                  "type": "string"
                },
                "conversation_id": {
                  "type": [
                    "string",
                    "null"
                  ]
                },
                "turn_id": {
                  "type": [
                    "string",
                    "null"
                  ]
                },
                "pages": {
                  "type": "array",
                  "items": {
                    "type": "integer",
                    "minimum": 1
                  },
                  "maxItems": 100
                }
              },
              "required": [
                "artifact_sha256",
                "media_type",
                "source_url",
                "captured_at",
                "retention",
                "display",
                "rights_case",
                "priority_class",
                "trigger",
                "conversation_id",
                "turn_id"
              ],
              "additionalProperties": false
            },
            {
              "type": "null"
            }
          ]
        }
      },
      "required": [
        "kind",
        "http_status",
        "headers_subset",
        "handoff"
      ],
      "additionalProperties": false
    },
    "after": {
      "type": "object",
      "properties": {
        "kind": {
          "enum": [
            "new_bytes",
            "unchanged_hash",
            "not_modified",
            "gone"
          ]
        },
        "artifact_sha": {
          "type": "string"
        },
        "byte_count": {
          "type": "integer"
        },
        "http_status": {
          "type": "integer"
        },
        "headers_subset": {
          "type": "object"
        },
        "injection_suspect": {
          "type": "boolean"
        },
        "handoff": {
          "anyOf": [
            {
              "type": "object",
              "properties": {
                "artifact_sha256": {
                  "type": "string"
                },
                "media_type": {
                  "type": "string"
                },
                "source_url": {
                  "type": "string"
                },
                "captured_at": {
                  "type": "string"
                },
                "retention": {
                  "enum": [
                    "original_bytes"
                  ]
                },
                "display": {
                  "enum": [
                    "full",
                    "excerpt"
                  ]
                },
                "rights_case": {
                  "enum": [
                    "R3"
                  ]
                },
                "priority_class": {
                  "type": "string"
                },
                "trigger": {
                  "type": "string"
                },
                "conversation_id": {
                  "type": [
                    "string",
                    "null"
                  ]
                },
                "turn_id": {
                  "type": [
                    "string",
                    "null"
                  ]
                },
                "pages": {
                  "type": "array",
                  "items": {
                    "type": "integer",
                    "minimum": 1
                  },
                  "maxItems": 100
                }
              },
              "required": [
                "artifact_sha256",
                "media_type",
                "source_url",
                "captured_at",
                "retention",
                "display",
                "rights_case",
                "priority_class",
                "trigger",
                "conversation_id",
                "turn_id"
              ],
              "additionalProperties": false
            },
            {
              "type": "null"
            }
          ]
        },
        "fetch_id": {
          "type": [
            "string",
            "null"
          ],
          "format": "uuid"
        }
      },
      "required": [
        "kind",
        "http_status",
        "headers_subset",
        "handoff"
      ],
      "additionalProperties": false
    }
  },
  {
    "key": "acq.stats_parse@1",
    "field": "payload_schema",
    "before": {
      "$schema": "https://json-schema.org/draft/2020-12/schema",
      "$id": "https://railway.invalid/contracts/jobs/acq.stats_parse.payload.schema.json",
      "title": "JobAcqStatsParsePayload",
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
    "after": {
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
    }
  },
  {
    "key": "acq.projects_parse@1",
    "field": "payload_schema",
    "before": {
      "$schema": "https://json-schema.org/draft/2020-12/schema",
      "$id": "https://railway.invalid/contracts/jobs/acq.projects_parse.payload.schema.json",
      "title": "JobAcqProjectsParsePayload",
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
    "after": {
      "$schema": "https://json-schema.org/draft/2020-12/schema",
      "$id": "https://railway.invalid/contracts/jobs/acq.projects_parse.payload.schema.json",
      "title": "JobAcqProjectsParsePayload",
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
    }
  },
  {
    "key": "acq.notice_parse@1",
    "field": "payload_schema",
    "before": {
      "$schema": "https://json-schema.org/draft/2020-12/schema",
      "$id": "https://railway.invalid/contracts/jobs/acq.notice_parse.payload.schema.json",
      "title": "JobAcqNoticeParsePayload",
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
    "after": {
      "$schema": "https://json-schema.org/draft/2020-12/schema",
      "$id": "https://railway.invalid/contracts/jobs/acq.notice_parse.payload.schema.json",
      "title": "JobAcqNoticeParsePayload",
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
    }
  }
]$schemas$::jsonb) LOOP
    SELECT to_jsonb(p)->(change->>'field') INTO existing FROM ops.processor p
      WHERE processor_key=change->>'key';
    IF NOT FOUND THEN CONTINUE; END IF;
    IF existing = change->'after' THEN CONTINUE; END IF;
    IF existing IS DISTINCT FROM change->'before' THEN
      RAISE EXCEPTION 'REGISTRY_SCHEMA_DRIFT: % %', change->>'key', change->>'field';
    END IF;
    IF change->>'field' = 'payload_schema' THEN
      UPDATE ops.processor SET payload_schema=change->'after' WHERE processor_key=change->>'key';
    ELSE
      UPDATE ops.processor SET result_schema=change->'after' WHERE processor_key=change->>'key';
    END IF;
  END LOOP;
END
$upgrade$;
ALTER TABLE ops.processor ENABLE TRIGGER reject_change;
RESET ROLE;
