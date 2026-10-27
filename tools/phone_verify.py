"""Exercise documents and planning through the running phone API."""

import argparse
import asyncio
import io
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv

from tools.phone_connect import PROFILE, login

API = "http://127.0.0.1:8000"


def fixtures():
    from docx import Document
    from pptx import Presentation

    marker = "Knowly document check " + uuid4().hex[:8]
    word = Document()
    word.add_heading(marker, 0)
    word.add_paragraph("Тест: повторить теорему Пифагора за 30 минут.")
    row = word.add_table(rows=1, cols=2).rows[0]
    row.cells[0].text, row.cells[1].text = "Катеты", "3 и 4"
    word_bytes = io.BytesIO()
    word.save(word_bytes)
    slides = Presentation()
    for title, text in ((marker, "Теорема Пифагора"), ("Проверка", "3² + 4² = 5²")):
        slide = slides.slides.add_slide(slides.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = text
    slide_bytes = io.BytesIO()
    slides.save(slide_bytes)
    return marker, [("docx", word_bytes.getvalue(), 1), ("pptx", slide_bytes.getvalue(), 2)]


async def request(client, method, path, **kwargs):
    response = await client.request(method, API + path, **kwargs)
    response.raise_for_status()
    return response


async def documents(client):
    marker, samples = fixtures()
    for kind, data, pages in samples:
        print("Проверяю " + kind.upper() + "…")
        uploaded = await request(
            client,
            "POST",
            "/api/documents",
            files={"file": ("knowly-check." + kind, data)},
            timeout=90,
        )
        document = uploaded.json()["id"]
        preview = (await request(client, "GET", f"/api/documents/{document}/preview")).json()
        if marker not in json.dumps(preview, ensure_ascii=False) or len(preview["pages"]) != pages:
            raise SystemExit("Preview mismatch: " + kind)
        if kind == "docx" and not any(
            b.get("type") == "table" for p in preview["pages"] for b in p["blocks"]
        ):
            raise SystemExit("DOCX table missing")
        original = await request(client, "GET", f"/api/documents/{document}/download")
        if original.content != data:
            raise SystemExit("Downloaded file differs: " + kind)
        viewer = await request(client, "GET", f"/api/documents/{document}/viewer")
        if "requestFullscreen" not in viewer.text or marker not in viewer.text:
            raise SystemExit("Viewer missing content or fullscreen controls: " + kind)
        print(kind.upper() + " upload / parse / preview / download / viewer: OK")
    print("Document check: OK")
    print("Два тестовых документа сохранены в аккаунте. Извлечение задач через Groq не вызывается.")
    print("HTML просмотрщика проверен; нажатие полного экрана в браузере ещё не проверялось.")


async def planner(client, wait_seconds=45):
    response = await client.get(API + "/api/timetable")
    if response.status_code == 409:
        print("Расписание ещё не задано. Можно создать тестовое: Asia/Qyzylorda,")
        print("ежедневно 16:00–18:00, занято 16:30–17:00. Оно останется в аккаунте.")
        if input("Создать такое расписание? [да/нет]: ").strip().lower() != "да":
            print("Проверка отменена; расписание не создано.")
            return
        schedule = {
            "timezone": "Asia/Qyzylorda",
            "available_windows": [
                {"weekday": i, "start": "16:00", "end": "18:00"} for i in range(7)
            ],
            "blocked_windows": [{"weekday": i, "start": "16:30", "end": "17:00"} for i in range(7)],
            "exceptions": [],
        }
        await request(client, "PUT", "/api/timetable", json=schedule)
    else:
        response.raise_for_status()
        schedule = response.json()
        print("Использую текущее расписание без его изменения.")
    from app.models import Schedule
    from app.planner import subtract, wall

    model = Schedule(**schedule)
    zone = ZoneInfo(model.timezone)
    today = datetime.now(timezone.utc).astimezone(zone).date()
    selected = None
    for offset in range(1, 15):
        day = today + timedelta(days=offset)
        saved = await client.get(API + "/api/plan/saved/" + day.isoformat())
        if saved.status_code == 200:
            continue  # Never replace an existing saved plan.
        if saved.status_code != 404:
            saved.raise_for_status()
        baseline = (
            await request(client, "GET", "/api/plan/today", params={"plan_date": day.isoformat()})
        ).json()
        if len(baseline["steps"]) >= 4:
            continue
        windows = [
            (wall(day, s.start, zone), wall(day, s.end, zone))
            for s in model.available_windows
            if s.weekday == day.weekday()
        ]
        busy = [
            (wall(day, s.start, zone), wall(day, s.end, zone))
            for s in model.blocked_windows
            if s.weekday == day.weekday()
        ]
        busy += [
            (wall(day, s.start, zone), wall(day, s.end, zone))
            for s in model.exceptions
            if s.date == day
        ]
        occupied = [
            (datetime.fromisoformat(s["start"]), datetime.fromisoformat(s["end"]))
            for s in baseline["steps"]
        ]
        free = [
            (a, b) for a, b in subtract(windows, busy + occupied) if b - a >= timedelta(minutes=30)
        ]
        if free:
            selected = day, windows, busy, free[0][1]
            break
    if not selected:
        raise SystemExit(
            "Нет свободного тестового дня на ближайшие 14 дней. Существующие планы сохранены."
        )
    day, windows, busy, deadline = selected
    task = (
        await request(
            client,
            "POST",
            "/api/tasks",
            json={
                "title": "[Knowly test] Теорема Пифагора " + uuid4().hex[:6],
                "subject": "Geometry",
                "duration_minutes": 30,
                "deadline": deadline.isoformat(),
            },
        )
    ).json()["id"]
    # Concurrent watcher replans earlier saved days when this task is created.
    # Keep the synthetic task on the selected test day rather than relying on
    # a request sequence that happens to prevent the worker from running.
    detail = (await request(client, "GET", f"/api/tasks/{task}")).json()
    await request(
        client,
        "PATCH",
        f"/api/tasks/{task}",
        json={
            "expected_revision": detail["revision"],
            "not_before": datetime.combine(day, datetime.min.time(), tzinfo=zone).isoformat(),
        },
    )
    print("Тестовая задача создана: 30 минут. Это заданный пример, не извлечение ИИ из файла.")
    plan = (
        await request(client, "GET", "/api/plan/today", params={"plan_date": day.isoformat()})
    ).json()
    steps = [s for s in plan["steps"] if s["task_id"] == task]
    if len(steps) != 1:
        raise SystemExit("Тестовая задача не попала в preview. Проверь ёмкость и лимит шагов.")
    left, right = (datetime.fromisoformat(steps[0][k]) for k in ("start", "end"))
    if (
        right - left != timedelta(minutes=30)
        or right > deadline
        or not any(a <= left and right <= b for a, b in windows)
        or any(left < b and a < right for a, b in busy)
    ):
        raise SystemExit("Ошибка размещения задачи в плане.")
    print("Окна / занятое время / длительность / дедлайн: OK")
    print(
        "Запланировано:", left.astimezone(zone).isoformat(), "—", right.astimezone(zone).isoformat()
    )
    saved = (
        await request(
            client,
            "POST",
            "/api/plan/save",
            json={
                "plan_date": day.isoformat(),
                "expected_version": 0,
                "expected_revision": plan["revision"],
            },
        )
    ).json()
    print("Сохранение нового тестового плана: OK")
    conflict = await client.post(
        API + "/api/plan/save",
        json={
            "plan_date": day.isoformat(),
            "expected_version": 0,
            "expected_revision": plan["revision"],
        },
    )
    if conflict.status_code != 409:
        raise SystemExit("Проверка защиты от устаревшей версии не прошла.")
    print("Защита от устаревшей версии: OK")
    await request(client, "PATCH", f"/api/tasks/{task}/status", json={"status": "completed"})
    print("Задача завершена; ожидаю автоматическую перестройку worker…")
    until = asyncio.get_running_loop().time() + wait_seconds
    while asyncio.get_running_loop().time() < until:
        rebuilt = (await request(client, "GET", "/api/plan/saved/" + day.isoformat())).json()
        if not rebuilt["stale"] and rebuilt["version"] > saved["version"]:
            if any(s["task_id"] == task for s in rebuilt["steps"]):
                raise SystemExit("Завершённая задача осталась в перестроенном плане.")
            print("Worker replan: OK")
            print("Planner check: OK")
            return
        await asyncio.sleep(1)
    raise SystemExit(
        "Worker replan: TIMEOUT. Задача завершена; проверь, что worker работает с .env.phone.cloud."
    )


async def run(kind):
    async with httpx.AsyncClient(timeout=30) as client:
        token = await login(client)
        client.headers["Authorization"] = "Bearer " + token
        capabilities = (await request(client, "GET", "/api/capabilities")).json()
        if capabilities.get("auth") != "supabase" or capabilities.get("database") != "postgresql":
            raise SystemExit("Для этой проверки запусти API с .env.phone.cloud.")
        await (documents(client) if kind == "documents" else planner(client))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("documents", "planner"))
    args = parser.parse_args()
    if not PROFILE.is_file():
        raise SystemExit("Запусти из корня Knowly с .env.phone.cloud и активной venv.")
    load_dotenv(PROFILE, override=True)
    try:
        asyncio.run(run(args.kind))
    except httpx.HTTPStatusError as error:
        raise SystemExit(
            "HTTP status: " + str(error.response.status_code) + " Path: " + error.request.url.path
        ) from None
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        raise SystemExit("Verification failed: " + type(error).__name__) from None


if __name__ == "__main__":
    main()
