"""scripts/verify_3_worlds_e2e.py — Mandatory Sequential 3-Worlds End-to-End Verification.

Runs 3 complete, independent generations through the universal Block-Based Agent + Tool Orchestrator:
  Test A (World History): "Холодная война 1946–1991, 10 класс, русский язык"
  Test B (Geography):     "Атмосфера Земли и климат Казахстана, 10 класс, русский язык"
  Test C (Mathematics):   "Тригонометрия, 10 класс, русский язык"

Saves each PDF + renders 150-DPI PNG screenshots of the Cover and interior pages for visual inspection,
and verifies zero cross-subject leaks, zero raw LaTeX/markdown artifacts, and distinct archetypes.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from app.coherence_gate import scan_for_deterministic_leaks
from app.handbook_pipeline import generate_handbook_with_telemetry

OUT_ROOT = Path("artifacts_3_worlds")

RAW_LEAK_PATTERNS = [
    (r"\\frac\b", "raw \\frac"),
    (r"\\operatorname\b", "raw \\operatorname"),
    (r"\\sin\\left", "raw \\sin\\left"),
    (r"\\text\{", "raw \\text{"),
    (r"@@TOC:", "unremoved @@TOC token"),
    (r"\b(?:fig|vis)_\d+_\d+\b", "raw internal visual ID"),
    (r"\{,\}", "raw {,} brace comma"),
    (r"[\u4e00-\u9fff]", "CJK character leak"),
]


def render_pdf_screenshots(pdf_bytes: bytes, out_dir: Path) -> tuple[int, list[str], str]:
    """Saves PNG screenshots of Cover + Page 2 (TOC) + Chapters + Last Appendix page."""
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc)
    full_text_parts: list[str] = []

    pages_to_capture = sorted(
        {
            0,
            min(1, total_pages - 1),
            min(2, total_pages - 1),
            min(4, total_pages - 1),
            max(0, total_pages - 1),
        }
    )

    saved_pngs: list[str] = []
    for p_idx in range(total_pages):
        page = doc[p_idx]
        full_text_parts.append(page.get_text())
        if p_idx in pages_to_capture:
            pix = page.get_pixmap(dpi=150, alpha=False)
            png_path = out_dir / f"page_{p_idx + 1:02d}.png"
            pix.save(str(png_path))
            saved_pngs.append(str(png_path.resolve()))

    doc.close()
    return total_pages, saved_pngs, "\n".join(full_text_parts)


async def run_single_world(test_code: str, query: str) -> dict[str, Any]:
    print(f"\n{'=' * 74}\n[{test_code}] STARTING LIVE E2E GENERATION: {query}\n{'=' * 74}", flush=True)
    t0 = time.perf_counter()

    async def _on_status(msg: str) -> None:
        print(f"  [{test_code}] {msg}", flush=True)

    pdf_bytes, slug, telemetry = await generate_handbook_with_telemetry(
        topic=query,
        subject="",
        grade=10,
        language="ru",
        raw_query=query,
        on_status=_on_status,
    )
    elapsed = round(time.perf_counter() - t0, 1)

    world_dir = OUT_ROOT / f"{test_code}_{slug}"
    world_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = world_dir / f"Uchebnik_{slug}.pdf"
    pdf_path.write_bytes(pdf_bytes)

    total_pages, screenshots, full_text = render_pdf_screenshots(pdf_bytes, world_dir)

    strat = telemetry["strategy"]
    subj_name = strat["subject_name"]
    archetype = strat["design_theme"]["archetype"]
    allowed_blocks = strat["allowed_block_types"]

    # Check raw LaTeX/markdown/CJK leaks in extracted PDF text
    text_leaks: list[str] = []
    for rx, desc in RAW_LEAK_PATTERNS:
        m = re.search(rx, full_text)
        if m:
            text_leaks.append(f"{desc}: '{m.group(0)}'")

    # Check cross-subject leaks
    cross_leaks = scan_for_deterministic_leaks(full_text, subject=subj_name, topic=strat["topic_title"])

    # World-specific assertions
    assertions_failed: list[str] = []
    if subj_name.strip().lower() in ("общее", "general", ""):
        assertions_failed.append(f"Forbidden generic subject_name: {subj_name}")

    if test_code == "test_a_history":
        if "истори" not in subj_name.lower():
            assertions_failed.append(f"Expected History subject, got '{subj_name}'")
        if archetype != "historical_chronicle":
            assertions_failed.append(f"Expected historical_chronicle archetype, got '{archetype}'")
        if "formula_card" in allowed_blocks or "theorem_proof" in allowed_blocks:
            assertions_failed.append(f"Math formula/proof blocks leaked into History: {allowed_blocks}")
        if "с выводом формул" in full_text.lower():
            assertions_failed.append("'с выводом формул' leaked into History methodology strip")

    elif test_code == "test_b_geography":
        if not any(w in subj_name.lower() for w in ("географ", "климат")):
            assertions_failed.append(f"Expected Geography subject, got '{subj_name}'")
        if archetype != "visual_atlas":
            assertions_failed.append(f"Expected visual_atlas archetype, got '{archetype}'")
        if "sin(x)" in full_text.lower() or "cos(x)" in full_text.lower():
            assertions_failed.append("Trigonometric sin(x)/cos(x) leaked into Geography")
        if "с выводом формул" in full_text.lower():
            assertions_failed.append("'с выводом формул' leaked into Geography")

    elif test_code == "test_c_math":
        if not any(w in subj_name.lower() for w in ("математ", "алгебр", "тригонометр")):
            assertions_failed.append(f"Expected Mathematics subject, got '{subj_name}'")
        if archetype != "academic_textbook":
            assertions_failed.append(f"Expected academic_textbook archetype, got '{archetype}'")
        if "formula_card" not in allowed_blocks:
            assertions_failed.append("Expected formula_card in Mathematics allowed_block_types")

    report = {
        "test_code": test_code,
        "query": query,
        "elapsed_sec": elapsed,
        "pdf_path": str(pdf_path.resolve()),
        "pdf_size_kb": round(len(pdf_bytes) / 1024, 1),
        "total_pages": total_pages,
        "subject_name": subj_name,
        "topic_title": strat["topic_title"],
        "archetype": archetype,
        "palette": {
            "primary_hex": strat["design_theme"]["primary_hex"],
            "accent_hex": strat["design_theme"]["accent_hex"],
            "end_summary_type": strat["design_theme"]["end_summary_type"],
            "effective_cover_style": telemetry["effective_cover_style"],
        },
        "allowed_block_types": allowed_blocks,
        "visuals_resolved": telemetry["visuals_resolved"],
        "screenshots": screenshots,
        "text_leaks": text_leaks,
        "cross_subject_leaks": cross_leaks,
        "assertions_failed": assertions_failed,
        "passed": not (text_leaks or cross_leaks or assertions_failed),
    }

    (world_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[{test_code}] DONE in {elapsed}s -> {pdf_path} ({total_pages} pages, passed={report['passed']})",
        flush=True,
    )
    if text_leaks or cross_leaks or assertions_failed:
        print(f"  ISSUES: leaks={text_leaks}, cross={cross_leaks}, asserts={assertions_failed}", flush=True)
    return report


async def main() -> None:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    only_filter = sys.argv[2] if len(sys.argv) >= 3 and sys.argv[1] == "--only" else ""
    worlds = [
        ("test_a_history", "Холодная война 1946–1991, 10 класс, русский язык"),
        ("test_b_geography", "Атмосфера Земли и климат Казахстана, 10 класс, русский язык"),
        ("test_c_math", "Тригонометрия, 10 класс, русский язык"),
    ]
    summary: list[dict[str, Any]] = []
    for code, q in worlds:
        if only_filter and code != only_filter:
            existing = list(OUT_ROOT.glob(f"{code}_*/report.json"))
            if existing:
                summary.append(json.loads(existing[0].read_text(encoding="utf-8")))
            continue
        rep = await run_single_world(code, q)
        summary.append(rep)
        await asyncio.sleep(2.0)

    summary_path = OUT_ROOT / "summary_3_worlds.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nALL WORLDS COMPLETED ({len(summary)}/3). Summary written to {summary_path.resolve()}", flush=True)
    if not all(r["passed"] for r in summary):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
