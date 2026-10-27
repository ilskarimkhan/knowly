"""A self-contained offline viewer consumed via authenticated fetch/Blob URL."""

import html
import secrets


def render(preview):
    nonce = secrets.token_urlsafe(20)
    sections = []
    for page in preview.get("pages", []):
        blocks = []
        for block in page.get("blocks", []):
            if block.get("type") == "table":
                rows = "".join(
                    "<tr>"
                    + "".join("<td>" + html.escape(str(cell)) + "</td>" for cell in row)
                    + "</tr>"
                    for row in block.get("rows", [])
                )
                blocks.append("<table>" + rows + "</table>")
            else:
                blocks.append("<p>" + html.escape(str(block.get("text", ""))) + "</p>")
        sections.append(
            "<section><h2>"
            + html.escape(str(page.get("title", "")))
            + "</h2>"
            + "".join(blocks)
            + "</section>"
        )
    slides = preview.get("kind") == "slides"
    coverage = preview.get("partial")
    notice = (
        "Часть документа не прочитана. Некоторые страницы, таблицы или изображения могут отсутствовать."
        if coverage is True
        else "Полнота чтения этого документа не проверена."
        if coverage is not False
        else ""
    )
    doc = f'''<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'">
<title>Knowly — просмотр документа</title>
<style nonce="{nonce}">
body{{margin:0;background:#e8ebf0;color:#172033;font:18px/1.6 system-ui}}nav{{position:sticky;top:0;background:#172033;color:white;padding:12px;display:flex;gap:12px;align-items:center}}button{{font:inherit;padding:6px 12px}}main{{max-width:1000px;margin:auto;padding:24px}}section{{background:white;padding:40px;margin-bottom:24px;overflow-wrap:anywhere;box-shadow:0 2px 12px #0002}}p{{white-space:pre-wrap}}table{{border-collapse:collapse;max-width:100%;display:block;overflow:auto}}td{{border:1px solid #aaa;padding:8px}}body.slides section{{min-height:55vh}}[hidden]{{display:none!important}}:fullscreen{{overflow:auto}}@media print{{nav{{display:none}}section{{break-after:page;box-shadow:none}}section[hidden]{{display:block!important}}}}
</style><body class="{"slides" if slides else "document"}">
<nav><button id="previous" aria-label="Предыдущая страница">←</button><span id="counter" aria-live="polite"></span><button id="next" aria-label="Следующая страница">→</button><button id="fullscreen">Полный экран</button></nav>
<main>{('<aside role="status">' + html.escape(notice) + "</aside>") if notice else ""}{"".join(sections)}</main>
<script nonce="{nonce}">
const pages=Array.from(document.querySelectorAll('section'));let current=0;const slides={str(slides).lower()};
function show(delta){{current=Math.max(0,Math.min(pages.length-1,current+delta));pages.forEach((p,i)=>p.hidden=slides&&i!==current);document.getElementById('counter').textContent=(current+1)+' / '+pages.length;if(!slides&&pages[current])pages[current].scrollIntoView({{block:'center'}});}}
document.getElementById('previous').onclick=()=>show(-1);document.getElementById('next').onclick=()=>show(1);
document.getElementById('fullscreen').onclick=async()=>{{try{{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}}catch{{document.getElementById('counter').textContent='Полный экран недоступен в этом окне';}}}};
document.addEventListener('keydown',e=>{{if(e.key==='ArrowRight')show(1);if(e.key==='ArrowLeft')show(-1);}});show(0);
</script></body></html>'''
    return doc
