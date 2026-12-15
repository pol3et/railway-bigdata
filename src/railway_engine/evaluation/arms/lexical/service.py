"""One fresh synthesis, no router, tool execution, repair or retry."""

import asyncio
import re
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import asdict

import httpx
import psycopg
from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from railway_engine.contracts import RequestContext, StreamChatRequest, StreamEvent
from railway_engine.evaluation.checkpoint.corpus import empty_state
from railway_engine.models.gateway import encoded
from railway_engine.models.settings import ModelUnavailable
from railway_engine.models.transport import build_request
from railway_engine.review import canonical, digest

from . import prompt
from .retrieval import retrieve
from .types import TrialBinding, profile_digest


class Failure(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def check(cancel, deadline):
    if cancel.is_set():
        raise Failure("CANCELLED")
    if time.monotonic() >= deadline:
        raise Failure("TIMEOUT")


async def settled_worker(function, cancel, deadline):
    """Shield the thread until settlement; coroutine cancellation is not thread cancellation."""
    signal = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(function, signal))
    try:
        while not worker.done():
            if cancel.is_set() or time.monotonic() >= deadline:
                signal.set()
            await asyncio.wait({worker}, timeout=0.02)
        return worker.result()
    except asyncio.CancelledError:
        signal.set()
        # Ledger/storage settlement currently has no timeout. Preserve that known
        # dependency and never return a late answer or launch a replacement call.
        while not worker.done():
            try:
                await asyncio.wait({worker}, timeout=0.02)
            except asyncio.CancelledError:
                continue
        worker.exception()  # Retrieve any provider failure; the terminal remains cancelled.
        raise Failure("CANCELLED") from None


def preflight(binding, gateway, workspace, conversation, request, context):
    validator("schema/request-context.schema.json").validate(context)
    try:
        validator("schema/stream.schema.json#/$defs/ChatRequest").validate(request)
    except ValidationError:
        raise Failure("INVALID_INPUT") from None
    if (
        context["workspace_id"] != workspace
        or gateway.workspace_id != workspace
        or context["conversation_id"] != conversation
        or request["conversation_id"] != conversation
        or not context["agent_run_id"]
        or context["origin"] != "chat"
    ):
        raise Failure("CORPUS_MISMATCH")
    if (
        request["selection"]
        or request["answer_to"]
        or request["report_id"] != binding.report_id
        or context["task"] is not None
    ):
        raise Failure("CORPUS_MISMATCH")
    if binding.pins.scope is not None and binding.pins.scope.context_json != canonical(context):
        raise Failure("CORPUS_MISMATCH")
    identity = binding.identity
    if (
        not identity.experiment_id
        or not identity.case_id
        or type(identity.case_version) is not int
        or identity.case_version < 1
        or type(identity.repeat) is not int
        or identity.repeat < 1
        or not binding.exposure_receipt
    ):
        raise Failure("CORPUS_MISMATCH")
    if any(
        not re.fullmatch("[a-f0-9]{64}", h)
        for h in (
            binding.pins.corpus_sha256,
            binding.profile_sha256,
            binding.start_state_sha256,
        )
    ):
        raise Failure("CORPUS_MISMATCH")
    if profile_digest(
        gateway.profile
    ) != binding.profile_sha256 or binding.start_state_sha256 != digest(empty_state()):
        raise Failure("CORPUS_MISMATCH")
    query = request["message"]["text"]
    if not query.strip() or len(query) > prompt.MAX_QUERY_CHARS:
        raise Failure("INVALID_INPUT")
    caps = gateway.profile.capabilities
    if (
        not gateway.profile.capability_record_sha
        or not all(
            caps.get(k) is True
            for k in ("tool_calling", "named_tool_choice", "forced_final")
        )
        or type(caps.get("input_token_upper_bound")) is not int
        or caps["input_token_upper_bound"] <= 0
    ):
        raise Failure("MODEL_UNAVAILABLE")
    return query


