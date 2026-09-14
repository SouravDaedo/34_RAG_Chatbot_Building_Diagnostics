"""FastAPI app — health, chat (sync + SSE), faults, feedback, report."""

from __future__ import annotations

import contextlib
import json
import re
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from building_diagnostics import __version__, obs
from building_diagnostics.db import queries, rds
from building_diagnostics.retrieval.result import Sufficiency
from building_diagnostics.settings import get_settings
from building_diagnostics.vectorstore import qdrant


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    """Warm the cold paths at startup so the first request doesn't pay for them:
    the ~3s bastion-tunnel RDS connect, the Qdrant client, and the embedding model
    load. Each is best-effort — a warm-up failure must not stop the server booting.
    """
    def _warm() -> None:
        with contextlib.suppress(Exception):
            rds.ping()          # opens the shared read-only connection (~3s cold)
        with contextlib.suppress(Exception):
            qdrant.ping()
        with contextlib.suppress(Exception):
            from building_diagnostics.embeddings.encoder import embed_one
            embed_one("warmup")  # loads the fastembed model into memory

    import asyncio
    await asyncio.get_event_loop().run_in_executor(None, _warm)
    yield


app = FastAPI(title="Building Diagnostics Assistant backend", version=__version__, lifespan=_lifespan)


# ── request / response models ─────────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    question: str
    history: list[ChatMessage] | None = None


class ChatResponse(BaseModel):
    answer: str
    intent: str
    sufficiency: str
    citations: list[str]
    citation_scores: dict[str, float | None] = {}
    grounding_ok: bool
    notes: list[str]
    chart: dict | None = None
    chart_offer: bool = False
    elapsed_ms: int | None = None
    timings: list[dict] = []  # per-stage / per-call latency (see building_diagnostics.obs)


class FeedbackRequest(BaseModel):
    session_id: str | None = None
    message_id: str | None = None
    rating: str
    question: str | None = None
    answer: str | None = None


class ReportRequest(BaseModel):
    session_id: str | None = None
    messages: list[dict[str, Any]] = []
    charts: list[dict[str, Any]] | None = None
    chart_svgs: list[str] | None = None


# ── endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "version": __version__,
        "rds": _safe(rds.ping),
        "qdrant": _safe(qdrant.ping),
    }


@app.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest) -> ChatResponse:
    if not body.question or not body.question.strip():
        raise HTTPException(status_code=422, detail="question must not be empty")
    return _run_chat(body.question, body.history)


@app.post("/chat/stream")
def chat_stream(body: ChatRequest) -> StreamingResponse:
    """SSE: stream answer tokens, then a final `done` event with the full payload.

    Two modes, selected by GENERATION_STREAMING (see settings):
      * ON  — REAL streaming: the model's tokens are emitted as produced
        (time-to-first-token ~1-2s), the answer is guard-verified on completion,
        and a `replace` event supersedes it if any number failed verification.
      * OFF (default) — the answer is generated fully, then replayed word-by-word
        (typing animation only; time-to-first-token unchanged).

    The frontend tries this first and falls back to POST /chat on 404. The terminal
    event carries the complete ChatResponse.
    """
    if not body.question or not body.question.strip():
        raise HTTPException(status_code=422, detail="question must not be empty")

    if get_settings().generation_streaming:
        return StreamingResponse(
            _real_stream(body.question, body.history), media_type="text/event-stream"
        )

    def replay_stream():
        resp = _run_chat(body.question, body.history)
        for token in _tokenize(resp.answer):
            yield f"data: {json.dumps({'token': token})}\n\n"
        final = resp.model_dump()
        final["done"] = True
        yield f"data: {json.dumps(final)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(replay_stream(), media_type="text/event-stream")


