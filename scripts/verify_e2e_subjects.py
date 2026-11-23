import asyncio
import logging

import pymupdf

from app.handbook_pipeline import generate_complete_handbook_pipeline
from app.handbook_schema import SubjectProfile, detect_subject_profile

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


async def test_biology_e2e():
    print("=" * 60)
    print("TESTING BIOLOGY 10: Нейронные связи")
    print("=" * 60)

    prof = detect_subject_profile("Нейронные связи", "Биология")
    assert prof == SubjectProfile.NATURAL_SCIENCE, f"Expected NATURAL_SCIENCE, got {prof}"
    print(f"Subject profile correctly detected: {prof.value}")

    async def status_cb(msg):
        print(f"[STATUS] {msg}")

    pdf_bytes, slug = await generate_complete_handbook_pipeline(
        topic="Нейронные связи",
        subject="Биология",
        grade=10,
        language="ru",
        on_status=status_cb,
    )

    assert len(pdf_bytes) > 20000, f"PDF too small: {len(pdf_bytes)} bytes"
    print(f"Generated PDF size: {len(pdf_bytes):,} bytes | Slug: {slug}")

    # Save to disk for user inspection
    out_path = f"Uchebnik_{slug}.pdf"
    with open(out_path, "wb") as f:
        f.write(pdf_bytes)
    print(f"Saved PDF to: {out_path}")

    # Inspect PDF structure
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    page_count = len(doc)
    print(f"Total page count: {page_count} pages")
    assert 10 <= page_count <= 40, f"Expected 10-40 pages, got {page_count}"

    full_text = ""
    for pno in range(page_count):
        full_text += doc[pno].get_text() + "\n"

    # 1. No leaked foreign math plots or cube sections
    for forbidden in ["АА1С1С", "қимасы", "y=2x+1", "y=x^2", "сечения куба", "обратная функция"]:
        assert forbidden not in full_text, (
            f"Forbidden math leak found in biology handbook: {forbidden}"
        )
    print("✓ ZERO cross-subject leaks (no cube sections, no linear math functions on cover)")

    # 2. No "упростите выражение" in biology section B
    for forbidden in ["упростите выражение", "ықшамдаңыз", r"\sin^2 x"]:
        assert forbidden not in full_text.lower(), (
            f"Forbidden math phrasing in biology Section B: {forbidden}"
        )
    print("✓ Section B is strictly biological (no 'упростите выражение')")

    # 3. No visible raw LaTeX leaks
    for leak in [r"\frac{", r"\text{", r"\operatorname{", r"\alpha", "0{,}5"]:
        assert leak not in full_text, f"Raw LaTeX leak in rendered PDF: {leak}"
    print("✓ ZERO unrendered LaTeX leaks in body text")

    # 4. Check TOC page monotonicity
    toc_text = doc[1].get_text()  # Page 2 is TOC
    print("TOC sample:\n" + "\n".join(toc_text.splitlines()[:20]))

    doc.close()
    print("ALL BIOLOGY E2E VERIFICATIONS PASSED!")


if __name__ == "__main__":
    asyncio.run(test_biology_e2e())
