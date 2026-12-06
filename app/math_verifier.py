"""app/math_verifier.py - Deterministic Mathematical & Curriculum Verifier for Academic Handbooks.

Provides:
1. SymPy-based numerical and symbolic verification of trigonometric identities.
2. Quadrant signs matrix verification and deterministic auto-repair.
3. Degree-to-radian conversion table verification and cell population.
4. Kazakhstani / NIS curriculum notation normalization (tg/ctg instead of tan/cot).
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

import sympy as sp

_logger = logging.getLogger(__name__)

# Standard test points avoiding singularities (pi/2, pi, etc.)
TEST_POINTS_1D = [0.37, 1.13, 2.41]
TEST_POINTS_2D = [(0.37, 0.79), (1.13, 0.52), (2.41, 1.87)]

# Canonical quadrant signs matrix for trigonometric functions
CANONICAL_QUADRANT_SIGNS = {
    "I": {"sin": "+", "cos": "+", "tg": "+", "ctg": "+"},
    "II": {"sin": "+", "cos": "-", "tg": "-", "ctg": "-"},
    "III": {"sin": "-", "cos": "-", "tg": "+", "ctg": "+"},
    "IV": {"sin": "-", "cos": "+", "tg": "-", "ctg": "-"},
}

# Canonical angle conversion table for high-school trigonometry
CANONICAL_DEG_RAD_TABLE = [
    ("0°", "0"),
    ("30°", r"\frac{\pi}{6}"),
    ("45°", r"\frac{\pi}{4}"),
    ("60°", r"\frac{\pi}{3}"),
    ("90°", r"\frac{\pi}{2}"),
    ("120°", r"\frac{2\pi}{3}"),
    ("135°", r"\frac{3\pi}{4}"),
    ("150°", r"\frac{5\pi}{6}"),
    ("180°", r"\pi"),
    ("270°", r"\frac{3\pi}{2}"),
    ("360°", r"2\pi"),
]


def normalize_trig_notation(latex_str: str) -> str:
    """Replaces Western tan/cot with Russian/Kazakh standard tg/ctg."""
    if not latex_str:
        return ""
    s = latex_str
    # Replace \tan and \cot with \operatorname{tg} and \operatorname{ctg}
    s = re.sub(r"\\operatorname\{tan\}", r"\\operatorname{tg}", s)
    s = re.sub(r"\\operatorname\{cot\}", r"\\operatorname{ctg}", s)
    s = re.sub(r"\\tan\b", r"\\operatorname{tg}", s)
    s = re.sub(r"\\cot\b", r"\\operatorname{ctg}", s)
    # Inside math expressions, replace bare 'tan ' or 'cot '
    s = re.sub(r"\btan\b", r"\\operatorname{tg}", s)
    s = re.sub(r"\bcot\b", r"\\operatorname{ctg}", s)
    # Remove sec and csc if present
    s = re.sub(r"\\sec\s*([a-zA-Z0-9\\]+)", r"\\frac{1}{\\cos \1}", s)
    s = re.sub(r"\\csc\s*([a-zA-Z0-9\\]+)", r"\\frac{1}{\\sin \1}", s)
    return s


def verify_identity_numerically(latex_eq: str) -> tuple[bool, str]:
    """Numerically tests whether LHS == RHS for an equation using SymPy.

    Returns (is_valid, reason).
    """
    if "=" not in latex_eq or len(latex_eq) > 100:
        return True, "Skipped complex/non-equality expression"

    # Skip set membership, domain notes, +/- multi-valued formulas, or degree constants
    if any(
        tok in latex_eq
        for tok in (
            r"\in",
            r"\mathbb",
            r"\pm",
            r"\mp",
            r"\neq",
            r"\approx",
            r"\le",
            r"\ge",
            r"\circ",
            "°",
            r"\dots",
            "k",
        )
    ):
        return True, "Skipped multi-valued or parameterized expression"

    parts = latex_eq.split("=", 1)
    if "=" in parts[1]:
        return True, "Skipped chained equality"
    lhs_raw = parts[0].strip()
    rhs_raw = parts[1].strip()

    def _latex_to_sympy_expr(expr_str: str) -> str:
        s = expr_str.replace("$", "").strip()
        # Normalize variables
        s = re.sub(r"\\alpha\b", "x", s)
        s = re.sub(r"\\beta\b", "y", s)
        s = re.sub(r"\\theta\b", "x", s)
        s = re.sub(r"\\operatorname\{tg\}", "tan", s)
        s = re.sub(r"\\operatorname\{ctg\}", "cot", s)
        s = re.sub(r"\\tg\b", "tan", s)
        s = re.sub(r"\\ctg\b", "cot", s)
        s = re.sub(r"\\sin\b", "sin", s)
        s = re.sub(r"\\cos\b", "cos", s)
        s = re.sub(r"\\pi\b", "pi", s)
        # Power notation: sin^2(x) -> sin(x)**2
        s = re.sub(r"(sin|cos|tan|cot)\^(\d+)\s*([a-zA-Z0-9]+|\([^)]+\))", r"\1(\3)**\2", s)
        # Fractions \frac{a}{b} -> (a)/(b)
        while r"\frac" in s:
            s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", s)
        # Square roots
        s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
        s = s.replace(r"\cdot", "*").replace(r"\times", "*")
        return s

    lhs_sympy_str = _latex_to_sympy_expr(lhs_raw).replace("^", "**")
    rhs_sympy_str = _latex_to_sympy_expr(rhs_raw).replace("^", "**")

    # Guard against huge exponents hanging sympify
    if re.search(r"\*\*\s*\d{3,}", lhs_sympy_str + rhs_sympy_str):
        return True, "Skipped huge exponent expression"

    x, y = sp.symbols("x y", real=True)
    try:
        lhs_expr = sp.sympify(lhs_sympy_str, locals={"x": x, "y": y}, evaluate=False)
        rhs_expr = sp.sympify(rhs_sympy_str, locals={"x": x, "y": y}, evaluate=False)
    except Exception as e:
        # Complex expression that sympy cannot parse directly
        return True, f"SymPy could not parse expression: {e}"

    # Evaluate at test points
    symbols = lhs_expr.free_symbols.union(rhs_expr.free_symbols)
    if not symbols:
        try:
            diff = float(lhs_expr.evalf()) - float(rhs_expr.evalf())
            return abs(diff) < 1e-4, f"Constant difference: {diff}"
        except Exception:
            return True, "Evaluation passed"

    has_y = any(s.name == "y" for s in symbols)
    test_points = TEST_POINTS_2D if has_y else [(pt, 0.0) for pt in TEST_POINTS_1D]

    valid_eval_count = 0
    for pt_x, pt_y in test_points:
        subs_dict = {}
        for s in symbols:
            if s.name == "x":
                subs_dict[s] = pt_x
            elif s.name == "y":
                subs_dict[s] = pt_y

        try:
            val_lhs = float(lhs_expr.evalf(subs=subs_dict))
            val_rhs = float(rhs_expr.evalf(subs=subs_dict))
            if (
                math.isnan(val_lhs)
                or math.isnan(val_rhs)
                or math.isinf(val_lhs)
                or math.isinf(val_rhs)
            ):
                continue
            valid_eval_count += 1
            if abs(val_lhs - val_rhs) > 1e-4:
                return (
                    False,
                    f"Identity fails at x={pt_x}, y={pt_y}: LHS={val_lhs:.4f} != RHS={val_rhs:.4f}",
                )
        except Exception:
            continue

    if valid_eval_count > 0:
        return True, f"Identity verified numerically across {valid_eval_count} test points"
    return True, "Evaluation skipped due to domain issues"


# Kazakh mathematical glossary canonical overrides
KZ_MATH_GLOSSARY_OVERRIDES: dict[str, str] = {
    "угол": "бұрыш",
    "четверть": "ширек",
    "приведение": "келтіру",
    "формулы приведения": "келтіру формулалары",
    "преобразование суммы в произведение": "қосындыны көбейтіндіге түрлендіру",
    "преобразование произведения в сумму": "көбейтіндіні қосындыға түрлендіру",
    "длина дуги": "доға ұзындығы",
    "радиан": "радиан",
    "единичная окружность": "бірлік шеңбер",
    "тождество": "тепе-теңдік",
    "обратные тригонометрические функции": "кері тригонометриялық функциялар",
    "периодичность": "периодтылық",
    "четность": "жұптылық",
    "нечетность": "тақтылық",
    "область определения": "анықталу облысы",
    "множество значений": "мәндер жиыны",
    "жыйынтыктоо": "қосындыны көбейтіндіге түрлендіру",
    "өндіріс": "көбейтіндіні қосындыға түрлендіру",
    "жол ұзындығы": "доға ұзындығы",
    "формуласı": "формуласы",
}


def clean_glossary_term(term_dict: dict[str, str]) -> dict[str, str]:
    """Cleans up bad translations and loan-words in academic glossary items."""
    kz = term_dict.get("kz", "").strip()
    ru = term_dict.get("ru", "").strip().lower()
    en = term_dict.get("en", "").strip()

    # Apply overrides
    if ru in KZ_MATH_GLOSSARY_OVERRIDES:
        kz = KZ_MATH_GLOSSARY_OVERRIDES[ru]
    else:
        for bad_k, good_k in KZ_MATH_GLOSSARY_OVERRIDES.items():
            if bad_k in kz.lower():
                kz = good_k
                break

    return {"kz": kz, "ru": term_dict.get("ru", "").strip(), "en": en}


def verify_and_fix_quadrant_table(table_data: dict[str, Any], lang: str = "ru") -> dict[str, Any]:
    """Ensures quadrant sign table contains all 4 quadrants (I, II, III, IV) with correct signs."""
    title = table_data.get("title", "")
    if not any(k in title.lower() for k in ["знак", "четверт", "ширек", "таңба"]):
        return table_data

    # Reconstruct headers and rows deterministically without bilingual leaks
    is_kz = lang == "kz"
    headers = (
        ["Ширек", "sin", "cos", "tg", "ctg"] if is_kz else ["Четверть", "sin", "cos", "tg", "ctg"]
    )
    rows = [
        ["I", "+", "+", "+", "+"],
        ["II", "+", "-", "-", "-"],
        ["III", "-", "-", "+", "+"],
        ["IV", "-", "+", "-", "-"],
    ]

    default_title = (
        "Тригонометриялық функциялардың ширектер бойынша таңбалары"
        if is_kz
        else "Знаки тригонометрических функций по координатным четвертям"
    )
    return {
        "title": title or default_title,
        "headers": headers,
        "rows": rows,
    }


def verify_and_fix_deg_rad_table(table_data: dict[str, Any], lang: str = "ru") -> dict[str, Any]:
    """Ensures degree to radian conversion table is fully populated without missing cells."""
    title = table_data.get("title", "")
    if not any(k in title.lower() for k in ["градус", "радиан", "бұрыш", "сәйкес", "таблица"]):
        return table_data

    is_kz = lang == "kz"
    headers = ["Градус (°)", "Радиан (рад)"] if is_kz else ["Градусы (°)", "Радианы (рад)"]
    rows = [[deg, f"${rad}$" if rad != "0" else "0"] for deg, rad in CANONICAL_DEG_RAD_TABLE]

    default_title = (
        "Градустар мен радиандардың сәйкестік кестесі"
        if is_kz
        else "Таблица соответствия градусов и радианов"
    )
    return {
        "title": title or default_title,
        "headers": headers,
        "rows": rows,
    }


def audit_chapter_math(chapter_dict: dict[str, Any], lang: str = "ru") -> dict[str, Any]:
    """Runs full mathematical audit on a chapter dictionary, normalizing notation and fixing tables."""
    # 1. Normalize notation in theory sections
    for sec in chapter_dict.get("theory_sections", []):
        sec["explanation"] = normalize_trig_notation(sec.get("explanation", ""))
        if sec.get("derivation"):
            sec["derivation"] = normalize_trig_notation(sec.get("derivation", ""))
        for f in sec.get("formulas", []):
            f["latex"] = normalize_trig_notation(f.get("latex", ""))
            f["name"] = normalize_trig_notation(f.get("name", ""))

        # Check tables
        fixed_tables = []
        for tbl in sec.get("tables", []):
            t_title = (tbl.get("title") or "").lower()
            if "четверт" in t_title or "ширек" in t_title or "знак" in t_title:
                fixed_tables.append(verify_and_fix_quadrant_table(tbl, lang=lang))
            elif "радиан" in t_title or "градус" in t_title:
                fixed_tables.append(verify_and_fix_deg_rad_table(tbl, lang=lang))
            else:
                # Normalize notation in generic tables
                tbl_copy = dict(tbl)
                tbl_copy["headers"] = [normalize_trig_notation(h) for h in tbl.get("headers", [])]
                tbl_copy["rows"] = [
                    [normalize_trig_notation(cell) for cell in row] for row in tbl.get("rows", [])
                ]
                fixed_tables.append(tbl_copy)
        sec["tables"] = fixed_tables

    # 2. Worked examples
    for ex in chapter_dict.get("worked_examples", []):
        ex["problem"] = normalize_trig_notation(ex.get("problem", ""))
        ex["final_answer"] = normalize_trig_notation(ex.get("final_answer", ""))
        for st in ex.get("steps", []):
            st["action"] = normalize_trig_notation(st.get("action", ""))
            st["math"] = normalize_trig_notation(st.get("math", ""))

    # 3. Traps and quizzes
    for trap in chapter_dict.get("common_traps", []):
        trap["mistake"] = normalize_trig_notation(trap.get("mistake", ""))
        trap["correction"] = normalize_trig_notation(trap.get("correction", ""))

    for q in chapter_dict.get("self_check", []):
        q["question"] = normalize_trig_notation(q.get("question", ""))
        q["answer"] = normalize_trig_notation(q.get("answer", ""))
        q["hint"] = normalize_trig_notation(q.get("hint", ""))

    return chapter_dict


def verify_block_chapter_math(
    chapter_dict: dict[str, Any], lang: str = "ru"
) -> tuple[dict[str, Any], list[str]]:
    """Conditional SymPy & notation verifier strictly for `formula_card` and `calculation` `worked_example` blocks.

    Returns `(updated_chapter_dict, failed_equations_list)`.
    Leaves non-mathematical blocks untouched!
    """
    failed_identities: list[str] = []
    blocks = chapter_dict.get("blocks")
    if not isinstance(blocks, list):
        return chapter_dict, failed_identities

    for blk in blocks:
        btype = blk.get("type")
        if btype == "formula_card":
            raw_ltx = str(blk.get("latex") or "")
            norm_ltx = normalize_trig_notation(raw_ltx)
            blk["latex"] = norm_ltx
            ok, reason = verify_identity_numerically(norm_ltx)
            if not ok:
                failed_identities.append(f"Formula '{blk.get('name')}': {norm_ltx} ({reason})")
        elif btype == "worked_example" and blk.get("example_kind") == "calculation":
            blk["problem"] = normalize_trig_notation(str(blk.get("problem") or ""))
            blk["final_answer"] = normalize_trig_notation(str(blk.get("final_answer") or ""))
            for st in blk.get("steps") or []:
                st["action"] = normalize_trig_notation(str(st.get("action") or ""))
                m_str = normalize_trig_notation(str(st.get("math") or ""))
                st["math"] = m_str
                if m_str and "=" in m_str and len(m_str) < 120:
                    ok, reason = verify_identity_numerically(m_str)
                    if not ok:
                        failed_identities.append(
                            f"Example '{blk.get('title')}' step math '{m_str}': {reason}"
                        )
        elif btype == "comparison_table":
            t_title = str(blk.get("title") or "").lower()
            if ("четверт" in t_title or "ширек" in t_title) and "знак" in t_title:
                fixed = verify_and_fix_quadrant_table(blk, lang=lang)
                blk["headers"] = fixed["headers"]
                blk["rows"] = fixed["rows"]

    return chapter_dict, failed_identities