def _real_stream(question: str, history: list[ChatMessage] | None = None):
    """SSE generator for real token streaming (GENERATION_STREAMING=true)."""
    from building_diagnostics.charts import build_chart
    from building_diagnostics.chat_followup import followup_kind
    from building_diagnostics.generation.engine import generate_stream
    from building_diagnostics.retrieval.engine import retrieve

    kind = followup_kind(question, history)
    if kind:
        resp = _followup_response(question, history, kind)
        yield f"data: {json.dumps({'token': resp.answer})}\n\n"
        final = resp.model_dump()
        final["done"] = True
        yield f"data: {json.dumps(final)}\n\n"
        yield "data: [DONE]\n\n"
        return

    t0 = time.perf_counter()
    with obs.collect() as spans:
        result = retrieve(question)

        # Stream the answer FIRST. The caption/answer does not depend on the chart
        # data, and building a chart over a wide window pulls raw readings for
        # downsampling (seconds) — doing it up front would delay the first token by
        # that whole fetch. So we stream, then build the chart and deliver it in the
        # terminal event.
        final_gr = None
        for kind, payload in generate_stream(result):
            if kind == "delta":
                yield f"data: {json.dumps({'token': payload})}\n\n"
            elif kind == "replace":
                # Answer superseded after guard verification — reset displayed text.
                yield f"data: {json.dumps({'replace': payload})}\n\n"
            elif kind == "final":
                final_gr = payload

        chart = None
        chart_note: str | None = None
        # Don't attach a chart to an "I don't know" answer. Retrieval may be
        # conclusive while generation declines after the grounding retry,
        # so gate on the FINAL generation sufficiency, not the retrieval result.
        if final_gr and final_gr.sufficiency != Sufficiency.DECLINE and (
            result.params.get("wants_chart")
            or result.path.value != "fdd_fault_explain"
        ):
            try:
                chart = build_chart(result)
            except Exception:
                chart_note = "chart unavailable (data fetch failed)"

    notes = list(final_gr.notes)
    if chart_note:
        notes.append(chart_note)
    answer, chart_offer = _maybe_offer_chart(final_gr.answer, result, final_gr.sufficiency)
    resp = ChatResponse(
        answer=answer,
        intent=final_gr.intent.value,
        sufficiency=final_gr.sufficiency.value,
        citations=final_gr.citations,
        citation_scores=_citation_scores(result, final_gr.citations),
        grounding_ok=final_gr.grounding_ok,
        notes=notes,
        chart=chart,
        chart_offer=chart_offer,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        timings=spans,
    )
    final = resp.model_dump()
    final["done"] = True
    yield f"data: {json.dumps(final)}\n\n"
    yield "data: [DONE]\n\n"


@app.get("/faults/active")
def faults_active(include_closed: bool = False) -> list[dict[str, Any]]:
    """Active faults for the fault browser (newest first).

    Default is genuinely active only (`end_time IS NULL`) — the correct
    production semantics. The current DB snapshot has all faults closed, so pass
    `?include_closed=true` to populate the browser for a demo without changing
    the default behaviour.
    """
    rows = queries.fault_logs_for_known_equipment()
    if not include_closed:
        rows = [r for r in rows if r.get("end_time") is None]
    shaped = [_shape_fault(r) for r in rows]
    shaped.sort(key=lambda f: f["start_time"] or "", reverse=True)
    return shaped


@app.get("/faults/{log_id}")
def fault_detail(log_id: int) -> dict[str, Any]:
    for r in queries.fault_logs_for_known_equipment():
        if r["log_id"] == log_id:
            return _shape_fault(r)
    raise HTTPException(status_code=404, detail=f"no fault with log_id {log_id}")


