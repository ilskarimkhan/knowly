"""Curated and generative high-yield study notes, downloadable files, and flashcards."""

import asyncio
import json
import re
from uuid import uuid4

from pydantic import BaseModel, Field

from app.db import changed, revision

# High-yield curated knowledge base for instant zero-token responses
CURATED_NOTES = {
    "кулон": {
        "title": "Закон Кулона и электростатика",
        "subject": "Физика",
        "formulas": [
            "F = k · |q₁ · q₂| / r²",
            "k = 1 / (4πε₀) ≈ 9 · 10⁹ Н·м²/Кл²",
            "F_среда = F_вакуум / ε",
        ],
        "summary": (
            "📌 **Закон Кулона**\n"
            "Сила взаимодействия двух точечных неподвижных зарядов в вакууме прямо пропорциональна произведению модулей зарядов и обратно пропорциональна квадрату расстояния между ними.\n\n"
            "📐 **Формула:**\n"
            "`F = k · (|q₁| · |q₂|) / r²`\n"
            "• `F` — сила Кулона (Ньютоны, Н)\n"
            "• `q₁, q₂` — величины зарядов (Кулоны, Кл)\n"
            "• `r` — расстояние между зарядами (метры, м)\n"
            "• `k ≈ 9 · 10⁹ Н·м²/Кл²` — коэффициент пропорциональности\n\n"
            "💡 **Подводные камни на экзаменах:**\n"
            "1. Заряды должны быть точечными (размеры тел пренебрежимо малы по сравнению с расстоянием).\n"
            "2. Если заряды в среде (вода, керосин), сила уменьшается в `ε` раз: `F = F₀ / ε` (у воды ε = 81!).\n"
            "3. Одноимённые заряды отталкиваются (+ и +; - и -), разноимённые притягиваются (+ и -).\n\n"
            "✍️ **Пример задачи:**\n"
            "Два заряда `q₁ = 2 мкКл` (2·10⁻⁶ Кл) и `q₂ = 4 мкКл` находятся на расстоянии `r = 0.2 м` в воздухе.\n"
            "Решение: `F = 9·10⁹ · (2·10⁻⁶ · 4·10⁻⁶) / 0.04 = 72·10⁻³ / 0.04 = 1.8 Н`.\n"
            "Ответ: Сила отталкивания равна 1.8 Н."
        ),
        "cards": [
            {
                "q": "Как изменится сила Кулона, если расстояние между зарядами увеличить в 3 раза?",
                "a": "Уменьшится в 9 раз, так как сила обратно пропорциональна квадрату расстояния (r²).",
            },
            {
                "q": "В чем физический смысл диэлектрической проницаемости среды ε?",
                "a": "Показывает, во сколько раз сила взаимодействия зарядов в данной среде меньше, чем в вакууме.",
            },
            {
                "q": "Как взаимодействуют два заряда с противоположными знаками?",
                "a": "Притягиваются друг к другу вдоль прямой, соединяющей их центры.",
            },
        ],
    },
    "кинематик": {
        "title": "Основы кинематики: прямолинейное движение",
        "subject": "Физика",
        "formulas": [
            "v(t) = v₀ + a·t",
            "s(t) = v₀·t + (a·t²) / 2",
            "v² - v₀² = 2·a·s",
        ],
        "summary": (
            "📌 **Равноускоренное движение**\n"
            "Движение, при котором скорость тела за любые равные промежутки времени изменяется на одинаковую величину (`a = const`).\n\n"
            "📐 **Ключевые формулы:**\n"
            "• Скорость: `v = v₀ + at`\n"
            "• Перемещение: `s = v₀t + at²/2`\n"
            "• Формула без времени: `v² - v₀² = 2as`\n\n"
            "💡 **Подводные камни:**\n"
            "1. Знаки проекций! Если тело тормозит, проекция ускорения отрицательна (`a < 0`).\n"
            "2. При свободном падении вертикально вверх в верхней точке `v = 0`, а ускорение `g ≈ 9.8 м/с²` направлено вниз."
        ),
        "cards": [
            {
                "q": "Чему равна скорость тела в наивысшей точке при броске вертикально вверх?",
                "a": "Скорость равна 0 м/с, после чего тело начинает ускоренное падение вниз под действием силы тяжести.",
            },
            {
                "q": "Какая формула связывает начальную скорость, конечную скорость и перемещение без времени?",
                "a": "v² - v₀² = 2·a·s",
            },
        ],
    },
    "квадратн": {
        "title": "Квадратные уравнения и теорема Виета",
        "subject": "Математика",
        "formulas": [
            "ax² + bx + c = 0",
            "D = b² - 4ac",
            "x₁,₂ = (-b ± √D) / (2a)",
            "x₁ + x₂ = -b/a,  x₁ · x₂ = c/a",
        ],
        "summary": (
            "📌 **Квадратное уравнение**\n"
            "Уравнение вида `ax² + bx + c = 0`, где `a ≠ 0`.\n\n"
            "📐 **Дискриминант:**\n"
            "• `D > 0` — 2 различных корня: `x = (-b ± √D)/(2a)`\n"
            "• `D = 0` — 1 корень (кратности 2): `x = -b/(2a)`\n"
            "• `D < 0` — действительных корней нет\n\n"
            "💡 **Теорема Виета:**\n"
            "Для приведенного уравнения `x² + px + q = 0`:\n"
            "`x₁ + x₂ = -p`,  `x₁ · x₂ = q`."
        ),
        "cards": [
            {
                "q": "Сколько действительных корней имеет квадратное уравнение при D < 0?",
                "a": "0 действительных корней (график параболы не пересекает ось OX).",
            },
            {
                "q": "Чему равна сумма корней уравнения x² - 7x + 12 = 0 по теореме Виета?",
                "a": "Сумма корней равна 7 (коэффициент b с противоположным знаком). Сами корни: 3 и 4.",
            },
        ],
    },
}


