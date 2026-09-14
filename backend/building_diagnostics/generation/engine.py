"""Generation engine — W6 orchestrator.

Takes a `RetrievalResult` from the W5 retrieval engine and returns a grounded
`GenerationResult`. Three responsibilities:

  1. I-don't-know gates — check conditions that require a structured decline
     before touching the LLM.
  2. FDD supplementary data — for fdd_fault_explain, fetch per-point timeseries
     window stats from RDS so the prompt and guard have live numbers.
  3. Hallucination guard — after generation, verify every number in the response
     against `result.grounded_values`. One retry with a stricter system prompt if
     any ungrounded numbers are found; return `grounding_ok=False` if still failing.

The LLM call uses the Anthropic SDK directly (no LlamaIndex wrapper). Model and
max_tokens are both routed by intent: FDD_FAULT_EXPLAIN uses Sonnet + 2048 tokens
(full 5-step diagnostic); all other paths use Haiku + 1024 tokens (data narration).
"""

from __future__ import annotations

import json
import re

import anthropic
from functools import lru_cache

from building_diagnostics import obs
from building_diagnostics.db import queries
from building_diagnostics.retrieval.result import Intent, RetrievalResult, Sufficiency
from building_diagnostics.settings import get_settings

from . import cost, guard, prompts
from .types import GenerationResult

_MAX_TOKENS_FDD = 2048          # 5-step diagnostic with sensor table needs room
_MAX_TOKENS_FDD_CONCISE = 1280  # concise-mode FDD — room for 3 causes + 4 checks
_MAX_TOKENS_DEFAULT = 1024      # data narration paths


@lru_cache(maxsize=1)
def _client() -> anthropic.Anthropic:
    """Cached Anthropic client — one instance for the process lifetime."""
    return anthropic.Anthropic(api_key=get_settings().anthropic_api_key)


@lru_cache(maxsize=1)
def _gemini_client():
    """Cached Gemini client — built lazily so anthropic-only runs need no genai/key."""
    from google import genai

    return genai.Client(api_key=get_settings().gemini_api_key)


def generate(
    result: RetrievalResult, *, concise: bool | None = None
) -> GenerationResult:
    """Generate a grounded answer for a retrieval result.

    `concise` overrides the `GENERATION_CONCISE` setting per call (used by the
    latency A/B); None means use the configured default.
    """

    # ── 1. I-don't-know gates ─────────────────────────────────────────────────

    if result.sufficiency == Sufficiency.DECLINE:
        reason = result.notes[-1] if result.notes else "no matching data found"
        return GenerationResult.decline(
            result.path, reason, citations=result.citations, notes=result.notes
        )

    if result.path == Intent.FDD_FAULT_EXPLAIN:
        if not result.rds_rows and not result.params.get("sensor_window"):
            return GenerationResult.decline(
                result.path,
                "no matching fault events found for that equipment and time window",
                citations=result.citations,
                notes=result.notes,
            )

    # ── 2. Supplementary data for FDD ────────────────────────────────────────

    window_stats, dis_by_id = _prepare_fdd_grounding(result)

    # ── 3. Build prompt + call LLM ────────────────────────────────────────────

    settings = get_settings()
    is_fdd = result.path == Intent.FDD_FAULT_EXPLAIN
    concise = settings.generation_concise if concise is None else concise
    if is_fdd:
        max_tokens = _MAX_TOKENS_FDD_CONCISE if concise else _MAX_TOKENS_FDD
    else:
        max_tokens = _MAX_TOKENS_DEFAULT

    # Provider/model routing — fully pluggable (see `_PROVIDERS`). GENERATION_PROVIDER
    # selects the backend ("gemini" bills our own key, off the shared Anthropic cap);
    # GENERATION_MODEL pins an exact model, else per-provider defaults apply.
    provider = settings.generation_provider.lower()
    call = _PROVIDERS.get(provider)
    if call is None:
        raise ValueError(
            f"unknown generation_provider {provider!r}; known: {sorted(_PROVIDERS)}"
        )
    model = settings.generation_model.strip() or _default_model(provider, is_fdd)

    # FDD answers are generated as a bounded schema (DIAGNOSIS_SCHEMA) when the provider
    # supports it — capping length cuts cost and the stray derived numbers that trip the
    # guard. Any structured failure falls back to free prose so a question never errors.
    structured_call = _STRUCTURED_PROVIDERS.get(provider) if is_fdd else None
    used_structured = False

    def _generate(strict: bool) -> str:
        nonlocal used_structured
        if structured_call is not None:
            system, user = prompts.build_structured(
                result, window_stats=window_stats, dis_by_id=dis_by_id,
                strict=strict, concise=concise,
            )
            try:
                obj = structured_call(
                    system, user, prompts.DIAGNOSIS_SCHEMA,
                    model=model, max_tokens=max_tokens,
                )
                used_structured = True
                return prompts.render_diagnosis(obj)
            except Exception:
                pass  # fall through to prose generation
        builder = prompts.build_strict if strict else prompts.build
        system, user = builder(result, window_stats=window_stats, dis_by_id=dis_by_id)
        return call(system, user, model=model, max_tokens=max_tokens)

    answer = _generate(strict=False)

    # ── 4. Hallucination guard ────────────────────────────────────────────────

    with obs.span("guard"):
        bad = guard.ungrounded_numbers(answer, result.grounded_values)
    retry_count = 0
    grounding_ok = True

    if bad:
        answer = _generate(strict=True)
        retry_count = 1
        with obs.span("guard", retry=True):
            grounding_ok = not guard.ungrounded_numbers(answer, result.grounded_values)

    extra_notes = result.notes.copy()
    if used_structured:
        extra_notes.append("generation: structured")

    # If the retry still leaves unverified numbers, do not surface an
    # answer that contains them — fall back to a structured decline. Better to say
    # "I don't know" than to display a number we cannot ground.
    if not grounding_ok:
        return GenerationResult.grounding_declined(
            result.path,
            citations=result.citations,
            notes=extra_notes,
            model=model,
            retry_count=retry_count,
        )

    return GenerationResult(
        answer=answer,
        intent=result.path,
        sufficiency=result.sufficiency,
        citations=result.citations,
        grounding_ok=grounding_ok,
        retry_count=retry_count,
        model=model,
        notes=extra_notes,
    )


