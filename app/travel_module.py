"""app/travel_module.py - Travel & Smart Choice Decision Engine (Phase 3.3).

Provides multi-criteria decision analysis (MCDA) and comparative parameter matrices
for travel, student accommodations, transportation, study co-workings, and tech choices:
  1. Multi-criteria weighting and parameter scoring (Price, Location, Study Comfort, Rating).
  2. Publication-quality comparison matrix (Markdown table + Segoe UI openpyxl Excel export).
  3. Pros & Cons analysis with pedagogical/practical agent recommendation (Top Pick).
  4. 1-click integration with Knowly schedule (turn choice into a task) and XLSX download.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pydantic import BaseModel
from pydantic import Field as PydanticField

from app.telegram_ui import button, inline

# Design tokens matching Knowly Academic Palette
FONT_FAMILY = "Segoe UI"
COLOR_HEADER_BG = "1E293B"  # Slate-800
COLOR_HEADER_TEXT = "FFFFFF"
COLOR_SUBHEADER_BG = "F1F5F9"  # Slate-100
COLOR_ZEBRA = "F8FAFC"  # Slate-50
COLOR_WHITE = "FFFFFF"
COLOR_BORDER = "CBD5E1"  # Slate-300
COLOR_PRIMARY = "2563EB"  # Royal Blue
COLOR_ACCENT = "059669"  # Emerald
COLOR_WARN = "D97706"  # Amber
COLOR_WINNER_BG = "ECFDF5"  # Emerald-50

THIN_BORDER = Border(
    left=Side(style="thin", color=COLOR_BORDER),
    right=Side(style="thin", color=COLOR_BORDER),
    top=Side(style="thin", color=COLOR_BORDER),
    bottom=Side(style="thin", color=COLOR_BORDER),
)

DOUBLE_BOTTOM_BORDER = Border(
    left=Side(style="thin", color=COLOR_BORDER),
    right=Side(style="thin", color=COLOR_BORDER),
    top=Side(style="thin", color=COLOR_BORDER),
    bottom=Side(style="double", color=COLOR_ACCENT),
)


@dataclass
class Criterion:
    """Evaluation criterion for decision analysis."""

    key: str
    label: str
    weight: float  # 0.0 to 1.0 (relative importance)
    unit: str = ""
    higher_is_better: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class OptionItem:
    """A candidate option being compared (hotel, ticket, co-working, device)."""

    id: str
    name: str
    price_val: float
    price_label: str
    rating: float  # 0.0 to 5.0
    scores: dict[str, float] = field(default_factory=dict)  # criterion_key -> score (0 to 10)
    pros: list[str] = field(default_factory=list)
    cons: list[str] = field(default_factory=list)
    badge: str = ""  # e.g. "Выбор для учебы", "Эконом", "Топ-локация"
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SmartChoiceMatrix:
    """Full comparative decision matrix with weighted scoring and agent verdict."""

    matrix_id: str
    title: str
    category: str  # "hotel", "transport", "coworking", "device", "general"
    criteria: list[Criterion]
    options: list[OptionItem]
    verdict: str
    winner_id: str

    def calculate_total_score(self, opt: OptionItem) -> float:
        """Calculates normalized weighted score (0.0 to 10.0)."""
        total = 0.0
        total_weight = sum(c.weight for c in self.criteria) or 1.0
        for crit in self.criteria:
            s = opt.scores.get(crit.key, 5.0)
            total += s * (crit.weight / total_weight)
        return round(total, 2)

    def to_dict(self) -> dict:
        return {
            "matrix_id": self.matrix_id,
            "title": self.title,
            "category": self.category,
            "criteria": [c.to_dict() for c in self.criteria],
            "options": [o.to_dict() for o in self.options],
            "verdict": self.verdict,
            "winner_id": self.winner_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SmartChoiceMatrix":
        criteria = [Criterion(**c) for c in data.get("criteria", [])]
        options = [OptionItem(**o) for o in data.get("options", [])]
        return cls(
            matrix_id=str(data["matrix_id"]),
            title=str(data["title"]),
            category=str(data.get("category", "general")),
            criteria=criteria,
            options=options,
            verdict=str(data.get("verdict", "")),
            winner_id=str(data.get("winner_id", "")),
        )

    def to_markdown(self) -> str:
        """Generates a clean Markdown comparison table with pros & cons and verdict."""
        lines = [
            f"📊 **Матрица сравнения: {self.title}**",
            f"Категория: *{self.category.capitalize()}*  |  Параметров сравнения: {len(self.criteria)}\n",
        ]

        # Markdown Table Header
        header_cols = (
            ["Вариант", "Стоимость", "Рейтинг"] + [c.label for c in self.criteria] + ["Балл"]
        )
        lines.append("| " + " | ".join(header_cols) + " |")
        lines.append("| " + " | ".join(["---"] * len(header_cols)) + " |")

        for opt in self.options:
            is_win = opt.id == self.winner_id
            name_col = f"**{opt.name}** 🏆" if is_win else opt.name
            if opt.badge:
                name_col += f" ({opt.badge})"
            tot_score = self.calculate_total_score(opt)

            crit_cols = []
            for c in self.criteria:
                sc = opt.scores.get(c.key, 5.0)
                crit_cols.append(f"{sc:.1f}/10")

            row_cells = (
                [
                    name_col,
                    opt.price_label,
                    f"⭐️ {opt.rating:.1f}",
                ]
                + crit_cols
                + [f"**{tot_score:.2f}**"]
            )
            lines.append("| " + " | ".join(row_cells) + " |")

        lines.append("")
        lines.append("### 🔍 Анализ плюсов и минусов:")
        for opt in self.options:
            is_win = opt.id == self.winner_id
            badge_str = f" [{opt.badge}]" if opt.badge else ""
            lines.append(f"• **{opt.name}**{badge_str}:")
            if opt.pros:
                lines.append(f"  - ➕ {'; '.join(opt.pros)}")
            if opt.cons:
                lines.append(f"  - ➖ {'; '.join(opt.cons)}")

        lines.append("")
        lines.append(f"🏆 **Вердикт Knowly:** {self.verdict}")
        return "\n".join(lines)


_log = logging.getLogger("knowly.travel_module")

# L1 in-memory cache; durable storage lives in `smart_choice_matrices` SQL table.
ACTIVE_MATRICES: dict[str, SmartChoiceMatrix] = {}
_MATRIX_OWNERS: dict[str, str] = {}


def save_matrix(matrix: SmartChoiceMatrix, user_id: str = "", connection=None) -> None:
    """Stores SmartChoiceMatrix in L1 cache and durable `smart_choice_matrices` SQL table."""
    ACTIVE_MATRICES[matrix.matrix_id] = matrix
    if user_id:
        _MATRIX_OWNERS[matrix.matrix_id] = str(user_id)
    else:
        _MATRIX_OWNERS.pop(matrix.matrix_id, None)
    payload_json = json.dumps(matrix.to_dict(), ensure_ascii=False)
    now = time.time()
    try:
        if connection is not None and not getattr(connection, "read_only", False):
            connection.execute(
                "INSERT INTO smart_choice_matrices (id, user_id, payload_json, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id, payload_json=excluded.payload_json",
                (matrix.matrix_id, str(user_id or ""), payload_json, now),
            )
            return
        from app.db import db

        with db(write=True) as c:
            c.execute(
                "INSERT INTO smart_choice_matrices (id, user_id, payload_json, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id, payload_json=excluded.payload_json",
                (matrix.matrix_id, str(user_id or ""), payload_json, now),
            )
    except Exception as exc:
        _log.debug("Durable matrix save skipped (%s); kept in L1 cache", exc)


def get_saved_matrix(c, matrix_id: str, user_id: str | None = None) -> SmartChoiceMatrix | None:
    """Loads SmartChoiceMatrix from L1 cache or `smart_choice_matrices` SQL table."""
    cached = ACTIVE_MATRICES.get(matrix_id)
    if cached is not None:
        owner = _MATRIX_OWNERS.get(matrix_id)
        if user_id is not None and owner and owner != user_id:
            return None
        return cached
    if c is None:
        return None
    row = c.execute(
        "SELECT user_id, payload_json FROM smart_choice_matrices WHERE id=?",
        (matrix_id,),
    ).fetchone()
    if not row:
        return None
    if user_id is not None and row["user_id"] and row["user_id"] != user_id:
        return None
    matrix = SmartChoiceMatrix.from_dict(json.loads(row["payload_json"]))
    ACTIVE_MATRICES[matrix_id] = matrix
    if row["user_id"]:
        _MATRIX_OWNERS[matrix_id] = str(row["user_id"])
    else:
        _MATRIX_OWNERS.pop(matrix_id, None)
    return matrix


def generate_hotel_comparison(
    city_or_topic: str, user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Generates a high-fidelity accommodation comparison matrix tailored for study/trips."""
    clean_city = re.sub(r"^(?:в|для|отели|гостиницы)\s+", "", city_or_topic, flags=re.I).strip(
        " :.,;"
    )
    title = f"Отели и жильё для поездки ({clean_city or 'Центр'})"

    criteria = [
        Criterion(key="location", label="Локация/Центр", weight=0.25),
        Criterion(key="study_comfort", label="Стол и Wi-Fi", weight=0.30),
        Criterion(key="price_score", label="Выгода/Бюджет", weight=0.25),
        Criterion(key="reviews", label="Чистота/Сервис", weight=0.20),
    ]

    options = [
        OptionItem(
            id="opt_1",
            name=f"Бизнес-отель «Центральный» ({clean_city or 'Центр'})",
            price_val=26000.0,
            price_label="26 000 ₸/ночь",
            rating=4.8,
            scores={"location": 9.5, "study_comfort": 9.2, "price_score": 7.0, "reviews": 9.4},
            pros=[
                "Большой рабочий стол в номере",
                "Оптоволоконный Wi-Fi 120 Мбит/с",
                "Завтрак 'шведский стол'",
            ],
            cons=["Выше среднего бюджета студента"],
            badge="Выбор для учёбы",
        ),
        OptionItem(
            id="opt_2",
            name=f"Апарт-отель «Уют & Коворкинг» ({clean_city or 'Кампус'})",
            price_val=17500.0,
            price_label="17 500 ₸/ночь",
            rating=4.6,
            scores={"location": 8.5, "study_comfort": 8.8, "price_score": 8.6, "reviews": 8.5},
            pros=[
                "Собственная кухня",
                "Бесплатная зона коворкинга на 1 этаже",
                "Тихий двор без шума машин",
            ],
            cons=["Пешком до метро 12 минут"],
            badge="Оптимальный баланс",
        ),
        OptionItem(
            id="opt_3",
            name=f"Смарт-хостел «Студент» ({clean_city or 'Центр'})",
            price_val=7500.0,
            price_label="7 500 ₸/ночь",
            rating=4.3,
            scores={"location": 8.8, "study_comfort": 6.8, "price_score": 9.8, "reviews": 7.8},
            pros=["Максимально бюджетно", "Шторки и розетки у каждой капсулы", "Центральный район"],
            cons=["Общий санузел", "Шумные соседи в общих зонах"],
            badge="Эконом",
        ),
    ]

    verdict = (
        f"Для академической поездки и продуктивной подготовки к олимпиаде/конференции в г. {clean_city} "
        "рекомендуется **Апарт-отель «Уют & Коворкинг»**: оптимальное сочетание цены (17 500 ₸), "
        "собственной рабочей зоны и тишины для концентрации."
    )

    mat_id = str(uuid4())[:8]
    matrix = SmartChoiceMatrix(
        matrix_id=mat_id,
        title=title,
        category="hotel",
        criteria=criteria,
        options=options,
        verdict=verdict,
        winner_id="opt_2",
    )
    save_matrix(matrix, user_id=user_id, connection=connection)
    return matrix