def translit(text):
    tbl = {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "g",
        "д": "d",
        "е": "e",
        "ё": "yo",
        "ж": "zh",
        "з": "z",
        "и": "i",
        "й": "y",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "shch",
        "ъ": "",
        "ы": "y",
        "ь": "",
        "э": "e",
        "ю": "yu",
        "я": "ya",
        " ": "_",
    }
    res = "".join(tbl.get(c, c) for c in text.lower())
    return re.sub(r"[^a-zA-Z0-9_]+", "", res)[:30].strip("_") or "konspekt"


class FlashcardSchema(BaseModel):
    q: str = Field(description="Вопрос для самопроверки")
    a: str = Field(description="Точный ответ на вопрос")


class StudyNoteSchema(BaseModel):
    title: str = Field(description="Название темы")
    subject: str = Field(description="Предмет")
    formulas: list[str] = Field(default_factory=list, description="Ключевые формулы или законы")
    summary: str = Field(description="Структурированный конспект в markdown")
    cards: list[FlashcardSchema] = Field(default_factory=list, description="Карточки самопроверки")


async def generate_deep_study_notes(
    topic: str, subject: str = "Общее", timeout: float = 12.0
) -> dict | None:
    """Uses FreeAIRouter with multi-provider fallback to generate rich academic study notes."""
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        if not router.get_providers():
            return None
        prompt = (
            f"Создай глубокий и понятный учебный конспект по теме: «{topic}» (предмет: {subject}).\n"
            "В summary обязательно включи:\n"
            "📌 Суть темы простыми словами\n"
            "📐 Главные законы и формулы (с расшифровкой величин)\n"
            "💡 Подводные камни и частые ошибки на экзаменах\n"
            "✍️ Пример типовой задачи или практического применения с подробным решением\n"
            "🎯 Чек-лист для самопроверки\n"
            "В cards добавь 3-5 полезных карточек для самопроверки (вопрос и ответ)."
        )
        res = await asyncio.wait_for(
            router.chat_structured(
                schema=StudyNoteSchema,
                prompt=prompt,
                system_prompt="Ты первоклассный преподаватель и методист. Объясняй доступно, структурно и интересно.",
            ),
            timeout=timeout,
        )
        return {
            "title": res.title,
            "subject": res.subject or subject,
            "formulas": res.formulas,
            "summary": res.summary,
            "cards": [{"q": c.q, "a": c.a} for c in res.cards],
        }
    except Exception:
        return None


