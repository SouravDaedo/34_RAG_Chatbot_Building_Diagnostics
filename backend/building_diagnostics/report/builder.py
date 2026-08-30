"""Build the diagnostic report: messages + rendered chart SVGs → HTML → PDF.

Charts are embedded as the frontend's own serialised Recharts `<svg>` markup, so
the PDF is visually identical to the chat UI. Answer text is markdown; a compact
converter turns the subset Building Diagnostics Assistant emits (headings / bold / lists / code) into HTML
without pulling in a markdown dependency.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_CODE = re.compile(r"`([^`]+?)`")


def _inline(text: str) -> str:
    """Escape, then apply inline markdown (bold / italic / code)."""
    out = html.escape(text)
    out = _CODE.sub(r"<code>\1</code>", out)
    out = _BOLD.sub(r"<strong>\1</strong>", out)
    out = _ITALIC.sub(r"<em>\1</em>", out)
    return out


def _md_to_html(md: str) -> str:
    """Minimal markdown → HTML for the subset Building Diagnostics Assistant answers use."""
    lines = (md or "").splitlines()
    parts: list[str] = []
    list_type: str | None = None  # "ul" | "ol" | None
    para: list[str] = []

    def flush_para() -> None:
        if para:
            parts.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()

    def close_list() -> None:
        nonlocal list_type
        if list_type:
            parts.append(f"</{list_type}>")
            list_type = None

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_para()
            close_list()
            continue

        heading = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if heading:
            flush_para()
            close_list()
            level = min(len(heading.group(1)) + 1, 6)  # "#" -> h2 (h1 is the title)
            parts.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue

        ol = re.match(r"^\d+\.\s+(.*)$", stripped)
        ul = re.match(r"^[-*]\s+(.*)$", stripped)
        if ol or ul:
            flush_para()
            want = "ol" if ol else "ul"
            if list_type != want:
                close_list()
                parts.append(f"<{want}>")
                list_type = want
            item = (ol or ul).group(1)
            parts.append(f"<li>{_inline(item)}</li>")
            continue

        close_list()
        para.append(stripped)

    flush_para()
    close_list()
    return "\n".join(parts)


_CSS = """
@page { size: A4; margin: 1.8cm 1.6cm; }
body { font-family: -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
       color: #1e293b; font-size: 11px; line-height: 1.5; }
h1 { font-size: 20px; color: #6d28d9; margin: 0 0 2px; }
.meta { color: #64748b; font-size: 10px; margin-bottom: 16px;
        border-bottom: 1px solid #e2e8f0; padding-bottom: 12px; }
.turn { margin: 14px 0; page-break-inside: avoid; }
.q { background: #f5f3ff; border-left: 3px solid #7c3aed; padding: 6px 10px;
     border-radius: 4px; font-weight: 600; color: #4c1d95; }
.a { padding: 4px 2px; }
.a h2 { font-size: 14px; color: #334155; margin: 10px 0 4px; }
.a h3 { font-size: 12px; color: #475569; margin: 8px 0 4px; }
.a ul, .a ol { margin: 4px 0 4px 18px; }
.a code { background: #f1f5f9; padding: 1px 4px; border-radius: 3px;
          font-family: ui-monospace, Menlo, monospace; font-size: 10px; }
.chart { margin: 10px 0; page-break-inside: avoid; }
.chart svg { max-width: 100%; height: auto; }
.footer { margin-top: 20px; padding-top: 10px; border-top: 1px solid #e2e8f0;
          color: #94a3b8; font-size: 9px; }
"""


def build_report_html(
    session_id: str | None,
    messages: list[dict[str, Any]],
    chart_svgs: list[str] | None = None,
    generated_at: str | None = None,
) -> str:
    """Assemble the report HTML from the transcript and rendered chart SVGs."""
    chart_svgs = list(chart_svgs or [])
    generated_at = generated_at or datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )

    body: list[str] = []
    svg_i = 0
    for msg in messages or []:
        role = msg.get("role")
        content = msg.get("content") or ""
        if role == "user":
            body.append(f'<div class="turn"><div class="q">{_inline(content)}</div>')
            body.append("</div>")
        elif role == "assistant":
            body.append(f'<div class="turn"><div class="a">{_md_to_html(content)}</div>')
            # Embed a chart under the assistant turn if this message carried one.
            if msg.get("has_chart") and svg_i < len(chart_svgs):
                body.append(f'<div class="chart">{chart_svgs[svg_i]}</div>')
                svg_i += 1
            body.append("</div>")

    # Any charts not matched to a turn — append at the end so none are dropped.
    while svg_i < len(chart_svgs):
        body.append(f'<div class="chart">{chart_svgs[svg_i]}</div>')
        svg_i += 1

    sid = html.escape(session_id or "session")
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>{_CSS}</style></head>
<body>
  <h1>Building Diagnostics Report</h1>
  <div class="meta">Session {sid} · Generated {html.escape(generated_at)}</div>
  {''.join(body)}
  <div class="footer">Generated by the Building Diagnostics Assistant.
  Figures are grounded in retrieved BAS data; verify against source systems before acting.</div>
</body></html>"""


def build_report_pdf(
    session_id: str | None,
    messages: list[dict[str, Any]],
    chart_svgs: list[str] | None = None,
) -> bytes:
    """Render the report HTML to a PDF byte string via WeasyPrint."""
    from weasyprint import HTML  # imported lazily — heavy import

    doc_html = build_report_html(session_id, messages, chart_svgs)
    return HTML(string=doc_html).write_pdf()