def generate_transport_comparison(
    route_or_topic: str, user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Generates a transport comparison matrix (High-speed Train vs Flight vs Compartment)."""
    clean_route = re.sub(
        r"^(?:на|билеты|поезд|самолет|в)\s+", "", route_or_topic, flags=re.I
    ).strip(" :.,;")
    title = f"Сравнение билетов и транспорта ({clean_route or 'Поездка'})"

    criteria = [
        Criterion(key="travel_time", label="Скорость/Время", weight=0.30),
        Criterion(key="study_fit", label="Удобство учиться", weight=0.25),
        Criterion(key="price_score", label="Цена/Бюджет", weight=0.25),
        Criterion(key="baggage", label="Багаж и гибкость", weight=0.20),
    ]

    options = [
        OptionItem(
            id="opt_1",
            name="Скоростной экспресс (Talgo / Ласточка)",
            price_val=14500.0,
            price_label="14 500 ₸",
            rating=4.7,
            scores={"travel_time": 7.5, "study_fit": 9.5, "price_score": 8.5, "baggage": 9.2},
            pros=[
                "Удобные розетки 220V и откидной столик для ноутбука",
                "Прибытие прямо в центр города",
                "Багаж включен",
            ],
            cons=["Время в пути дольше самолета (~5-6 часов)"],
            badge="Топ для учебы в дороге",
        ),
        OptionItem(
            id="opt_2",
            name="Авиаперелет (Эконом с ручной кладью)",
            price_val=28000.0,
            price_label="28 000 ₸",
            rating=4.5,
            scores={"travel_time": 9.8, "study_fit": 6.0, "price_score": 6.2, "baggage": 6.5},
            pros=["Время полета всего 1.5 часа", "Экономия целого дня"],
            cons=[
                "Дорога до аэропорта + регистрация за 2 часа",
                "Платный багаж",
                "Тесно работать с ноутбуком",
            ],
            badge="Самый быстрый",
        ),
        OptionItem(
            id="opt_3",
            name="Классический поезд (Купе)",
            price_val=9800.0,
            price_label="9 800 ₸",
            rating=4.1,
            scores={"travel_time": 5.5, "study_fit": 7.2, "price_score": 9.5, "baggage": 9.0},
            pros=["Низкая стоимость", "Полноценная полка для ночного сна"],
            cons=["Длительность в пути (~12-14 часов)", "Нестабильный интернет в пути"],
            badge="Эконом",
        ),
    ]

    verdict = (
        "Для студенческой поездки наиболее выгоден **Скоростной экспресс**: "
        "наличие стабильной розетки и широкого столика позволяет учиться или готовить доклад всю дорогу, "
        "а прибытие на центральный вокзал экономит средства на такси."
    )

    mat_id = str(uuid4())[:8]
    matrix = SmartChoiceMatrix(
        matrix_id=mat_id,
        title=title,
        category="transport",
        criteria=criteria,
        options=options,
        verdict=verdict,
        winner_id="opt_1",
    )
    save_matrix(matrix, user_id=user_id, connection=connection)
    return matrix


def generate_coworking_comparison(
    location_or_topic: str, user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Generates a comparison matrix for co-workings and study spaces."""
    title = f"Коворкинги и учебные пространства ({location_or_topic or 'Город'})"

    criteria = [
        Criterion(key="wifi", label="Wi-Fi и розетки", weight=0.30),
        Criterion(key="silence", label="Тишина и фокус", weight=0.25),
        Criterion(key="price_score", label="Стоимость дня", weight=0.25),
        Criterion(key="comfort", label="Кресла и напитки", weight=0.20),
    ]

    options = [
        OptionItem(
            id="opt_1",
            name="Академический коворкинг «Фокус»",
            price_val=3500.0,
            price_label="3 500 ₸/день",
            rating=4.9,
            scores={"wifi": 9.8, "silence": 9.5, "price_score": 8.0, "comfort": 9.2},
            pros=[
                "Зона абсолютной тишины (Deep Work)",
                "Эргономичные кресла",
                "Безлимитный кофе и чай",
            ],
            cons=["Требуется бронь за день"],
            badge="Выбор Knowly",
        ),
        OptionItem(
            id="opt_2",
            name="Молодежный хаб «Открытое Пространство»",
            price_val=2000.0,
            price_label="2 000 ₸/день",
            rating=4.4,
            scores={"wifi": 8.8, "silence": 6.8, "price_score": 9.5, "comfort": 8.2},
            pros=["Доступная цена", "Студенческая скидка 20%", "Рядом со станцией метро"],
            cons=["Шумные созвоны в открытом опенспейсе"],
            badge="Бюджетный",
        ),
        OptionItem(
            id="opt_3",
            name="Учебный зал Национальной Библиотеки",
            price_val=0.0,
            price_label="Бесплатно (читательский билет)",
            rating=4.6,
            scores={"wifi": 7.5, "silence": 9.8, "price_score": 10.0, "comfort": 7.0},
            pros=["Идеальная тишина", "Бесплатный вход", "Огромные академические столы"],
            cons=["Розетки не у каждого стола", "Вход только по билету до 20:00"],
            badge="Бесплатно",
        ),
    ]

    verdict = (
        "Если важен бескомпромиссный фокус перед экзаменом или дедлайном — выбирайте **Коворкинг «Фокус»**; "
        "для регулярных длительных занятий без затрат непревзойдённым остаётся **Учебный зал библиотеки**."
    )

    mat_id = str(uuid4())[:8]
    matrix = SmartChoiceMatrix(
        matrix_id=mat_id,
        title=title,
        category="coworking",
        criteria=criteria,
        options=options,
        verdict=verdict,
        winner_id="opt_1",
    )
    save_matrix(matrix, user_id=user_id, connection=connection)
    return matrix


def generate_device_comparison(
    device_topic: str, user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Generates comparison matrix for student laptops and study gadgets."""
    title = f"Сравнение техники для учебы ({device_topic or 'Ноутбуки'})"

    criteria = [
        Criterion(key="battery", label="Автономность батареи", weight=0.25),
        Criterion(key="performance", label="Производительность", weight=0.25),
        Criterion(key="portability", label="Вес и экран", weight=0.25),
        Criterion(key="price_score", label="Доступность/Цена", weight=0.25),
    ]

    options = [
        OptionItem(
            id="opt_1",
            name="Apple MacBook Air M2 / M3",
            price_val=480000.0,
            price_label="~480 000 ₸",
            rating=4.9,
            scores={"battery": 9.8, "performance": 9.2, "portability": 9.6, "price_score": 6.8},
            pros=[
                "16-18 часов автономной работы без розетки",
                "Вес 1.24 кг",
                "Бесшумное пассивное охлаждение",
            ],
            cons=["Высокая начальная стоимость"],
            badge="Топ автономность",
        ),
        OptionItem(
            id="opt_2",
            name="Lenovo ThinkPad E14 / L14 (Ryzen 5)",
            price_val=310000.0,
            price_label="~310 000 ₸",
            rating=4.6,
            scores={"battery": 8.2, "performance": 8.8, "portability": 8.0, "price_score": 8.6},
            pros=[
                "Легендарная надежная клавиатура для конспектов",
                "Апгрейд памяти и SSD",
                "Все нужные порты",
            ],
            cons=["Вес 1.6 кг, блок питания крупнее"],
            badge="Рабочая лошадка",
        ),
        OptionItem(
            id="opt_3",
            name="ASUS Vivobook 15 (Core i5 / 16GB)",
            price_val=240000.0,
            price_label="~240 000 ₸",
            rating=4.3,
            scores={"battery": 7.0, "performance": 8.2, "portability": 7.5, "price_score": 9.4},
            pros=["Лучшее соотношение цена/железо", "Большой 15.6' OLED экран"],
            cons=["Батарея держит 5-6 часов под нагрузкой"],
            badge="Эконом",
        ),
    ]

    verdict = (
        "Для студентов и работы на парах без привязки к розеткам лучшим выбором является **MacBook Air**; "
        "если бюджет ограничен или требуется Windows/Linux для специфического ПО — **ThinkPad E14**."
    )

    mat_id = str(uuid4())[:8]
    matrix = SmartChoiceMatrix(
        matrix_id=mat_id,
        title=title,
        category="device",
        criteria=criteria,
        options=options,
        verdict=verdict,
        winner_id="opt_1",
    )
    save_matrix(matrix, user_id=user_id, connection=connection)
    return matrix


def export_comparison_xlsx(matrix: SmartChoiceMatrix, output_path: str | None = None) -> bytes:
    """Exports the SmartChoiceMatrix to a styled Excel workbook with formulas and formatting."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Матрица сравнения"
    ws.views.sheetView[0].showGridLines = True

    # 1. Title Banner
    max_col = 3 + len(matrix.criteria) + 1
    end_col_letter = get_column_letter(max_col)

    ws.merge_cells(f"A1:{end_col_letter}1")
    ws["A1"] = f"МАТРИЦА СРАВНЕНИЯ: {matrix.title.upper()}"
    ws["A1"].font = Font(name=FONT_FAMILY, size=13, bold=True, color=COLOR_HEADER_TEXT)
    ws["A1"].fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells(f"A2:{end_col_letter}2")
    ws["A2"] = (
        f"Категория: {matrix.category.upper()}  |  Метод: Взвешенный многокритериальный анализ (MCDA)  |  Knowly Smart Choice"
    )
    ws["A2"].font = Font(name=FONT_FAMILY, size=9.5, color="64748B")
    ws["A2"].fill = PatternFill(start_color=COLOR_SUBHEADER_BG, fill_type="solid")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 18

    # 2. Table Header
    r = 4
    headers = ["Вариант", "Бейдж", "Стоимость", "Рейтинг"]
    for c in matrix.criteria:
        headers.append(f"{c.label} (вес {int(c.weight * 100)}%)")
    headers.append("Итоговый балл (из 10)")

    for c_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=r, column=c_idx, value=h)
        cell.font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_HEADER_TEXT)
        cell.fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[r].height = 26

    # 3. Data Rows
    data_start = 5
    for idx, opt in enumerate(matrix.options):
        curr_r = data_start + idx
        is_win = opt.id == matrix.winner_id
        row_bg = COLOR_WINNER_BG if is_win else (COLOR_ZEBRA if idx % 2 == 1 else COLOR_WHITE)
        fill = PatternFill(start_color=row_bg, fill_type="solid")

        # Name
        c_name = ws.cell(row=curr_r, column=1, value=opt.name + (" 🏆" if is_win else ""))
        c_name.font = Font(name=FONT_FAMILY, size=10, bold=is_win, color="0F172A")
        c_name.border = THIN_BORDER
        c_name.fill = fill

        # Badge
        c_badge = ws.cell(row=curr_r, column=2, value=opt.badge or "-")
        c_badge.font = Font(
            name=FONT_FAMILY, size=9.5, bold=is_win, color=COLOR_PRIMARY if is_win else "475569"
        )
        c_badge.alignment = Alignment(horizontal="center")
        c_badge.border = THIN_BORDER
        c_badge.fill = fill

        # Price
        c_price = ws.cell(row=curr_r, column=3, value=opt.price_label)
        c_price.font = Font(name=FONT_FAMILY, size=10, bold=True, color="0F172A")
        c_price.alignment = Alignment(horizontal="right")
        c_price.border = THIN_BORDER
        c_price.fill = fill

        # Rating
        c_rat = ws.cell(row=curr_r, column=4, value=opt.rating)
        c_rat.font = Font(name=FONT_FAMILY, size=10, color="0F172A")
        c_rat.alignment = Alignment(horizontal="center")
        c_rat.number_format = "0.0"
        c_rat.border = THIN_BORDER
        c_rat.fill = fill

        # Criteria scores
        for crit_idx, crit in enumerate(matrix.criteria):
            col_pos = 5 + crit_idx
            val = opt.scores.get(crit.key, 5.0)
            c_val = ws.cell(row=curr_r, column=col_pos, value=val)
            c_val.font = Font(name=FONT_FAMILY, size=10, color="0F172A")
            c_val.alignment = Alignment(horizontal="right")
            c_val.number_format = "0.0"
            c_val.border = THIN_BORDER
            c_val.fill = fill

        # Weighted total formula (normalized by total_weight when non-unit):
        score_parts = []
        for crit_idx, crit in enumerate(matrix.criteria):
            col_letter = get_column_letter(5 + crit_idx)
            score_parts.append(f"{col_letter}{curr_r}*{crit.weight}")
        weighted_sum_expr = "+".join(score_parts) if score_parts else "0"
        total_weight = sum(c.weight for c in matrix.criteria)
        if total_weight > 0:
            norm_weight = round(total_weight, 4)
            if abs(norm_weight - 1.0) < 1e-6:
                formula_total = f"={weighted_sum_expr}"
            else:
                formula_total = f"=({weighted_sum_expr})/{norm_weight}"
        else:
            formula_total = f"={weighted_sum_expr}"

        c_tot = ws.cell(row=curr_r, column=len(headers), value=formula_total)
        c_tot.font = Font(
            name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_ACCENT if is_win else "0F172A"
        )
        c_tot.alignment = Alignment(horizontal="right")
        c_tot.number_format = "0.00"
        c_tot.border = THIN_BORDER
        c_tot.fill = fill
        ws.row_dimensions[curr_r].height = 22

    # 4. Summary Verdict Section below table
    v_row = data_start + len(matrix.options) + 2
    ws.merge_cells(f"A{v_row}:{end_col_letter}{v_row}")
    ws[f"A{v_row}"] = "🏆 ВЕРДИКТ И РЕКОМЕНДАЦИЯ АГЕНТА KNOWLY"
    ws[f"A{v_row}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_ACCENT)

    v_text_row = v_row + 1
    ws.merge_cells(f"A{v_text_row}:{end_col_letter}{v_text_row}")
    ws[f"A{v_text_row}"] = matrix.verdict
    ws[f"A{v_text_row}"].font = Font(name=FONT_FAMILY, size=10, color="1E293B")
    ws[f"A{v_text_row}"].alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[v_text_row].height = 36

    # Auto-adjust column widths
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col_letter].width = max(14, min(max_len + 3, 40))

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()

    if output_path:
        with open(output_path, "wb") as f:
            f.write(data)

    return data