def generate_study_notes(
    c, user, topic, subject="Общее", task_id=None, structured_data: dict | None = None
):
    clean_topic = (topic or "Учебный материал").strip() or "Учебный материал"
    low = clean_topic.lower()

    # 1. Use structured data from deep LLM if provided
    matched = None
    if structured_data:
        title = structured_data["title"]
        subj = structured_data["subject"]
        summary_text = structured_data["summary"]
        cards = structured_data["cards"]
        formulas = structured_data.get("formulas", [])
    else:
        # 2. Find curated match or build default structured summary
        for kw, item in CURATED_NOTES.items():
            if kw in low:
                matched = item
                break

        if matched:
            title = matched["title"]
            subj = matched["subject"]
            summary_text = matched["summary"]
            cards = matched["cards"]
            formulas = matched.get("formulas", [])
        else:
            title = f"Конспект: {clean_topic[0].upper() + clean_topic[1:]}"
            subj = subject
            summary_text = (
                f"📌 **{title}**\n"
                f"Предмет: {subj}\n\n"
                f"💡 **Основные понятия темы:**\n"
                f"• Систематизация ключевых определений и законов по теме «{clean_topic}».\n"
                f"• Взаимосвязь величин и физический/математический смысл изучаемых явлений.\n\n"
                f"🎯 **Чек-лист для самопроверки:**\n"
                f"1. Можете ли вы сформулировать главное определение темы своими словами?\n"
                f"2. Знаете ли вы базовые формулы и единицы измерения ключевых величин?\n"
                f"3. Умеете ли решать типовую задачу базового уровня сложности?"
            )
            cards = [
                {
                    "q": f"В чем основная суть темы «{clean_topic}»?",
                    "a": f"Изучение базовых законов, формул и практического применения в рамках предмета {subj}.",
                },
                {
                    "q": f"Какой первый шаг при решении задач по теме «{clean_topic}»?",
                    "a": "Внимательно записать «Дано», перевести все величины в систему СИ и выбрать расчетную формулу.",
                },
            ]
            formulas = []

    # Build markdown document file
    md_content = (
        f"# {title}\n**Предмет:** {subj}\n\n"
        + summary_text
        + "\n\n## Карточки для самопроверки\n\n"
    )
    for i, card in enumerate(cards, 1):
        md_content += f"**Вопрос {i}:** {card['q']}\n*Ответ:* {card['a']}\n\n"

    file_bytes = md_content.encode("utf-8")
    filename = f"Konspekt_{translit(clean_topic)}.md"

    # Save to documents table
    doc_id = str(uuid4())
    preview_data = {
        "type": "study_note",
        "title": title,
        "topic": clean_topic,
        "subject": subj,
        "task_id": task_id,
        "formulas": formulas,
        "summary": summary_text,
        "cards": cards,
    }

    c.execute(
        "INSERT INTO documents VALUES(?,?,?,?,?,?)",
        (doc_id, user, title, "txt", json.dumps(preview_data, ensure_ascii=False), md_content),
    )
    revision(c, user)
    changed(c, user, "document.created", doc_id)

    return {
        "document_id": doc_id,
        "title": title,
        "subject": subj,
        "summary_text": summary_text,
        "filename": filename,
        "file_bytes": file_bytes,
        "flashcards": cards,
    }