@app.post("/feedback")
def feedback(body: FeedbackRequest) -> dict[str, Any]:
    from building_diagnostics.feedback import record_feedback

    try:
        record_feedback(
            session_id=body.session_id,
            message_id=body.message_id,
            rating=body.rating,
            question=body.question,
            answer=body.answer,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/report")
def report(body: ReportRequest) -> Response:
    from building_diagnostics.report import build_report_pdf

    pdf = build_report_pdf(body.session_id, body.messages, body.chart_svgs)
    filename = f"building-diagnostics-report-{body.session_id or 'session'}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── chat core (shared by sync + SSE) ────────────────────────────────────────────

def _run_chat(question: str, history: list[ChatMessage] | None = None) -> ChatResponse:
    from building_diagnostics.charts import build_chart
    from building_diagnostics.chat_followup import followup_kind
    from building_diagnostics.generation.engine import generate
    from building_diagnostics.retrieval.engine import retrieve

    kind = followup_kind(question, history)
    if kind:
        return _followup_response(question, history, kind)

    t0 = time.perf_counter()
    with obs.collect() as spans:
        result = retrieve(question)

        response = generate(result)

        chart = None
        chart_note: str | None = None
        # Gate the chart on the FINAL generation sufficiency (see streaming path):
        # no chart under a decline, including a post-retry grounding decline.
        # FDD charts wait for an explicit yes unless the question already asked
        # to plot (result.params.wants_chart).
        if response.sufficiency != Sufficiency.DECLINE and (
            result.params.get("wants_chart")
            or result.path.value != "fdd_fault_explain"
        ):
            try:
                chart = build_chart(result)
            except Exception:
                chart_note = "chart unavailable (data fetch failed)"
    notes = list(response.notes)
    if chart_note:
        notes.append(chart_note)

    answer, chart_offer = _maybe_offer_chart(response.answer, result, response.sufficiency)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return ChatResponse(
        answer=answer,
        intent=response.intent.value,
        sufficiency=response.sufficiency.value,
        citations=response.citations,
        citation_scores=_citation_scores(result, response.citations),
        grounding_ok=response.grounding_ok,
        notes=notes,
        chart=chart,
        chart_offer=chart_offer,
        elapsed_ms=elapsed_ms,
        timings=spans,
    )


def _maybe_offer_chart(answer: str, result, sufficiency) -> tuple[str, bool]:
    from building_diagnostics.chat_followup import CHART_OFFER
    from building_diagnostics.retrieval.result import Intent, Sufficiency

    if sufficiency == Sufficiency.DECLINE:
        return answer, False
    if result.path != Intent.FDD_FAULT_EXPLAIN:
        return answer, False
    if result.params.get("wants_chart"):
        return answer, False
    if not result.params.get("sensor_window") and not result.params.get("equipment_id"):
        return answer, False
    if CHART_OFFER.lower() in answer.lower():
        return answer, True
    return f"{answer.rstrip()}\n\n{CHART_OFFER}", True


def _followup_response(question: str, history, kind: str) -> ChatResponse:
    from building_diagnostics.charts import build_chart
    from building_diagnostics.chat_followup import prior_why_question
    from building_diagnostics.retrieval import paths
    from building_diagnostics.retrieval.engine import Engine, retrieve
    from building_diagnostics.retrieval.result import Intent, Sufficiency, merge_attachment

    if kind == "chart_no":
        return ChatResponse(
            answer="Okay — I will skip the graphs.",
            intent="fdd_fault_explain",
            sufficiency="suggestive",
            citations=[],
            grounding_ok=True,
            notes=["chart_offer_declined"],
            chart=None,
            chart_offer=False,
        )

    why = prior_why_question(history) or question
    result = retrieve(why)
    result.params["wants_chart"] = True
    if not result.params.get("sensor_window"):
        engine = Engine()
        decision = engine.route(why)
        if decision.params.equipment_id and (
            decision.params.exact_ts or (decision.params.start and decision.params.end)
        ):
            extra = paths.equipment_sensor_window(decision)
            merge_attachment(result, extra, "sensor_window")
    chart = None
    note = None
    try:
        chart = build_chart(result)
    except Exception:
        note = "chart unavailable (data fetch failed)"
    if chart is None and note is None:
        note = "no sensor traces available for that window"
    name = result.params.get("equipment_name") or "this equipment"
    answer = (
        f"Here are the sensor traces for {name} over the diagnostic window."
        if chart
        else "I could not build a graph for that window."
    )
    return ChatResponse(
        answer=answer,
        intent=result.path.value if result.path != Intent.UNKNOWN else "fdd_fault_explain",
        sufficiency=(
            result.sufficiency.value
            if result.sufficiency != Sufficiency.DECLINE
            else "suggestive"
        ),
        citations=result.citations,
        citation_scores=_citation_scores(result, result.citations),
        grounding_ok=True,
        notes=[n for n in (result.notes + ([note] if note else []))],
        chart=chart,
        chart_offer=False,
    )


def _citation_scores(result, citations: list[str]) -> dict[str, float | None]:
    """Map each citation to its Qdrant relevance score; None for RDS-row citations.

    Qdrant hits carry a score; citation keys are `doc_type:point_id`. RDS rows
    (event:/topic:) have no vector score, so they map to None.
    """
    doc_scores: dict[str, float] = {}
    for d in getattr(result, "retrieved_docs", []) or []:
        doc_scores[f"{d.doc_type}:{d.point_id}"] = round(float(d.score), 4)
    scores: dict[str, float | None] = {}
    for c in citations:
        base = c.split("@", 1)[0]  # strip @ISO_ts suffix
        scores[c] = doc_scores.get(base)
    return scores


def _tokenize(text: str) -> list[str]:
    """Split into word-ish chunks that keep trailing whitespace (for streaming)."""
    return re.findall(r"\S+\s*", text) or ([text] if text else [])


# ── faults shaping ──────────────────────────────────────────────────────────────

def _shape_fault(row: dict[str, Any]) -> dict[str, Any]:
    """Shape a fault_logs row to the frontend §5.6 contract."""
    start = row.get("start_time")
    end = row.get("end_time")
    return {
        "log_id": row["log_id"],
        "event_id": row["log_id"],  # event_id was aliased to log_id in the query
        "equipment_id": row.get("equipment_id"),
        "equipment_name": row.get("equipment_name"),
        "fault_id": row.get("fault_id"),
        "short_fault_name": row.get("short_fault_name"),
        "long_fault_name": row.get("long_fault_name"),
        "fault_description": row.get("fault_description"),
        "start_time": start.isoformat() if start else None,
        "end_time": end.isoformat() if end else None,
        "logged_at": start.isoformat() if start else None,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _safe(check) -> bool:
    try:
        return bool(check())
    except Exception:
        return False