def _prepare_fdd_grounding(
    result: RetrievalResult,
) -> tuple[list[dict], dict[int, tuple[str, str]]]:
    """Fetch FDD window stats and extend `grounded_values` so the guard accepts the
    numbers the diagnosis may echo. Returns (window_stats, dis_by_id). No-op (empty)
    for non-FDD results. Extracted so `generate()` and `generate_stream()` share it."""
    window_stats: list[dict] = []
    dis_by_id: dict[int, tuple[str, str]] = {}

    if result.path != Intent.FDD_FAULT_EXPLAIN:
        return window_stats, dis_by_id
    if not result.rds_rows:
        # No labelled fault — still expose the all-sensor window for a "why at t?" ask.
        sw = result.params.get("sensor_window") or {}
        return list(sw.get("stats") or []), {
            s["topic_id"]: (s.get("dis") or str(s["topic_id"]), s.get("unit") or "")
            for s in sw.get("stats") or []
            if s.get("topic_id") is not None
        }

    equipment_id: int | None = result.params.get("equipment_id")
    if equipment_id:
        try:
            topics = queries.topics_for_equipment(equipment_id)
            dis_by_id = {
                t["topic_id"]: (t["dis"], t.get("unit") or "") for t in topics
            }
        except Exception:
            pass

    # Only use related_point_ids from the fault_context payload — these are the
    # points the ingestion pipeline identified as relevant to the fault. Resolve
    # the fault_context doc explicitly rather than assuming it is retrieved_docs[0]:
    # if doc ordering ever changes, position-indexing would silently drop the ids
    # and regress the grounding guard. When no fault_context doc was retrieved,
    # skip window stats rather than dumping all equipment topics into the prompt.
    fault_doc = next(
        (
            doc
            for doc in result.retrieved_docs
            if doc.payload.get("doc_type") == "fault_context"
        ),
        None,
    )
    related_ids: list[int] = (
        fault_doc.payload.get("related_point_ids", []) if fault_doc else []
    )

    ev = result.rds_rows[0]
    start, end = ev.get("start_time"), ev.get("end_time")
    if related_ids and start and end:
        try:
            window_stats = queries.window_summaries(related_ids, start, end)
            src = f"window:{ev.get('event_id', '?')}"
            for s in window_stats:
                tid = s["topic_id"]
                dis, unit = dis_by_id.get(tid, (str(tid), ""))
                for stat_key, label in [
                    ("min_value", "min"),
                    ("max_value", "max"),
                    ("mean_value", "mean"),
                    ("std_value", "std"),
                    ("last_value", "last"),
                ]:
                    if s.get(stat_key) is not None:
                        result.add_grounded(
                            f"{dis}.{label}", float(s[stat_key]), unit, src
                        )
                # The model routinely states a point's swing (max - min) as a
                # derived fact; ground it so the guard accepts the correct value.
                if s.get("max_value") is not None and s.get("min_value") is not None:
                    result.add_grounded(
                        f"{dis}.range",
                        float(s["max_value"]) - float(s["min_value"]),
                        unit,
                        src,
                    )
        except Exception:
            pass

    # Ground the aggregate fault quantities the 5-step prompt elicits — total
    # duration (sum of event durations) and event count — so the guard accepts
    # them as the correct derivations they are, not as fabricated numbers.
    durations = [
        float(e["dur_min"]) for e in result.rds_rows if e.get("dur_min") is not None
    ]
    if durations:
        result.add_grounded("fault.total_duration", sum(durations), "min", "events")
        result.add_grounded("fault.event_count", float(len(durations)), "", "events")

    return window_stats, dis_by_id


