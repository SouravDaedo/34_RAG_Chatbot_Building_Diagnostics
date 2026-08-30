"""Diagnostic report PDF export (brief §4 / W7).

WeasyPrint renders an HTML report — fault summary, the investigation transcript,
and the charts embedded as the exact SVGs the frontend rendered (so the PDF
matches what the operator saw on screen).
"""

from building_diagnostics.report.builder import build_report_html, build_report_pdf

__all__ = ["build_report_html", "build_report_pdf"]
