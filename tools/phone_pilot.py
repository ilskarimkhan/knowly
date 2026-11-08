"""Phone preflight and synthetic Telegram fixtures; optional explicit Groq evaluation."""

import argparse
import asyncio
import json
import statistics
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from fastapi import HTTPException

from tools.phone_connect import PROFILE, login
from tools.phone_verify import API, request

FEATURES = ("task_sessions", "document_evidence", "proposal_corrections", "telegram_ui")


def write_json(path, value):
    # Create private from the first byte, including checkpoint/report files.
    import os

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)


def fixtures(directory, zone, now=None):
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(zone)).date()
    directory.mkdir(parents=True, exist_ok=False, mode=0o700)
    deadlines = [
        datetime.combine(today + timedelta(days=i), time(18), ZoneInfo(zone)).isoformat()
        for i in (2, 3, 4)
    ]
    subjects = [("Пифагор", 30), ("Строение клетки", 25), ("Великий шёлковый путь", 40)]
    full = "Синтетический тест Knowly. Часовой пояс: " + zone + ".\n\n"
    expected = []
    for index, ((title, minutes), deadline) in enumerate(zip(subjects, deadlines, strict=True), 1):
        name = f"Пилот A{index}: {title}"
        full += (
            f"{name}. Выполнить упражнение. Длительность: {minutes} минут. Дедлайн: {deadline}.\n\n"
        )
        expected.append({"title": name, "duration_minutes": minutes, "deadline": deadline})
    samples = {
        "01_assignments.txt": full,
        "02_missing_fields.txt": "Пилот B1: Квадратные уравнения. Решить задания 1–5. Срок сдачи и длительность преподаватель не указал. Не придумывайте эти значения.\n",
        "03_conflicting_deadline.txt": f"Пилот C1: Анализ стихотворения. Длительность 15 минут. В заголовке срок {deadlines[0]}, в таблице {deadlines[1]}. Какая версия верная, неизвестно.\n",
        "04_no_assignments.txt": "Информационное объявление: библиотека получила новые учебники. Заданий и сроков сдачи в этом сообщении нет.\n",
    }
    for name, text in samples.items():
        (directory / name).write_text(text, encoding="utf-8")
    write_json(
        directory / "expected.json",
        {
            "timezone": zone,
            "01_assignments.txt": expected,
            "02_missing_fields.txt": {"tasks": 1, "deadline": None, "duration_minutes": None},
            "03_conflicting_deadline.txt": {"tasks": 1, "deadline": None, "duration_minutes": 15},
            "04_no_assignments.txt": {"tasks": 0},
        },
    )
    return directory


async def preflight(client):
    health = (await request(client, "GET", "/health")).json()
    if not all(health.get("features", {}).get(name) is True for name in FEATURES):
        raise SystemExit(
            "API ещё старой версии. Обнови код и перезапусти API и worker по docs/RELIABILITY.md."
        )
    print("Версия API с исправлениями: OK", flush=True)
    token = await login(client)
    client.headers["Authorization"] = "Bearer " + token
    caps = (await request(client, "GET", "/api/capabilities")).json()
    if caps.get("auth") != "supabase" or caps.get("database") != "postgresql":
        raise SystemExit("API запущен без облачного профиля. Перезапусти его с .env.phone.cloud.")
    print("Авторизация Supabase / PostgreSQL: OK", flush=True)
    sources = (await request(client, "GET", "/api/sources")).json()
    linked = any(
        s["platform"] == "telegram" and s["enabled"] and s["agent_channels"] for s in sources
    )
    print(
        "Привязка Telegram: "
        + ("найдена" if linked else "не найдена — выполни привязку через phone_connect telegram")
    )
    response = await client.get(API + "/api/timetable")
    if response.status_code == 409:
        raise SystemExit("Сначала настрой учебные окна. Этот тест не меняет расписание.")
    response.raise_for_status()
    zone = response.json()["timezone"]
    print("Расписание: OK", flush=True)
    if not linked:
        raise SystemExit("Для проверки бота сначала нужен связанный личный чат Telegram.")
    return zone