def generate_stream(result: RetrievalResult, *, concise: bool | None = None):
    """Streaming variant of `generate()` — yields (kind, payload) events:

      ("delta", str)         incremental answer text as the model produces it
      ("replace", str)       full answer text that supersedes what was streamed
                             (emitted only when the guard rejected the first pass)
      ("final", GenerationResult)   terminal event with the authoritative result

    Time-to-first-token is ~1-2s (the model's first tokens) instead of ~20s. The
    first pass streams a fast prose answer; if the hallucination guard finds an
    ungrounded number, we fall back to the full guarded `generate()` (structured,
    with its own retry) and emit its answer as a "replace" — so the FINAL text is
    always guard-verified. Non-Anthropic providers stream the whole answer in one
    delta (no partial stream), preserving behaviour.
    """
    # ── 1. I-don't-know gates (identical to generate) — no streaming needed ──
    if result.sufficiency == Sufficiency.DECLINE:
        reason = result.notes[-1] if result.notes else "no matching data found"
        gr = GenerationResult.decline(
            result.path, reason, citations=result.citations, notes=result.notes
        )
        yield ("delta", gr.answer)
        yield ("final", gr)
        return
    if result.path == Intent.FDD_FAULT_EXPLAIN and not result.rds_rows and not result.params.get("sensor_window"):
        gr = GenerationResult.decline(
            result.path,
            "no matching fault events found for that equipment and time window",
            citations=result.citations,
            notes=result.notes,
        )
        yield ("delta", gr.answer)
        yield ("final", gr)
        return

    settings = get_settings()
    is_fdd = result.path == Intent.FDD_FAULT_EXPLAIN
    concise = settings.generation_concise if concise is None else concise
    provider = settings.generation_provider.lower()

    window_stats, dis_by_id = _prepare_fdd_grounding(result)

    # Only Anthropic streams natively here; other providers reuse the sync path.
    if provider != "anthropic":
        gr = generate(result, concise=concise)
        yield ("delta", gr.answer)
        yield ("final", gr)
        return

    model = settings.generation_model.strip() or _default_model(provider, is_fdd)
    max_tokens = (
        (_MAX_TOKENS_FDD_CONCISE if concise else _MAX_TOKENS_FDD)
        if is_fdd
        else _MAX_TOKENS_DEFAULT
    )

    # First pass streams live. FDD uses the SAME structured tool call as the
    # non-streamed path (so accuracy — and thus the guard's replace rate — is
    # unchanged), rendered section-by-section as each completes. Other paths stream
    # the prose narration token-by-token.
    parts: list[str] = []
    if is_fdd and provider in _STRUCTURED_PROVIDERS:
        system, user = prompts.build_structured(
            result, window_stats=window_stats, dis_by_id=dis_by_id, concise=concise
        )
        for chunk in _call_claude_structured_stream(
            system, user, prompts.DIAGNOSIS_SCHEMA, model=model, max_tokens=max_tokens
        ):
            parts.append(chunk)
            yield ("delta", chunk)
    else:
        system, user = prompts.build(
            result, window_stats=window_stats, dis_by_id=dis_by_id
        )
        for chunk in _call_claude_stream(
            system, user, model=model, max_tokens=max_tokens
        ):
            parts.append(chunk)
            yield ("delta", chunk)
    answer = "".join(parts)

    # Verify. A clean first pass is kept as-is (the common case → no flicker).
    grounding_ok = True
    retry_count = 0
    sufficiency = result.sufficiency
    if guard.ungrounded_numbers(answer, result.grounded_values):
        # Rare: fall back to the authoritative guarded generation and replace. That
        # Generation declines if its own retry still fails to ground,
        # so the replacement text is either a verified answer or a clean decline —
        # never numbers we cannot ground. Carry its sufficiency through.
        retry_count = 1
        verified = generate(result, concise=concise)
        answer = verified.answer
        grounding_ok = verified.grounding_ok
        sufficiency = verified.sufficiency
        yield ("replace", answer)

    notes = result.notes.copy()
    notes.append("generation: streamed")
    if retry_count:
        notes.append(
            "grounding check failed; declined after retry"
            if sufficiency == Sufficiency.DECLINE
            else "answer replaced with verified generation"
        )

    yield (
        "final",
        GenerationResult(
            answer=answer,
            intent=result.path,
            sufficiency=sufficiency,
            citations=result.citations,
            grounding_ok=grounding_ok,
            retry_count=retry_count,
            model=model,
            notes=notes,
        ),
    )


