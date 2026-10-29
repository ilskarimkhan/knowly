"""Standalone escaped study-map snapshot for authenticated fetch or Blob viewers."""

import html
import secrets


def render(data):
    nonce = secrets.token_urlsafe(20)
    root = data["root"]
    branches = []
    for branch in root["children"]:
        children = "".join(
            "<li>" + html.escape(child["label"]) + "</li>" for child in branch["children"]
        )
        branches.append(
            "<details open><summary>"
            + html.escape(branch["label"])
            + "</summary><ul>"
            + children
            + "</ul></details>"
        )
    stale = (
        "<p role='status'>Задача изменилась: материалы могут устареть.</p>" if data["stale"] else ""
    )
    return f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'">
<title>Knowly — карта темы</title><style nonce="{nonce}">body{{font:18px/1.5 system-ui;margin:0;background:#f4f6fb;color:#192335}}nav{{padding:1rem;background:#192335;color:white}}button{{font:inherit;padding:.4rem}}main{{max-width:960px;margin:auto;padding:1.5rem}}details{{background:white;border-left:4px solid #4d69b7;margin:1rem 0;padding:1rem;overflow-wrap:anywhere}}summary{{cursor:pointer;font-weight:bold}}li{{padding:.3rem}}:fullscreen{{overflow:auto}}</style>
<nav><button id="fullscreen">Полный экран</button></nav><main><h1>{html.escape(root["label"])}</h1>{stale}<p>Карта создана из учебных материалов; сверяйте факты с источниками.</p>{"".join(branches)}</main>
<script nonce="{nonce}">document.getElementById('fullscreen').onclick=async()=>{{try{{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}}catch{{document.getElementById('fullscreen').textContent='Полный экран недоступен';}}}};</script></html>'''
