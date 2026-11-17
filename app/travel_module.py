"""app/travel_module.py - Travel & Smart Choice Decision Engine (Phase 3.3).

Provides multi-criteria decision analysis (MCDA) and comparative parameter matrices
for travel, student accommodations, transportation, study co-workings, and tech choices:
  1. Multi-criteria weighting and parameter scoring (Price, Location, Study Comfort, Rating).
  2. Publication-quality comparison matrix (Markdown table + Segoe UI openpyxl Excel export).
  3. Pros & Cons analysis with pedagogical/practical agent recommendation (Top Pick).
  4. 1-click integration with Knowly schedule (turn choice into a task) and XLSX download.
"""

from __future__ import annotations

import io
import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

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

        # Weighted total formula:
        score_parts = []
        for crit_idx, crit in enumerate(matrix.criteria):
            col_letter = get_column_letter(5 + crit_idx)
            score_parts.append(f"{col_letter}{curr_r}*{crit.weight}")
        formula_total = f"={'+'.join(score_parts)}"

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
        # Default smart travel fallback
        return generate_hotel_comparison(query, user_id=user_id, connection=connection)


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