def _call_claude_stream(system: str, user: str, *, model: str, max_tokens: int):
    """Stream text deltas from Claude, recording cost from the final message."""
    with obs.span("llm.generate", model=model, mode="prose-stream"):
        with _client().messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        ) as stream:
            for text in stream.text_stream:
                yield text
            final = stream.get_final_message()
        cost.record(model, final.usage.input_tokens, final.usage.output_tokens)


def _parse_diag_prefix(buf: str) -> tuple[dict | None, int]:
    """Parse the COMPLETE-section prefix of a partial DIAGNOSIS_SCHEMA JSON buffer.

    Returns (obj, n_complete): `obj` holds only fully-received top-level sections and
    `n_complete` counts them (in `prompts.DIAG_SECTIONS` order). A section is complete
    once the NEXT section's key appears (the API emits keys in schema order), so we
    cut the buffer just before the last-started key and close the object — never
    parsing a partial value. Keys are matched structurally (`,"key":` / `{"key":`) so
    a key name quoted inside a value can't cause a premature cut.
    """
    starts: list[int] = []
    for k in prompts.DIAG_SECTIONS:
        m = re.search(r'[{,]\s*"' + re.escape(k) + r'"\s*:', buf)
        if m:
            starts.append(m.start())
    if len(starts) < 2:
        return None, 0  # only the first section has started — not safe to emit yet
    prefix = buf[: starts[-1]].rstrip().rstrip(",") + "}"
    try:
        return json.loads(prefix), len(starts) - 1
    except Exception:
        return None, 0


def _diag_section_delta(obj: dict, start: int, end: int) -> str:
    """Rendered text for diagnosis sections [start, end), with the leading newline
    separator so concatenating all deltas reproduces `render_diagnosis` exactly."""
    parts = [
        prompts.render_diag_section(prompts.DIAG_SECTIONS[i], obj)
        for i in range(start, end)
    ]
    text = "\n".join(parts)
    return ("\n" + text) if start > 0 and text else text