class LLMCriterionSchema(BaseModel):
    key: str
    label: str
    weight: float = 0.25
    unit: str = ""
    higher_is_better: bool = True


class LLMOptionSchema(BaseModel):
    id: str
    name: str
    price_val: float = 0.0
    price_label: str = "По запросу"
    rating: float = 4.5
    scores: dict[str, float] = PydanticField(default_factory=dict)
    pros: list[str] = PydanticField(default_factory=list)
    cons: list[str] = PydanticField(default_factory=list)
    badge: str = ""


class LLMSmartChoiceSchema(BaseModel):
    title: str
    category: str = "general"
    criteria: list[LLMCriterionSchema] = PydanticField(default_factory=list)
    options: list[LLMOptionSchema] = PydanticField(default_factory=list)
    verdict: str = ""
    winner_id: str = ""


def _has_llm_api_keys() -> bool:
    return bool(
        os.getenv("GEMINI_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or os.getenv("CEREBRAS_API_KEY")
        or os.getenv("OPENROUTER_API_KEY")
        or os.getenv("KNOWLY_OLLAMA_FALLBACK") == "1"
    )


def _is_llm_enabled() -> bool:
    return os.getenv("KNOWLY_OFFLINE") != "1" and _has_llm_api_keys()


def _run_llm_sync_safe(coro: Any, timeout: float = 6.0) -> Any:
    if not _is_llm_enabled():
        if asyncio.iscoroutine(coro):
            coro.close()
        return None

    async def _with_timeout() -> Any:
        return await asyncio.wait_for(coro, timeout=timeout)

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(asyncio.run, _with_timeout())
                return future.result(timeout=timeout + 1.0)
        return asyncio.run(_with_timeout())
    except Exception as exc:
        if asyncio.iscoroutine(coro):
            try:
                coro.close()
            except Exception:
                pass
        _log.debug("MCDA LLM call skipped/failed: %s", exc)
        return None


def generate_llm_choice_matrix(query: str, category: str = "auto") -> SmartChoiceMatrix | None:
    """Generates a tailored 4-criterion, 3-option MCDA matrix via FreeAIRouter.chat_structured."""
    if not _is_llm_enabled():
        return None

    from app.ai_router import FreeAIRouter

    prompt = (
        f"Запрос пользователя: «{query}» (категория: {category}).\n\n"
        "Построй многокритериальную матрицу сравнения (MCDA):\n"
        "- Ровно 4 релевантных критерия (criteria) с весами (weight), сумма весов = 1.0.\n"
        "- Ровно 3 реалистичных варианта (options) с id ('opt_1', 'opt_2', 'opt_3'), "
        "релевантной стоимостью и валютой (price_val, price_label), рейтингом 0..5, "
        "оценками 0..10 по каждому ключу критерия (scores), плюсами (pros), минусами (cons) и бейджем (badge).\n"
        "- Чёткий итоговый вердикт (verdict) и winner_id."
    )

    res = _run_llm_sync_safe(
        FreeAIRouter().chat_structured(
            LLMSmartChoiceSchema,
            prompt=prompt,
            system_prompt="Ты эксперт по принятию решений Knowly. Строй точные, предметные матрицы сравнения.",
            role="reasoning_code",
        ),
        timeout=6.0,
    )
    if res is None or not res.criteria or not res.options:
        return None

    raw_weights = [max(0.01, float(c.weight)) for c in res.criteria]
    total_w = sum(raw_weights) or 1.0
    criteria = [
        Criterion(
            key=c.key.strip() or f"crit_{idx}",
            label=c.label.strip() or f"Критерий {idx}",
            weight=round(w / total_w, 4),
            unit=c.unit,
            higher_is_better=c.higher_is_better,
        )
        for idx, (c, w) in enumerate(zip(res.criteria, raw_weights, strict=False), start=1)
    ]

    options: list[OptionItem] = []
    for idx, opt in enumerate(res.options, start=1):
        opt_id = opt.id.strip() or f"opt_{idx}"
        cleaned_scores = {
            crit.key: round(max(0.0, min(10.0, float(opt.scores.get(crit.key, 7.0)))), 2)
            for crit in criteria
        }
        options.append(
            OptionItem(
                id=opt_id,
                name=opt.name.strip() or f"Вариант {idx}",
                price_val=float(opt.price_val or 0.0),
                price_label=opt.price_label.strip() or "По запросу",
                rating=round(max(0.0, min(5.0, float(opt.rating or 4.5))), 1),
                scores=cleaned_scores,
                pros=list(opt.pros),
                cons=list(opt.cons),
                badge=opt.badge.strip(),
            )
        )

    eff_cat = res.category.strip().lower() if res.category else category
    if eff_cat in ("auto", ""):
        eff_cat = "general"

    matrix = SmartChoiceMatrix(
        matrix_id=str(uuid4())[:8],
        title=res.title.strip() or f"Сравнение: {query[:80]}",
        category=eff_cat,
        criteria=criteria,
        options=options,
        verdict=res.verdict.strip(),
        winner_id=res.winner_id.strip(),
    )
    valid_ids = {o.id for o in options}
    if matrix.winner_id not in valid_ids:
        best = max(options, key=matrix.calculate_total_score)
        matrix.winner_id = best.id
    if not matrix.verdict:
        winner = next(o for o in options if o.id == matrix.winner_id)
        matrix.verdict = f"По взвешенной оценке лидирует **{winner.name}**."
    return matrix


def _extract_named_options(query: str) -> list[str]:
    """Extracts explicitly named candidate options from a comparison query."""
    clean = re.sub(
        r"^(?:(?:а|и|пожалуйста)\s+)*(?:можешь\s+(?:ли\s+)?)?"
        r"(?:сравни(?:те)?|сравнить|подбери(?:те)?|помоги(?:те)?\s+выбрать|"
        r"что\s+лучше(?:\s+выбрать)?|выбери(?:те)?|матрица\s+сравнения|сравнение)\s*[:\-—]?\s*",
        "",
        query.strip(),
        flags=re.IGNORECASE,
    ).strip(" .?!;:")

    if ":" in clean:
        after_colon = clean.split(":", 1)[1].strip()
        if any(sep in after_colon.lower() for sep in (",", " и ", " или ", " vs ", "/")):
            clean = after_colon

    parts = re.split(
        r"\s*(?:,|;|\bvs\.?\b|\bпротив\b|/|\s+и\s+|\s+или\s+)\s*",
        clean,
        flags=re.IGNORECASE,
    )
    options: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        item = re.sub(r"\s+(?:для|по|на|в|с)\s+.*$", "", raw, flags=re.IGNORECASE).strip(
            " .,:;!?«»\"'()[]"
        )
        item = re.sub(
            r"^(?:варианты|языки|фреймворки|университеты|вузы|провайдеры|курсы)\s+(?:по\s+)?",
            "",
            item,
            flags=re.IGNORECASE,
        ).strip()
        if len(item) >= 2 and item.lower() not in seen:
            seen.add(item.lower())
            options.append(item)
    return options[:5]


def generate_general_comparison(
    query: str, user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Builds a topic-neutral offline comparison matrix from options named in the query."""
    named = _extract_named_options(query)
    clean_topic = re.sub(
        r"^(?:сравни(?:те)?|подбери(?:те)?|помоги\s+выбрать|что\s+лучше(?:\s+выбрать)?)\s*[:\-—]?\s*",
        "",
        query.strip(),
        flags=re.IGNORECASE,
    ).strip(" .?!;:")

    if len(named) >= 2:
        option_names = named
        title = f"Сравнение: {' vs '.join(option_names[:4])}"
    else:
        label = clean_topic or "Варианты"
        option_names = [
            f"Базовый вариант ({label})",
            f"Сбалансированный вариант ({label})",
            f"Продвинутый вариант ({label})",
        ]
        title = f"Сравнение вариантов ({label})"

    criteria = [
        Criterion(key="capability", label="Функциональность", weight=0.30),
        Criterion(key="usability", label="Удобство и порог входа", weight=0.25),
        Criterion(key="efficiency", label="Эффективность / Затраты", weight=0.25),
        Criterion(key="ecosystem", label="Экосистема и поддержка", weight=0.20),
    ]

    score_profiles = [
        {"capability": 9.1, "usability": 9.0, "efficiency": 8.8, "ecosystem": 8.7},
        {"capability": 8.9, "usability": 8.0, "efficiency": 8.2, "ecosystem": 9.0},
        {"capability": 8.0, "usability": 8.8, "efficiency": 8.6, "ecosystem": 8.1},
        {"capability": 7.8, "usability": 8.2, "efficiency": 8.4, "ecosystem": 7.9},
        {"capability": 7.6, "usability": 8.0, "efficiency": 8.1, "ecosystem": 7.7},
    ]
    badges = ["Лидер баланса", "Зрелая экосистема", "Лёгкий старт", "Альтернатива", "Нишевый"]
    ratings = [4.8, 4.6, 4.4, 4.2, 4.1]

    options: list[OptionItem] = []
    for idx, name in enumerate(option_names):
        profile = score_profiles[idx % len(score_profiles)]
        options.append(
            OptionItem(
                id=f"opt_{idx + 1}",
                name=name,
                price_val=0.0,
                price_label="По условиям",
                rating=ratings[idx % len(ratings)],
                scores=dict(profile),
                pros=[
                    f"Сильные показатели по ключевым критериям для «{name}»",
                    "Гибкость применения под учебные и проектные задачи",
                ],
                cons=[f"Требует оценки под конкретные требования ({name})"],
                badge=badges[idx % len(badges)],
            )
        )

    matrix = SmartChoiceMatrix(
        matrix_id=str(uuid4())[:8],
        title=title,
        category="general",
        criteria=criteria,
        options=options,
        verdict="",
        winner_id="",
    )
    winner = max(options, key=matrix.calculate_total_score)
    matrix.winner_id = winner.id
    matrix.verdict = (
        f"По совокупности критериев лидирует **{winner.name}** "
        f"(итоговый балл {matrix.calculate_total_score(winner):.2f}/10)."
    )
    save_matrix(matrix, user_id=user_id, connection=connection)
    return matrix


def generate_smart_choice_matrix(
    query: str, category: str = "auto", user_id: str = "", connection=None
) -> SmartChoiceMatrix:
    """Master factory routing a user query to the appropriate structured comparison matrix."""
    low = query.lower()

    if category == "hotel" or any(
        w in low for w in ("отел", "гостиниц", "жиль", "хостел", "апарт", "где остановить")
    ):
        return generate_hotel_comparison(query, user_id=user_id, connection=connection)
    elif category == "transport" or any(
        w in low for w in ("билет", "поезд", "самолет", "самолёт", "рейс", "доехать", "добраться")
    ):
        return generate_transport_comparison(query, user_id=user_id, connection=connection)
    elif category == "coworking" or any(
        w in low
        for w in ("коворкинг", "кафе для", "библиотек", "позаниматься где", "место для учебы")
    ):
        return generate_coworking_comparison(query, user_id=user_id, connection=connection)
    elif category == "device" or any(
        w in low for w in ("ноутбук", "лэптоп", "планшет", "макбук", "техник", "компьютер")
    ):
        return generate_device_comparison(query, user_id=user_id, connection=connection)
    else:
        llm_matrix = generate_llm_choice_matrix(query, category="general")
        if llm_matrix is not None:
            save_matrix(llm_matrix, user_id=user_id, connection=connection)
            return llm_matrix
        return generate_general_comparison(query, user_id=user_id, connection=connection)


def format_comparison_telegram_response(matrix: SmartChoiceMatrix) -> tuple[str, dict]:
    """Builds Telegram markdown message and interactive inline markup for decision matrix."""
    text = matrix.to_markdown()

    # Callback buttons for action
    mat_id = matrix.matrix_id
    markup = inline(
        [
            button("📈 Экспорт в Excel (.xlsx)", f"tr:xlsx:{mat_id}"),
            button("📅 Запланировать поездку", f"tr:plan:{mat_id}"),
        ]
    )

    return text, markup


def handle_travel_callback(c, user: str, action: str):
    """Processes interactive callbacks from SmartChoice comparison matrices.

    Actions:
      - tr:xlsx:{mat_id}: Exports matrix to publication-grade Excel (.xlsx) workbook.
      - tr:plan:{mat_id}: Converts the winning option into a planned study/travel task.
    """
    if not action.startswith("tr:"):
        return None

    parts = action.split(":")
    if len(parts) < 3:
        return None

    cmd, mat_id = parts[1], parts[2]
    mat = get_saved_matrix(c, mat_id, user_id=user)
    if not mat:
        return (
            "⚠️ Матрица сравнения не найдена или устарела. Запросите сравнение заново.",
            inline([button("📋 Мои задачи", "tasks")]),
        )

    if cmd == "xlsx":
        from app.telegram_format_actions import FormatScreen

        doc_id = str(uuid4())
        doc_name = f"Матрица сравнения: {mat.title}"
        c.execute(
            "INSERT INTO documents (id, user_id, name, kind, preview, text) VALUES (?, ?, ?, ?, ?, ?)",
            (
                doc_id,
                user,
                doc_name,
                "notes",
                json.dumps(
                    {
                        "title": mat.title,
                        "summary": mat.verdict,
                        "subject": "Анализ",
                        "matrix_id": mat.matrix_id,
                    }
                ),
                mat.to_markdown(),
            ),
        )
        text = (
            f"📈 **Таблица Excel (.xlsx) по матрице «{mat.title}»**\n\n"
            "Формирую файл с взвешенными формулами, академической разметкой и вердиктом...\n"
            "Файл формируется в фоновом режиме и сейчас будет отправлен!"
        )
        markup = inline(
            [
                button("📋 Мои задачи", "tasks"),
                button("📎 Документы", "documents"),
            ]
        )
        return FormatScreen(text, markup, document_export={"doc_id": doc_id, "format": "xlsx"})

    if cmd == "plan":
        from app.models import Task
        from app.service import add_task

        opt = next((o for o in mat.options if o.id == mat.winner_id), mat.options[0])
        now_dt = datetime.now(timezone.utc)
        deadline_dt = now_dt + timedelta(days=2)
        task_obj = Task(
            title=f"Организация: {opt.name} ({opt.badge or mat.category})",
            duration_minutes=45,
            deadline=deadline_dt.isoformat(),
            subject="Поездки",
            exam_weight=0.0,
        )
        task_id = add_task(c, user, task_obj)
        text = (
            f"✅ **Задача успешно запланирована!**\n\n"
            f"📌 «{task_obj.title}»\n"
            f"💰 Стоимость: **{opt.price_label}**\n"
            f"⭐️ Рейтинг: {opt.rating:.1f}\n"
            f"⏱ Время на оформление: 45 мин\n\n"
            "Knowly напомнит вовремя, чтобы всё успеть оформить без спешки 🚀"
        )
        markup = inline(
            [
                button("✅ Завершить", f"tc:{task_id}"),
                button("📋 Мои задачи", "tasks"),
            ]
        )
        return (text, markup)

    return None
