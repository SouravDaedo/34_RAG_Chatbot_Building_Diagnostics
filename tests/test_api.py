"""FastAPI contract + SSE sequence tests (api.py) — verification-phase.

Pure logic — no DB, no LLM, no network. `retrieve`, `generate`,
`generate_stream`, and `build_chart` are monkeypatched at their source modules
(api.py imports them lazily inside each handler), so these tests pin down:

  * the /chat response contract (fields, citation scores, timings);
  * the no-chart-on-decline gate (brief: never attach a chart to "I don't know");
  * the SSE event sequence for both streaming modes, including the
    guard-`replace` event that supersedes a streamed answer;
  * /feedback validation.

    uv run --with pytest python -m pytest tests/test_api.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import building_diagnostics.api as api  # noqa: E402
import building_diagnostics.charts as charts  # noqa: E402
import building_diagnostics.generation.engine as gen_engine  # noqa: E402
import building_diagnostics.retrieval.engine as ret_engine  # noqa: E402
from building_diagnostics.generation.types import GenerationResult  # noqa: E402
from building_diagnostics.retrieval.result import (  # noqa: E402
    Intent,
    RetrievalResult,
    RetrievedDoc,
    Sufficiency,
)

# TestClient used WITHOUT the context manager: the lifespan warm-up (RDS/Qdrant
# pings + model load) is skipped, keeping these tests fully offline.
client = TestClient(api.app)


def _retrieval(sufficiency=Sufficiency.CONCLUSIVE):
    return RetrievalResult(
        question="q",
        path=Intent.POINT_VALUE,
        sufficiency=sufficiency,
        # one Qdrant-backed citation (scores map) + one RDS-row citation (None)
        citations=["point:1", "topic:1"],
        retrieved_docs=[RetrievedDoc(doc_type="point", point_id=1, score=0.91)],
    )


def _generation(sufficiency=Sufficiency.CONCLUSIVE, answer="The SAT was 63.2°F."):
    return GenerationResult(
        answer=answer,
        intent=Intent.POINT_VALUE,
        sufficiency=sufficiency,
        citations=["point:1", "topic:1"],
        model="test-model",
    )


def _wire(monkeypatch, *, retrieval=None, generation=None, chart=None):
    monkeypatch.setattr(ret_engine, "retrieve", lambda q: retrieval or _retrieval())
    monkeypatch.setattr(
        gen_engine, "generate", lambda r, **kw: generation or _generation()
    )
    monkeypatch.setattr(charts, "build_chart", lambda r: chart)


# ── /chat ─────────────────────────────────────────────────────────────────────

def test_chat_rejects_empty_question():
    assert client.post("/chat", json={"question": "  "}).status_code == 422


def test_chat_contract(monkeypatch):
    _force_replay_mode(monkeypatch)
    _wire(monkeypatch, chart={"chart_type": "multiline", "series": []})
    r = client.post("/chat", json={"question": "what was the SAT?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "The SAT was 63.2°F."
    assert body["intent"] == "point_value"
    assert body["sufficiency"] == "conclusive"
    assert body["grounding_ok"] is True
    assert body["chart"] == {"chart_type": "multiline", "series": []}
    # Qdrant-backed citation carries its relevance score; RDS-row citation → None
    assert body["citation_scores"] == {"point:1": 0.91, "topic:1": None}
    assert isinstance(body["elapsed_ms"], int)
    assert body["chart_offer"] is False


def test_no_chart_attached_to_decline(monkeypatch):
    # Retrieval is conclusive but generation declined after the grounding retry:
    # the chart must be suppressed (gate on FINAL generation sufficiency).
    def _boom(r):
        raise AssertionError("build_chart must not be called on a decline")

    monkeypatch.setattr(ret_engine, "retrieve", lambda q: _retrieval())
    monkeypatch.setattr(
        gen_engine, "generate",
        lambda r, **kw: GenerationResult.grounding_declined(Intent.POINT_VALUE),
    )
    monkeypatch.setattr(charts, "build_chart", _boom)
    body = client.post("/chat", json={"question": "q"}).json()
    assert body["sufficiency"] == "decline"
    assert body["chart"] is None
    assert body["chart_offer"] is False


def _fdd_retrieval(*, wants_chart=False):
    return RetrievalResult(
        question="Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?",
        path=Intent.FDD_FAULT_EXPLAIN,
        sufficiency=Sufficiency.SUGGESTIVE,
        params={
            "equipment_id": 104,
            "equipment_name": "AHU_1-0",
            "wants_chart": wants_chart,
            "sensor_window": {
                "start": "2025-07-02T07:58:00+00:00",
                "end": "2025-07-02T11:58:00+00:00",
                "topic_ids": [1, 2],
                "stats": [],
            },
        },
        citations=["topic:1"],
    )


def _fdd_generation(answer="SAT was low because the CHW valve hunted."):
    return GenerationResult(
        answer=answer,
        intent=Intent.FDD_FAULT_EXPLAIN,
        sufficiency=Sufficiency.SUGGESTIVE,
        citations=["topic:1"],
        model="test-model",
    )


def _offer_history():
    from building_diagnostics.chat_followup import CHART_OFFER

    return [
        {
            "role": "user",
            "content": "Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?",
        },
        {
            "role": "assistant",
            "content": f"SAT was low because the CHW valve hunted.\n\n{CHART_OFFER}",
        },
    ]


def test_fdd_why_offers_chart_without_plotting(monkeypatch):
    _force_replay_mode(monkeypatch)
    monkeypatch.setattr(ret_engine, "retrieve", lambda q: _fdd_retrieval())
    monkeypatch.setattr(gen_engine, "generate", lambda r, **kw: _fdd_generation())
    monkeypatch.setattr(charts, "build_chart", lambda r: None)
    from building_diagnostics.chat_followup import CHART_OFFER

    body = client.post(
        "/chat",
        json={"question": "Why was the SAT on AHU_1-0 62°F at 09:58 on 2 July 2025?"},
    ).json()
    assert body["chart_offer"] is True
    assert CHART_OFFER in body["answer"]
    assert body["chart"] is None


def test_fdd_why_skips_offer_when_already_asked_to_plot(monkeypatch):
    _force_replay_mode(monkeypatch)
    chart = {"chart_type": "multiline", "series": []}
    monkeypatch.setattr(ret_engine, "retrieve", lambda q: _fdd_retrieval(wants_chart=True))
    monkeypatch.setattr(gen_engine, "generate", lambda r, **kw: _fdd_generation())
    monkeypatch.setattr(charts, "build_chart", lambda r: chart)
    from building_diagnostics.chat_followup import CHART_OFFER

    body = client.post(
        "/chat",
        json={"question": "Plot why the SAT on AHU_1-0 was 62°F at 09:58 on 2 July 2025"},
    ).json()
    assert body["chart_offer"] is False
    assert CHART_OFFER not in body["answer"]
    assert body["chart"] == chart


def test_chart_offer_no_skips_graphs(monkeypatch):
    _force_replay_mode(monkeypatch)

    def _boom(q):
        raise AssertionError("decline of graphs must not re-retrieve")

    monkeypatch.setattr(ret_engine, "retrieve", _boom)
    body = client.post(
        "/chat",
        json={"question": "no", "history": _offer_history()},
    ).json()
    assert body["answer"] == "Okay — I will skip the graphs."
    assert body["chart"] is None
    assert body["chart_offer"] is False
    assert "chart_offer_declined" in body["notes"]


def test_chart_offer_yes_plots_all_sensors(monkeypatch):
    _force_replay_mode(monkeypatch)
    chart = {"chart_type": "multiline", "series": [{"name": "SAT"}]}

    def _retrieve(q):
        assert "Why was the SAT" in q
        return _fdd_retrieval()

    monkeypatch.setattr(ret_engine, "retrieve", _retrieve)
    monkeypatch.setattr(
        charts,
        "build_chart",
        lambda r: chart if r.params.get("wants_chart") else None,
    )
    body = client.post(
        "/chat",
        json={"question": "yes", "history": _offer_history()},
    ).json()
    assert "sensor traces" in body["answer"]
    assert body["chart"] == chart
    assert body["chart_offer"] is False


# ── /chat/stream ──────────────────────────────────────────────────────────────

def _sse_events(text):
    events = []
    for line in text.splitlines():
        if not line.startswith("data: "):
            continue
        payload = line[6:].strip()
        if payload == "[DONE]":
            events.append("DONE")
        else:
            events.append(json.loads(payload))
    return events


class _FakeSettings:
    generation_streaming = True


def _force_replay_mode(monkeypatch):
    fake = _FakeSettings()
    fake.generation_streaming = False
    monkeypatch.setattr(api, "get_settings", lambda: fake)


def test_stream_replay_mode_sequence(monkeypatch):
    _force_replay_mode(monkeypatch)
    _wire(monkeypatch)
    r = client.post("/chat/stream", json={"question": "q"})
    events = _sse_events(r.text)
    # word-by-word tokens, then the terminal payload, then [DONE]
    tokens = [e["token"] for e in events if isinstance(e, dict) and "token" in e]
    assert "".join(tokens) == "The SAT was 63.2°F."
    final = [e for e in events if isinstance(e, dict) and e.get("done")]
    assert len(final) == 1 and final[0]["answer"] == "The SAT was 63.2°F."
    assert events[-1] == "DONE"


def test_stream_real_mode_with_guard_replace(monkeypatch):
    monkeypatch.setattr(api, "get_settings", lambda: _FakeSettings())
    monkeypatch.setattr(ret_engine, "retrieve", lambda q: _retrieval())
    monkeypatch.setattr(charts, "build_chart", lambda r: None)

    def _fake_stream(result, **kw):
        yield ("delta", "The SAT was ")
        yield ("delta", "99.9°F.")
        yield ("replace", "The SAT was 63.2°F.")   # guard superseded the answer
        yield ("final", _generation())

    monkeypatch.setattr(gen_engine, "generate_stream", _fake_stream)
    events = _sse_events(client.post("/chat/stream", json={"question": "q"}).text)

    kinds = [
        "token" if "token" in e else "replace" if "replace" in e else "done"
        for e in events
        if isinstance(e, dict)
    ]
    assert kinds == ["token", "token", "replace", "done"]
    replace = next(e for e in events if isinstance(e, dict) and "replace" in e)
    assert replace["replace"] == "The SAT was 63.2°F."
    final = next(e for e in events if isinstance(e, dict) and e.get("done"))
    assert final["answer"] == "The SAT was 63.2°F."
    assert events[-1] == "DONE"


# ── /feedback ─────────────────────────────────────────────────────────────────

def test_feedback_validates_rating(monkeypatch):
    import building_diagnostics.feedback as fb

    recorded = {}
    monkeypatch.setattr(fb, "record_feedback", lambda **kw: recorded.update(kw))
    ok = client.post("/feedback", json={"rating": "correct", "question": "q"})
    assert ok.status_code == 200 and recorded["rating"] == "correct"

    def _reject(**kw):
        raise ValueError("bad rating")

    monkeypatch.setattr(fb, "record_feedback", _reject)
    assert client.post("/feedback", json={"rating": "meh"}).status_code == 422