def _call_claude_structured_stream(
    system: str, user: str, schema: dict, *, model: str, max_tokens: int
):
    """Stream a structured DIAGNOSIS_SCHEMA tool call, yielding rendered text as each
    section completes. Concatenated yields equal `render_diagnosis(final_input)`."""
    tool = {
        "name": "emit_diagnosis",
        "description": "Return the structured five-part fault diagnosis.",
        "input_schema": schema,
    }
    buf = ""
    emitted = 0
    with obs.span("llm.generate", model=model, mode="structured-stream"):
        with _client().messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=[tool],
            tool_choice={"type": "tool", "name": "emit_diagnosis"},
        ) as stream:
            for event in stream:
                delta = getattr(event, "delta", None)
                if getattr(event, "type", None) == "content_block_delta" and (
                    getattr(delta, "type", None) == "input_json_delta"
                ):
                    buf += getattr(delta, "partial_json", "") or ""
                    obj, n = _parse_diag_prefix(buf)
                    if obj is not None and n > emitted:
                        chunk = _diag_section_delta(obj, emitted, n)
                        if chunk:
                            yield chunk
                        emitted = n
            final = stream.get_final_message()
        cost.record(model, final.usage.input_tokens, final.usage.output_tokens)
        # Emit any sections not yet flushed, from the complete final input.
        final_obj: dict = {}
        for block in final.content:
            if getattr(block, "type", None) == "tool_use":
                final_obj = block.input
                break
        if emitted < len(prompts.DIAG_SECTIONS):
            tail = _diag_section_delta(final_obj, emitted, len(prompts.DIAG_SECTIONS))
            if tail:
                yield tail


def _call_claude(system: str, user: str, *, model: str, max_tokens: int) -> str:
    with obs.span("llm.generate", model=model, mode="prose"):
        msg = _client().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
    cost.record(model, msg.usage.input_tokens, msg.usage.output_tokens)
    return msg.content[0].text


def _call_gemini(system: str, user: str, *, model: str, max_tokens: int) -> str:
    from google.genai import types

    with obs.span("llm.generate", model=model, mode="prose", provider="gemini"):
        resp = _gemini_client().models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=max_tokens,
            ),
        )
    # Record real usage for cost accounting; thoughts (if any) bill as output tokens.
    um = getattr(resp, "usage_metadata", None)
    if um is not None:
        out_tokens = (um.candidates_token_count or 0) + (
            getattr(um, "thoughts_token_count", 0) or 0
        )
        cost.record(model, um.prompt_token_count or 0, out_tokens)
    return resp.text or ""


def _call_claude_structured(
    system: str, user: str, schema: dict, *, model: str, max_tokens: int
) -> dict:
    """Force Claude to emit `schema` via a single required tool call."""
    tool = {
        "name": "emit_diagnosis",
        "description": "Return the structured five-part fault diagnosis.",
        "input_schema": schema,
    }
    with obs.span("llm.generate", model=model, mode="structured"):
        msg = _client().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=[tool],
            tool_choice={"type": "tool", "name": "emit_diagnosis"},
        )
    cost.record(model, msg.usage.input_tokens, msg.usage.output_tokens)
    for block in msg.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input
    raise ValueError("no tool_use block in structured response")


def _call_gemini_structured(
    system: str, user: str, schema: dict, *, model: str, max_tokens: int
) -> dict:
    """Force Gemini to emit `schema` via JSON response-schema mode."""
    import json
    from google.genai import types

    with obs.span("llm.generate", model=model, mode="structured", provider="gemini"):
        resp = _gemini_client().models.generate_content(
            model=model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=max_tokens,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
    um = getattr(resp, "usage_metadata", None)
    if um is not None:
        out_tokens = (um.candidates_token_count or 0) + (
            getattr(um, "thoughts_token_count", 0) or 0
        )
        cost.record(model, um.prompt_token_count or 0, out_tokens)
    return json.loads(resp.text or "{}")


# ── provider registry ────────────────────────────────────────────────────────
# Each provider is a callable (system, user, *, model, max_tokens) -> str that
# records its own token usage via cost.record(). To add one (e.g. OpenAI): write
# `_call_x` with this signature, register it here, and add its pricing in cost.py.
# `_STRUCTURED_PROVIDERS` is the schema-constrained variant used for FDD answers
# (signature adds a `schema` arg, returns a dict); providers absent here just use prose.
_PROVIDERS = {
    "anthropic": _call_claude,
    "gemini": _call_gemini,
}

_STRUCTURED_PROVIDERS = {
    "anthropic": _call_claude_structured,
    "gemini": _call_gemini_structured,
}


def _default_model(provider: str, is_fdd: bool) -> str:
    """Per-provider default when GENERATION_MODEL is unset. For Anthropic, FDD
    root-cause reasoning gets the heavier model and narration the light one."""
    s = get_settings()
    if provider == "gemini":
        return s.gemini_model
    return s.anthropic_model if is_fdd else s.anthropic_light_model