async def benchmark(client, directory):
    from tools.evaluate_study import collect, report

    identity = (await request(client, "GET", "/api/sync/identity")).json()
    user = str(UUID(identity["user_id"]))
    cases = json.loads(Path("evals/study_cases.json").read_text(encoding="utf-8"))
    predictions, durations = {}, {}

    def started(ident):
        print(f"[{len(predictions) + 1}/{len(cases)}] {ident}: запрос к Groq…", flush=True)

    def completed(ident, result, seconds):
        predictions[ident], durations[ident] = result, seconds
        write_json(directory / "predictions.json", predictions)
        write_json(directory / "durations.json", durations)
        print(f"Готово за {seconds:.1f} с", flush=True)

    print(
        f"Отправляю {len(cases)} синтетических текстов в Groq. Нужен действующий extraction grant.",
        flush=True,
    )
    await collect(cases, user, "groq", on_start=started, on_result=completed)
    result = report(cases, predictions)
    result["latency_seconds"] = {
        "median": statistics.median(durations.values()),
        "maximum": max(durations.values()),
    }
    write_json(directory / "report.json", result)
    print(
        json.dumps(
            {k: result[k] for k in ("precision", "recall", "field_accuracy", "latency_seconds")},
            ensure_ascii=False,
            indent=2,
        )
    )
    print("Это оценка извлечения моделью. Доставка Telegram и работа worker проверяются отдельно.")


async def run(output_dir, run_benchmark=False):
    async with httpx.AsyncClient(timeout=30) as client:
        zone = await preflight(client)
        directory = fixtures(output_dir, zone)
        print("Тестовые файлы: " + str(directory))
        print(
            "Отправь боту 01_assignments.txt: ожидаются 3 задания с цитатами. Проверь и подтверди."
        )
        print(
            "02_missing_fields.txt: срок и минуты нужно уточнить кнопками; до этого применение запрещено."
        )
        print(
            "03_conflicting_deadline.txt: срок требует уточнения. 04_no_assignments.txt: новых задач быть не должно."
        )
        print(
            "Базовая проверка выполнена. Ответы ИИ, worker, кнопки и доставка Telegram ещё не проверены."
        )
        if run_benchmark:
            await benchmark(client, directory)
        return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--files-dir",
        type=Path,
        default=Path("work"),
        help="Parent directory for a new unique fixture folder; can be Android Downloads",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Explicitly spend up to 12 Groq calls on synthetic extraction cases; does not extend consent",
    )
    args = parser.parse_args()
    if not PROFILE.is_file():
        raise SystemExit("Запусти из /root/knowly с активной .venv и файлом .env.phone.cloud.")
    load_dotenv(PROFILE, override=True)
    directory = args.files_dir / (
        "knowly-pilot-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]
    )
    try:
        asyncio.run(run(directory, args.benchmark))
    except HTTPException as error:
        if error.status_code == 403:
            raise SystemExit(
                "Нет действующего разрешения: в Telegram открой ⚙️ Настройки → Разрешить / продлить на час. Затем можно повторить тест. Уже полученные результаты сохранены в "
                + str(directory)
            ) from None
        raise SystemExit(
            "Проверка ИИ остановлена. HTTP "
            + str(error.status_code)
            + ". Результаты: "
            + str(directory)
        ) from None
    except httpx.HTTPStatusError as error:
        raise SystemExit(
            "HTTP " + str(error.response.status_code) + "; путь " + error.request.url.path
        ) from None
    except httpx.HTTPError:
        raise SystemExit("Нет ответа API или внешней службы. Проверь API и соединение.") from None
    except (ValueError, KeyError, OSError) as error:
        raise SystemExit("Проверка остановлена: " + type(error).__name__) from None


if __name__ == "__main__":
    main()
