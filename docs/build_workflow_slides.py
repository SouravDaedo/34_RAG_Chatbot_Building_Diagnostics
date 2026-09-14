"""Generate the two-slide RAG workflow deck. Run with:

    uv run --with python-pptx python docs/build_workflow_slides.py
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

NAVY = RGBColor(0x12, 0x2B, 0x45)
NAVY_DEEP = RGBColor(0x0B, 0x1C, 0x2E)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x1A, 0x23, 0x32)
MUTED = RGBColor(0x5A, 0x67, 0x75)
LINE = RGBColor(0xCB, 0xD5, 0xE0)
PAGE = RGBColor(0xF4, 0xF7, 0xFA)
RDS = RGBColor(0x2B, 0x6C, 0xB0)
QDRANT = RGBColor(0x6B, 0x46, 0xC1)
LLM = RGBColor(0xC0, 0x56, 0x21)
GATE = RGBColor(0xB7, 0x79, 0x1F)
PROCESS = RGBColor(0x2D, 0x37, 0x48)
OK = RGBColor(0x27, 0x67, 0x49)
DECLINE = RGBColor(0xC5, 0x30, 0x30)
CARD = RGBColor(0xFF, 0xFF, 0xFF)
SOFT = RGBColor(0xED, 0xF2, 0xF7)

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)
OUT = Path(__file__).with_name("RAG-workflow-slides.pptx")


def set_fill(shape, color: RGBColor) -> None:
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()


def set_line(shape, color: RGBColor, pt: float = 1.0) -> None:
    shape.line.color.rgb = color
    shape.line.width = Pt(pt)


def add_rect(slide, l, t, w, h, fill, line=None, radius=False):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    s = slide.shapes.add_shape(kind, l, t, w, h)
    set_fill(s, fill)
    if line is None:
        s.line.fill.background()
    else:
        set_line(s, line, 1.0)
    if radius:
        s.adjustments[0] = 0.08
    return s


def add_text(shape, text, *, size=12, bold=False, color=INK, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE):
    tf = shape.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run() if p.runs else p.add_run()
    # Clear default empty run if present
    if p.runs and p.runs[0].text == "":
        run = p.runs[0]
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = "Calibri"
    return tf


def textbox(slide, l, t, w, h, text, *, size=12, bold=False, color=INK, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(l, t, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    tf.anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.runs[0] if p.runs else p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = "Calibri"
    return box


def multiline(slide, l, t, w, h, lines, *, size=11, color=INK, bold_first=False, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(l, t, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(2)
        run = p.add_run()
        run.text = line
        run.font.size = Pt(size)
        run.font.bold = bold_first and i == 0
        run.font.color.rgb = color
        run.font.name = "Calibri"
    return box


def chevron(slide, l, t, w, h, fill):
    s = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, l, t, w, h)
    set_fill(s, fill)
    return s


def down_arrow(slide, l, t, w=Inches(0.16), h=Inches(0.18), color=LINE):
    s = slide.shapes.add_shape(MSO_SHAPE.DOWN_ARROW, l, t, w, h)
    set_fill(s, color)
    return s


def header(slide, kicker: str, title: str, page: str) -> None:
    add_rect(slide, 0, 0, SLIDE_W, Inches(1.05), NAVY)
    add_rect(slide, 0, Inches(1.05), SLIDE_W, Inches(0.06), RDS)
    textbox(slide, Inches(0.45), Inches(0.12), Inches(10), Inches(0.28), kicker, size=11, color=RGBColor(0xA0, 0xAE, 0xC0), bold=True)
    textbox(slide, Inches(0.45), Inches(0.38), Inches(11.2), Inches(0.5), title, size=24, bold=True, color=WHITE)
    textbox(slide, Inches(12.15), Inches(0.38), Inches(0.85), Inches(0.4), page, size=14, bold=True, color=WHITE, align=PP_ALIGN.RIGHT)


def node(slide, l, t, w, h, title, detail, accent):
    add_rect(slide, l, t, w, h, CARD, LINE, radius=True)
    add_rect(slide, l, t, Inches(0.08), h, accent)
    multiline(
        slide,
        l + Inches(0.16),
        t + Inches(0.06),
        w - Inches(0.24),
        h - Inches(0.08),
        [title, detail],
        size=11,
        bold_first=True,
        color=INK,
    )


def build() -> None:
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    blank = prs.slide_layouts[6]

    # ── Slide 1: Retrieve ────────────────────────────────────────────────
    s1 = prs.slides.add_slide(blank)
    add_rect(s1, 0, 0, SLIDE_W, SLIDE_H, PAGE)
    header(
        s1,
        "BUILDING DIAGNOSTICS RAG  ·  QUERY WORKFLOW",
        "1  ·  Retrieve — classify the question and gather evidence",
        "1 / 2",
    )
    textbox(
        s1,
        Inches(0.45),
        Inches(1.22),
        Inches(12.4),
        Inches(0.32),
        "No answer is written yet. Rules classify the question; one path then pulls facts from PostgreSQL and/or Qdrant.",
        size=13,
        color=MUTED,
    )

    # Top flow
    y = Inches(1.62)
    nw, nh = Inches(2.85), Inches(0.82)
    gap = Inches(0.22)
    xs = [Inches(0.45) + i * (nw + gap + Inches(0.28)) for i in range(4)]
    titles = [
        ("Question", "POST /chat or /chat/stream", PROCESS),
        ("Router.route()", "Rules extract equipment, metric, time, fault phrase, chart", PROCESS),
        ("Gemini rewrite", "Only if confidence < 0.5 or intent is UNKNOWN", LLM),
        ("Dispatch by intent", "One of six retrieval paths runs sequentially", PROCESS),
    ]
    for i, (title, detail, accent) in enumerate(titles):
        node(s1, xs[i], y, nw, nh, title, detail, accent)
        if i < 3:
            chevron(s1, xs[i] + nw + Inches(0.04), y + Inches(0.32), Inches(0.22), Inches(0.18), LINE)

    down_arrow(s1, Inches(6.5), Inches(2.5), Inches(0.18), Inches(0.2))

    # Six path cards
    paths = [
        ("point_value", "RDS", "Value at an instant, or\nwindow stats / trend"),
        ("stats", "RDS", "avg / min / max over\na chosen time window"),
        ("setpoint_compliance", "RDS", "Threshold, ranking, or\nsensor vs setpoint"),
        ("fault_lookup", "RDS", "Count and duration of\nmatching fault events"),
        ("fdd_fault_explain", "RDS + Qdrant", "Fault docs + first-deviation\ncorrelator + upstream unit"),
        ("equipment_info", "Qdrant", "Describe equipment and\npoints from embeddings"),
    ]
    pw, ph = Inches(1.95), Inches(1.55)
    start_x = Inches(0.45)
    py = Inches(2.78)
    for i, (name, store, detail) in enumerate(paths):
        x = start_x + i * (pw + Inches(0.12))
        accent = QDRANT if store == "Qdrant" else (GATE if "+" in store else RDS)
        add_rect(s1, x, py, pw, ph, CARD, LINE, radius=True)
        add_rect(s1, x, py, pw, Inches(0.08), accent)
        textbox(s1, x + Inches(0.1), py + Inches(0.16), pw - Inches(0.18), Inches(0.42), name, size=12, bold=True)
        pill = add_rect(s1, x + Inches(0.1), py + Inches(0.56), Inches(1.15) if "+" not in store else Inches(1.45), Inches(0.22), SOFT, radius=True)
        add_text(pill, store, size=9, bold=True, color=accent, align=PP_ALIGN.CENTER)
        multiline(s1, x + Inches(0.1), py + Inches(0.84), pw - Inches(0.18), Inches(0.62), detail.split("\n"), size=10, color=MUTED)

    down_arrow(s1, Inches(6.5), Inches(4.4), Inches(0.18), Inches(0.2))

    # Result + notes
    node(
        s1,
        Inches(0.45),
        Inches(4.68),
        Inches(6.3),
        Inches(0.95),
        "RetrievalResult",
        "sufficiency  ·  citations  ·  grounded_values\nEvery later number in the answer must come from this object.",
        PROCESS,
    )

    add_rect(s1, Inches(6.95), Inches(4.68), Inches(5.9), Inches(0.95), CARD, LINE, radius=True)
    multiline(
        s1,
        Inches(7.1),
        Inches(4.76),
        Inches(5.6),
        Inches(0.82),
        [
            "FDD path (primary diagnostic case)",
            "Select the faulted unit → fetch fault-context in Qdrant → correlator finds which point moved first. A second named unit (AHU vs VAV) adds upstream stats and marks the result SUGGESTIVE.",
        ],
        size=11,
        bold_first=True,
    )

    # Legend
    add_rect(s1, Inches(0.45), Inches(5.82), Inches(12.4), Inches(1.32), CARD, LINE, radius=True)
    textbox(s1, Inches(0.62), Inches(5.9), Inches(3), Inches(0.26), "What each store does", size=12, bold=True)
    legend = [
        (RDS, "PostgreSQL (RDS)", "Live equipment, points, timeseries, and fault events. Deterministic SQL — not guessed."),
        (QDRANT, "Qdrant", "Embedded equipment, point, fault-context, and guidance documents."),
        (LLM, "Gemini rewrite", "Used only when the rules router is unsure. High-confidence questions skip this cost."),
    ]
    for i, (color, title, body) in enumerate(legend):
        x = Inches(0.62) + i * Inches(4.05)
        add_rect(s1, x, Inches(6.28), Inches(0.16), Inches(0.16), color, radius=True)
        textbox(s1, x + Inches(0.24), Inches(6.24), Inches(3.7), Inches(0.24), title, size=12, bold=True)
        textbox(s1, x + Inches(0.24), Inches(6.48), Inches(3.7), Inches(0.52), body, size=11, color=MUTED)

    # ── Slide 2: Generate ────────────────────────────────────────────────
    s2 = prs.slides.add_slide(blank)
    add_rect(s2, 0, 0, SLIDE_W, SLIDE_H, PAGE)
    header(
        s2,
        "BUILDING DIAGNOSTICS RAG  ·  QUERY WORKFLOW",
        "2  ·  Generate — answer from retrieved facts, then verify",
        "2 / 2",
    )
    textbox(
        s2,
        Inches(0.45),
        Inches(1.22),
        Inches(12.4),
        Inches(0.32),
        "The model never queries the database. It only narrates or diagnoses from the RetrievalResult. Every number is checked before the user sees a final answer.",
        size=13,
        color=MUTED,
    )

    # Left column flow
    lx = Inches(0.45)
    lw = Inches(7.35)
    steps = [
        (Inches(1.62), PROCESS, "RetrievalResult", "Handed over from slide 1 — the only evidence the model may use."),
        (Inches(2.58), GATE, "Sufficiency gate", "DECLINE → structured “I don’t know”. No LLM call. No chart."),
        (Inches(3.54), PROCESS, "Build prompt", "FDD also fetches extra RDS window stats for related points."),
        (Inches(4.50), LLM, "LLM generate", "FDD → Sonnet 4.6 structured schema.  Other intents → Haiku 4.5 prose."),
        (Inches(5.46), GATE, "Hallucination guard", "Every number vs grounded_values. Ungrounded → strict regenerate once."),
        (Inches(6.42), RDS, "Optional chart, then ChatResponse", "Chart built after the answer (never delays first token). Returns answer, citations, grounding_ok, timings."),
    ]
    for i, (top, accent, title, detail) in enumerate(steps):
        node(s2, lx, top, lw, Inches(0.78), title, detail, accent)
        if i < len(steps) - 1:
            down_arrow(s2, lx + Inches(3.55), top + Inches(0.78), Inches(0.16), Inches(0.16))

    # Right column
    rx = Inches(8.05)
    rw = Inches(4.8)
    add_rect(s2, rx, Inches(1.62), rw, Inches(3.55), CARD, LINE, radius=True)
    textbox(s2, rx + Inches(0.2), Inches(1.72), rw - Inches(0.35), Inches(0.3), "What the model is allowed to do", size=14, bold=True)
    textbox(
        s2,
        rx + Inches(0.2),
        Inches(2.06),
        rw - Inches(0.35),
        Inches(0.72),
        "Root causes are almost never stored. The DB records that SAT dropped to 14 °C at 08:14 — not why. Diagnosing why is inference.",
        size=12,
        color=INK,
    )

    sections = [
        ("What the data shows", "Only retrieved values, timestamps, and patterns. No inference."),
        ("What this suggests", "Ranked HVAC causes, labelled as inference."),
        ("What cannot be determined", "Missing sensors, logs, or inspection needed to confirm."),
        ("Recommended action", "One or two concrete checks."),
    ]
    for i, (title, body) in enumerate(sections):
        top = Inches(2.82) + i * Inches(0.55)
        bar = add_rect(s2, rx + Inches(0.2), top + Inches(0.06), Inches(0.08), Inches(0.36), RDS)
        textbox(s2, rx + Inches(0.38), top, rw - Inches(0.55), Inches(0.22), title, size=12, bold=True)
        textbox(s2, rx + Inches(0.38), top + Inches(0.22), rw - Inches(0.55), Inches(0.3), body, size=11, color=MUTED)

    add_rect(s2, rx, Inches(5.32), rw, Inches(1.82), CARD, LINE, radius=True)
    textbox(s2, rx + Inches(0.2), Inches(5.42), rw - Inches(0.35), Inches(0.28), "Why the guard exists", size=14, bold=True)
    textbox(
        s2,
        rx + Inches(0.2),
        Inches(5.74),
        rw - Inches(0.35),
        Inches(1.25),
        "If the model invents a number that was not retrieved, the first answer is discarded and regenerated under a stricter no-delta prompt.\n\nA decline scores higher than a confident wrong value. Charts are never attached to an “I don’t know” answer.",
        size=12,
        color=INK,
    )

    prs.save(OUT)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    build()
