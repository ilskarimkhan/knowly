import asyncio
import os

import pypdf
from playwright.async_api import async_playwright


async def test_pdf_generation():
    async with async_playwright() as p:
        # Launch with edge or chrome
        browser = None
        for ch in ["msedge", "chrome", None]:
            try:
                browser = await p.chromium.launch(channel=ch, headless=True)
                break
            except Exception:
                continue

        if not browser:
            raise RuntimeError("Could not launch Chromium/Edge browser via Playwright")

        page = await browser.new_page()

        katex_dir = os.path.abspath("app/static/katex")

        html_content = """<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            margin: 20mm;
            color: #1e293b;
        }
        .katex { font-size: 1.1em; }
    </style>
</head>
<body>
    <h1>Тест рендеринга KaTeX</h1>
    <p>Формула в тексте: $\\sin^2\\alpha + \\cos^2\\alpha = 1$</p>
    <p>Дробь с корнем: $$\\frac{\\sqrt{3}}{2}$$</p>
</body>
</html>"""

        await page.set_content(html_content)
        await page.add_style_tag(path=os.path.join(katex_dir, "katex.min.css"))
        await page.add_script_tag(path=os.path.join(katex_dir, "katex.min.js"))
        await page.add_script_tag(path=os.path.join(katex_dir, "contrib", "auto-render.min.js"))

        # Run auto-render
        await page.evaluate("""() => {
            renderMathInElement(document.body, {
                delimiters: [
                    {left: '$$', right: '$$', display: true},
                    {left: '$', right: '$', display: false}
                ],
                throwOnError: false
            });
        }""")
        await page.evaluate("() => document.fonts.ready")

        katex_count = await page.locator(".katex").count()
        print("Rendered .katex count:", katex_count)
        assert katex_count >= 2, f"Expected at least 2 .katex elements, got {katex_count}"

        pdf_bytes = await page.pdf(
            format="A4",
            print_background=True,
            margin={"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"},
        )
        await browser.close()

        print(f"PDF successfully rendered! Size: {len(pdf_bytes)} bytes")
        with open("test_katex.pdf", "wb") as f:
            f.write(pdf_bytes)

        # Verify with pypdf
        reader = pypdf.PdfReader("test_katex.pdf")
        print(f"Pages: {len(reader.pages)}")
        text = reader.pages[0].extract_text()
        print("Extracted text preview:", text[:150])
        return pdf_bytes


if __name__ == "__main__":
    asyncio.run(test_pdf_generation())