def make_arm(*, binding: TrialBinding, connection, gateway, record):
    """EH must claim the trial durably and verify pins before constructing this callable.

    record is synchronous and durable: failure before dispatch prevents paid work;
    failure after dispatch propagates to the host as an unresolved journal outcome.
    """

    async def run_turn(
        workspace_id: str,
        conversation_id: str,
        user_message: StreamChatRequest,
        *,
        context: RequestContext,
        cancel: asyncio.Event,
        deadline: float,
    ) -> AsyncIterator[StreamEvent]:
        start = time.monotonic()
        seq = 0
        cost = 0
        reason, status = "MODEL_UNAVAILABLE", "failed"

        def event(kind, data, part):
            nonlocal seq
            seq += 1
            value = {"seq": seq, "type": kind, "data": data, "part_id": part}
            validator("schema/stream.schema.json").validate(value)
            return value

        try:
            check(cancel, deadline - prompt.FINISHING_RESERVE)
            query = preflight(
                binding, gateway, workspace_id, conversation_id, user_message, context
            )
            record(
                {
                    "kind": "input",
                    "trial": dict(asdict(binding.identity), arm="lexical"),
                    "trial_sha256": binding.identity.sha256,
                    "agent_run_id": context["agent_run_id"],
                    "corpus_sha256": binding.pins.corpus_sha256,
                    "start_state_sha256": binding.start_state_sha256,
                    "profile_sha256": binding.profile_sha256,
                    "exposure_receipt": binding.exposure_receipt,
                    "input_sha256": digest(user_message),
                    "config_sha256": digest(
                        {
                            "top_k": 5,
                            "keyword_engine": "builtin",
                            "max_query_chars": 240,
                            "max_passage_chars": 1500,
                            "output_tokens": 2048,
                            "finishing_reserve": 6,
                        }
                    ),
                }
            )
            try:
                found = await settled_worker(
                    lambda signal: retrieve(
                        connection, query, binding.pins, deadline=deadline, cancel=signal
                    ),
                    cancel,
                    deadline - prompt.FINISHING_RESERVE,
                )
            except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
                # A bounded SQL read can fail while the turn still has time.
                # Do not misreport it as an expired turn or dispatch synthesis.
                check(cancel, deadline - prompt.FINISHING_RESERVE)
                raise Failure("RETRIEVAL_UNAVAILABLE") from None
            check(cancel, deadline - prompt.FINISHING_RESERVE)
            sources = []
            for p in found.passages:
                source = dict(binding.pins.sources[p["evidence_id"]])
                validator("schema/stream.schema.json#/$defs/Source").validate(source)
                sources.append(source)
            model_messages, tool = (
                prompt.messages(query, found.passages),
                prompt.definition(),
            )
            # Keep quote windows intact. Trial-only source overlays travel beside
            # them, using the same evidence-view observer as the agent arms.
            from railway_engine.tools.evidence.trial import deliver
            view = deliver('lexical', 'retrieve', {'passages': list(found.passages)}, context)
            if view.get('case_sources'):
                import json
                content = json.loads(model_messages[1]['content'])
                content['case_sources'] = view['case_sources']
                model_messages[1]['content'] = canonical(content)
            record(
                {
                    "kind": "retrieval",
                    "projection_sha256": found.projection_sha256,
                    "eligible_chunk_ids": list(found.eligible_chunk_ids),
                    "chunk_ids": list(found.chunk_ids),
                    "scores": list(found.scores),
                    "passage_ids": [p["passage_id"] for p in found.passages],
                    "windows": list(found.passages),
                    "sources": sources,
                }
            )
            deliver('model', 'synthesis', model_messages, context)
            payload = build_request(
                gateway.profile,
                model_messages,
                [tool],
                None,
                None,
                prompt.MAX_OUTPUT_TOKENS,
                "final_answer",
            )
            if (
                len(encoded(payload))
                > gateway.profile.capabilities["input_token_upper_bound"]
            ):
                raise Failure("MODEL_UNAVAILABLE")
            record(
                {
                    "kind": "dispatch",
                    "prompt_sha256": digest(model_messages),
                    "contract_sha256": digest(tool["parameters"]),
                    "messages": model_messages,
                    "trial_sha256": binding.identity.sha256,
                }
            )
            check(cancel, deadline - prompt.FINISHING_RESERVE)
            cost = None

            def synthesize(signal):
                try:
                    return gateway.complete(
                        "eval.case",
                        model_messages,
                        [tool],
                        None,
                        None,
                        {
                            "kind": "agent",
                            "agent_run_id": context["agent_run_id"],
                            "tool_call_id": None,
                            "step": 1,
                        },
                        "batch",
                        prompt_version="lexical/1:" + binding.identity.sha256,
                        tool_choice="final_answer",
                        max_output_tokens=2048,
                        reuse=False,
                        deadline=deadline - 6,
                        cancel=signal,
                    )
                except TimeoutError:
                    raise
                except psycopg.Error as exc:
                    record(
                        {
                            "kind": "model_failure",
                            "error_type": type(exc).__name__,
                            "sqlstate": exc.sqlstate,
                            "agent_run_id": context["agent_run_id"],
                        }
                    )
                    if isinstance(
                        exc,
                        (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable),
                    ):
                        raise TimeoutError("Model database deadline") from exc
                    raise ModelUnavailable(
                        "Model database admission or settlement unavailable"
                    ) from exc
                except OSError as exc:
                    raise ModelUnavailable(
                        "Provider transport or settlement unavailable"
                    ) from exc

            reply = await settled_worker(synthesize, cancel, deadline - 6)
            cost = reply.get("cost", {}).get("settled")
            call = reply.get("tool_call") or {}
            record(
                {
                    "kind": "response",
                    "draft": call.get("arguments"),
                    "response": reply,
                    "attempt_id": reply.get("attempt_id"),
                    "fresh": bool(reply.get("attempt_id"))
                    and not reply.get("reused_from"),
                    "reused_from": reply.get("reused_from"),
                    "latency_ms": int((time.monotonic() - start) * 1000),
                    "cost_micro_usd": cost,
                }
            )
            check(cancel, deadline - 6)
            if (
                not reply.get("attempt_id")
                or reply.get("reused_from")
                or call.get("name") != "final_answer"
                or not call.get("call_id")
                or reply.get("tool_calls")
            ):
                raise Failure("INVALID_MODEL_OUTPUT")
            if cost is None:
                raise Failure("MODEL_UNAVAILABLE")
            try:
                answer = prompt.resolve_answer(call["arguments"], found.passages)
            except (ValueError, KeyError, TypeError, ValidationError):
                raise Failure("INVALID_MODEL_OUTPUT") from None
            check(cancel, deadline)
            emitted = set()
            for source in sources:
                check(cancel, deadline)
                if source["evidence_id"] not in emitted:
                    emitted.add(source["evidence_id"])
                    yield event("data-source", source, "ev:" + source["evidence_id"])
            check(cancel, deadline)
            yield event("data-answer", answer, "a:" + context["agent_run_id"])
            status = answer["status"]
            reason = "answered" if status == "completed" else "NO_EVIDENCE"
        except Failure as exc:
            reason = exc.reason
        except TimeoutError:
            reason = "CANCELLED" if cancel.is_set() else "TIMEOUT"
        except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
            reason = "TIMEOUT"
        except psycopg.Error:
            reason = "CORPUS_MISMATCH"
        except (ValueError, KeyError, TypeError, ValidationError):
            reason = "CORPUS_MISMATCH" if cost == 0 else "INVALID_MODEL_OUTPUT"
        except (ModelUnavailable, RuntimeError, httpx.HTTPError):
            reason = "MODEL_UNAVAILABLE"
        if reason == "CANCELLED":
            status = "cancelled"
        record(
            {
                "kind": "terminal",
                "reason": reason,
                "status": status,
                "cost_micro_usd": cost,
                "unresolved": cost is None,
                "agent_run_id": context["agent_run_id"],
            }
        )
        yield event(
            "data-run",
            {
                "status": status,
                "finish_reason": reason,
                "widget_ids": [],
                "latency_ms": int((time.monotonic() - start) * 1000),
                "first_widget_ms": None,
                "spend_micros": cost,
                "budget": "settled" if cost is not None else "reserved",
            },
            "r:" + context["agent_run_id"],
        )

    return run_turn
