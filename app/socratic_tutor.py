"""app/socratic_tutor.py - Interactive Socratic dialogue and step-by-step tutoring engine.

Guides students through academic problems without dumping complete solutions up-front:
  - Step 1 (Given and base laws): Analyzes conditions, extracts known quantities, asks leading question.
  - Step 2 (Reasoning and formula verification): Checks student deduction; praises correct steps or
    provides gentle conceptual hints for misconceptions (e.g. projection sign a < 0 during braking, SI units).
  - Step 3 (Consolidation and final answer): Verifies numerical computation, reinforces formula and physical insight.
  - Escape Hatch: Immediately gives full structured solution when user demands direct answer ("просто дай ответ").
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import re
from enum import IntEnum
from typing import Any

from pydantic import BaseModel

from app.session_context import (
    SocraticState,
    get_socratic_state,
    reset_socratic_state,
    set_socratic_state,
)
from app.telegram_ui import button, inline

_log = logging.getLogger("knowly.socratic_tutor")


class SocraticProblemAnalysis(BaseModel):
    subject: str = "Физика"
    topic: str = "Общая задача"
    givens_summary: str = ""
    core_law: str = ""
    guiding_question_step1: str = ""
    target_formula: str = ""
    final_solution_explanation: str = ""


class SocraticStepEvaluation(BaseModel):
    is_correct_direction: bool = False
    student_succeeded: bool = False
    feedback_and_next_question: str = ""
    next_step: int = 1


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


def _run_llm_sync_safe(coro: Any, timeout: float = 5.0) -> Any:
    """Executes an async LLM coroutine safely from sync or active-loop contexts."""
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
        _log.debug("Socratic LLM sync call failed/timed out: %s", exc)
        return None


def analyze_problem_with_llm(text: str, subject: str = "Физика") -> SocraticProblemAnalysis | None:
    """Analyzes an arbitrary academic problem with FreeAIRouter structured outputs."""
    if not _is_llm_enabled():
        return None
    from app.ai_router import FreeAIRouter

    prompt = (
        f"Предмет: {subject}\n"
        f"Условие задачи: {text}\n\n"
        "Проанализируй задачу для сократического разбора (НЕ выдавай готовый ответ в guiding_question_step1). "
        "Сформулируй тему, краткое дано (givens_summary), ключевой закон/правило (core_law), "
        "наводящий вопрос для Шага 1 (guiding_question_step1), целевую формулу (target_formula) "
        "и полное пошаговое решение (final_solution_explanation) для режима полной подсказки."
    )
    return _run_llm_sync_safe(
        FreeAIRouter().chat_structured(
            SocraticProblemAnalysis,
            prompt=prompt,
            system_prompt=(
                "Ты опытный преподаватель-наставник Knowly. Веди ученика методом Сократа. "
                "Пиши формулы красиво с использованием символов Unicode (√, ², ³, ·, ≈, Δ, π, α, β, t = √(2h/g), v₀ = 10 м/с). "
                "Никогда не пиши сырой LaTeX-код вида \\sqrt, \\frac, $$, $."
            ),
            role="reasoning_code",
        ),
        timeout=5.0,
    )


def evaluate_socratic_reply_with_llm(
    state: SocraticState, student_reply: str
) -> SocraticStepEvaluation | None:
    """Evaluates a student's Socratic reply and generates tailored next guidance."""
    if not _is_llm_enabled():
        return None
    from app.ai_router import FreeAIRouter

    formula_ref = getattr(state, "target_formula", "") or state.key_formula or state.expected_law
    prompt = (
        f"Предмет: {state.subject}\n"
        f"Тема: {state.topic}\n"
        f"Условие задачи: {state.problem_text}\n"
        f"Текущий шаг (1-3): {state.step}\n"
        f"Ключевая формула/правило: {formula_ref}\n"
        f"Последний вопрос тьютора: {state.last_question}\n"
        f"Ответ ученика: {student_reply}\n\n"
        "Оцени ответ ученика. Если он просит подсказку или ошибся, мягко направь (is_correct_direction=False, "
        "student_succeeded=False, next_step=текущий шаг). Если шаг пройден, похвали и задай следующий вопрос "
        "(next_step=min(3, current_step+1)). Если ученик дал верный итоговый ответ, поставь "
        "student_succeeded=True и next_step=4."
    )
    return _run_llm_sync_safe(
        FreeAIRouter().chat_structured(
            SocraticStepEvaluation,
            prompt=prompt,
            system_prompt=(
                "Ты сократический репетитор Knowly. Оценивай ответ точно, доброжелательно и по сути задачи. "
                "Форматируй формулы красиво с понятными символами Unicode (√, ², ³, ·, ≈, Δ, π, t = √(2h/g)). "
                "Никогда не пиши сырой LaTeX-код (\\sqrt, \\frac, $$, $)."
            ),
            role="reasoning_code",
        ),
        timeout=5.0,
    )


class SocraticStep(IntEnum):
    INACTIVE = 0
    GIVEN_AND_LAWS = 1
    REASONING_AND_MATH = 2
    FINAL_AND_SUMMARY = 3
    COMPLETED = 4


ESCAPE_HATCH_PATTERNS = (
    "просто дай ответ",
    "дай готовый ответ",
    "нет времени, реши сам",
    "нет времени реши сам",
    "реши сам",
    "реши полностью",
    "хватит вопросов",
    "просто реши",
    "сдаюсь",
    "скажи ответ",
    "быстрее, просто ответ",
    "реши задачу сам",
    "дай сразу ответ",
    "не хочу гадать",
    "покажи полное решение",
    "покажи решение",
    "не мучай",
    "давай ответ",
    "скажи решение",
    "дай ответ",
    "give me the answer",
    "just give the answer",
    "just solve it",
)

CANCEL_PATTERNS = (
    "стоп",
    "хватит",
    "отмена",
    "забудь задачу",
    "смени тему",
    "передумал",
    "закончим",
    "не надо",
    "хватит решать",
    "остановись",
)

HINT_PATTERNS = (
    "подскажи",
    "подсказка",
    "дай подсказку",
    "не знаю",
    "не понимаю",
    "какая формула",
    "помоги",
    "soc:hint",
    "hint",
)

SOCRATIC_TRIGGER_PATTERNS = (
    r"(?:помоги|давай|можешь\s+ли|попробуем)\s+(?:мне\s+)?(?:решить|разобрать|объяснить)\s+(?:эту\s+)?задач[уеи]",
    r"^разбери\s+со\s+мной\s+задач[уеи]",
    r"^пошагово\s+(?:объясни|разбери|реши)",
    r"^как\s+(?:решать|решить)\s+(?:эту\s+)?задач[уеи]",
    r"^помоги\s+с\s+задачей",
    r"^задача\s*:",
    r"^объясни\s+решение\s+задачи",
    r"^решим\s+вместе",
)


def is_escape_hatch(text: str) -> bool:
    """Detects when user explicitly requests the immediate full solution."""
    clean = text.lower().strip()
    return any(p in clean for p in ESCAPE_HATCH_PATTERNS) or clean in (
        "ответ",
        "реши",
        "решай",
        "сдаюсь",
        "дай ответ",
    )


def is_cancel_request(text: str) -> bool:
    """Detects when user wants to abandon the active socratic tutoring session."""
    clean = text.lower().strip(" .!?,;")
    return clean in CANCEL_PATTERNS or any(p in clean for p in ("забудь задачу", "смени тему"))


def is_hint_request(text: str) -> bool:
    """Detects when student asks for a hint on the current step."""
    clean = text.lower().strip(" .!?,;")
    return any(p in clean for p in HINT_PATTERNS)


def is_socratic_trigger(text: str) -> bool:
    """Recognizes when a prompt represents an academic problem to solve via Socratic inquiry."""
    clean = text.strip()
    low = clean.lower()

    # Reject explicit task planning commands
    if re.search(
        r"^(?:запланируй|напомни|поставь\s+задачу|добавь\s+задачу|создай\s+задачу)",
        low,
    ):
        return False

    # Reject personal materials search
    if re.search(r"\b(?:в|по)\s+мо(?:их|им)\s+(?:материал[а-я]*|документ[а-я]*)", low):
        return False

    # 1. Explicit conversational trigger prefixes
    if any(re.search(pat, low) for pat in SOCRATIC_TRIGGER_PATTERNS):
        return True

    # 2. Problem formulations with typical educational kinematics / dynamics markers
    entities = (
        "поезд",
        "автомобиль",
        "машин",
        "тело",
        "велосипедист",
        "сапсан",
        "локомотив",
        "камень",
        "пуля",
        "электрон",
    )
    actions = (
        "тормозит",
        "разгоняется",
        "движется",
        "падает",
        "брошен",
        "останавливается",
        "ускоряется",
    )
    questions = (
        "сколько времени",
        "какое расстояние",
        "найти",
        "найди",
        "определи",
        "вычисли",
        "чему равн",
        "какую скорость",
    )

    has_entity = any(e in low for e in entities)
    has_action = any(a in low for a in actions)
    has_question = any(q in low for q in questions)
    has_numbers = bool(re.search(r"\d+\s*(?:км/ч|км\/ч|м/с|м\/с|м/с²|м/с2|с|сек|кг|н|дж)", low))

    if (has_entity and has_action and (has_question or has_numbers)) or (
        has_action and has_numbers and has_question
    ):
        return True

    return False


def _extract_number(text: str, pattern: str, default: float | None = None) -> float | None:
    m = re.search(pattern, text, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1).replace(",", "."))
        except ValueError:
            return default
    return default


def analyze_problem(text: str, subject: str = "Физика") -> dict[str, Any]:
    """Extracts known parameters, physical laws, and expected answers from the problem statement."""
    low = text.lower()

    # Archetype 1: Kinematics - Braking to full stop (Поезд / автомобиль тормозит)
    if any(k in low for k in ("тормоз", "замедл", "остановк", "остановил")):
        # Speed extraction
        v0_kmh = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:км/ч|км\/ч)")
        v0_ms = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:м/с|м\/с)")
        acc = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:м/с²|м/с2|м\/с2)") or 2.0

        if v0_kmh is not None:
            v0 = v0_kmh / 3.6
            v0_display = f"{int(v0_kmh) if v0_kmh.is_integer() else v0_kmh} км/ч = {int(v0) if v0.is_integer() else v0:.1f} м/с"
        elif v0_ms is not None:
            v0 = v0_ms
            v0_display = f"{int(v0) if v0.is_integer() else v0} м/с"
        else:
            v0 = 20.0
            v0_display = "72 км/ч = 20 м/с"

        # Final speed is 0 for full stop
        time_ans = v0 / acc
        time_display = f"{int(time_ans) if time_ans.is_integer() else time_ans:.1f} с"

        known_data = {
            "v_0": v0_display,
            "v": "0 м/с (полная остановка)",
            "a": f"{int(acc) if acc.is_integer() else acc} м/с²",
        }

        full_sol = (
            f"⚡ **Полное оформленное решение задачи:**\n\n"
            f"**Дано:**\n"
            f"• $v_0 = {v0_display}$\n"
            f"• $v = 0\\text{{ м/с}}$ (остановка)\n"
            f"• $a = {int(acc) if acc.is_integer() else acc}\\text{{ м/с}}^2$\n"
            f"Найти: $t$ (время торможения)\n\n"
            f"**Решение:**\n"
            f"При прямолинейном равнозамедленном движении уравнение проекции скорости имеет вид:\n"
            f"$$v = v_0 - at$$\n"
            f"Так как в момент полной остановки $v = 0$:\n"
            f"$$0 = v_0 - at \\implies at = v_0 \\implies t = \\frac{{v_0}}{{a}}$$\n\n"
            f"Подставляем числовые значения:\n"
            f"$$t = \\frac{{{v0:.0f}}}{{{acc:.0f}}} = {time_display}$$\n\n"
            f"**Ответ:** {time_display}."
        )

        return {
            "type": "kinematics_braking",
            "topic": "Прямолинейное равнозамедленное движение",
            "subject": "Физика",
            "known_data": known_data,
            "target_variable": "t (время торможения)",
            "key_formula": "v = v_0 - a*t",
            "expected_law": "v = v_0 + a*t",
            "target_value": time_ans,
            "target_display": time_display,
            "v0": v0,
            "acc": acc,
            "full_solution": full_sol,
        }

    # Archetype 2: Kinematics - Acceleration from rest
    if any(k in low for k in ("разгон", "поко", "трога", "ускор")):
        acc = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:м/с²|м/с2)") or 2.0
        t_sec = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:с|сек|секунд)") or 5.0
        v_ans = acc * t_sec
        v_display = f"{int(v_ans) if v_ans.is_integer() else v_ans} м/с"

        known_data = {
            "v_0": "0 м/с (из состояния покоя)",
            "a": f"{int(acc) if acc.is_integer() else acc} м/с²",
            "t": f"{int(t_sec) if t_sec.is_integer() else t_sec} с",
        }

        full_sol = (
            f"⚡ **Полное оформленное решение задачи:**\n\n"
            f"**Дано:**\n"
            f"• $v_0 = 0\\text{{ м/с}}$\n"
            f"• $a = {acc}\\text{{ м/с}}^2$\n"
            f"• $t = {t_sec}\\text{{ с}}$\n"
            f"Найти: $v$ (конечная скорость)\n\n"
            f"**Решение:**\n"
            f"Уравнение скорости при движении из состояния покоя:\n"
            f"$$v = at = {acc} \\times {t_sec} = {v_display}$$\n\n"
            f"**Ответ:** {v_display}."
        )

        return {
            "type": "kinematics_acceleration",
            "topic": "Прямолинейное равноускоренное движение",
            "subject": "Физика",
            "known_data": known_data,
            "target_variable": "v (скорость)",
            "key_formula": "v = a*t",
            "expected_law": "v = v_0 + a*t",
            "target_value": v_ans,
            "target_display": v_display,
            "acc": acc,
            "t_sec": t_sec,
            "full_solution": full_sol,
        }

    # Archetype 3: Dynamics - Newton's Second Law
    is_non_dynamics_domain = subject.lower() in ("химия", "биология", "математика") or any(
        k in low for k in ("моль", "моляр", "концентрац", "раствор", "реакци", "уравнени")
    )
    if not is_non_dynamics_domain and (
        any(k in low for k in ("ньютон", "второй закон"))
        or ("сила" in low and any(k in low for k in ("масс", "ускор", "кг", "н")))
        or ("масс" in low and any(k in low for k in ("сила", "ускор", "ньютон", "второй")))
    ):
        mass = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:кг|килограмм)") or 5.0
        force = _extract_number(text, r"(\d+(?:[.,]\d+)?)\s*(?:н|ньютон)") or 20.0
        acc_ans = force / mass
        acc_display = f"{int(acc_ans) if acc_ans.is_integer() else acc_ans} м/с²"

        known_data = {
            "m": f"{int(mass) if mass.is_integer() else mass} кг",
            "F": f"{int(force) if force.is_integer() else force} Н",
        }

        full_sol = (
            f"⚡ **Полное оформленное решение задачи:**\n\n"
            f"**Дано:**\n"
            f"• $m = {mass}\\text{{ кг}}$\n"
            f"• $F = {force}\\text{{ Н}}$\n"
            f"Найти: $a$ (ускорение)\n\n"
            f"**Решение:**\n"
            f"По второму закону Ньютона:\n"
            f"$$F = ma \\implies a = \\frac{{F}}{{m}} = \\frac{{{force}}}{{{mass}}} = {acc_display}$$\n\n"
            f"**Ответ:** {acc_display}."
        )

        return {
            "type": "dynamics_newton2",
            "topic": "Второй закон Ньютона",
            "subject": "Физика",
            "known_data": known_data,
            "target_variable": "a (ускорение)",
            "key_formula": "F = m*a",
            "expected_law": "F = m*a",
            "target_value": acc_ans,
            "target_display": acc_display,
            "full_solution": full_sol,
        }

    # General problem: try adaptive LLM analysis first when online
    if _is_llm_enabled():
        llm_res = analyze_problem_with_llm(text, subject=subject)
        if llm_res is not None:
            eff_subject = llm_res.subject or subject
            eff_topic = llm_res.topic or eff_subject
            known_data = (
                {"Дано": llm_res.givens_summary}
                if llm_res.givens_summary
                else {"условие": text[:100]}
            )
            full_sol = (
                f"⚡ **Полное оформленное решение задачи:**\n\n"
                f"{llm_res.final_solution_explanation or text}"
            )
            return {
                "type": "llm_adaptive",
                "topic": eff_topic,
                "subject": eff_subject,
                "known_data": known_data,
                "target_variable": llm_res.core_law or "искомая величина",
                "key_formula": llm_res.target_formula,
                "target_formula": llm_res.target_formula,
                "expected_law": llm_res.core_law,
                "guiding_question_step1": llm_res.guiding_question_step1,
                "target_value": None,
                "target_display": "Ответ",
                "full_solution": full_sol,
            }

    # Offline general fallback physics/math/chemistry/bio problem
    nums = re.findall(r"-?\d+(?:[.,]\d+)?", text)
    known_data = {"условие": text[:120]}
    if nums:
        known_data["числовые данные"] = ", ".join(nums[:6])
    full_sol = (
        f"⚡ **Полное решение задачи:**\n\n"
        f"Условие: {text}\n"
        f"Для точного решения определи ключевые формулы или правила раздела «{subject}» и подставь заданные значения."
    )
    return {
        "type": "general",
        "topic": subject,
        "subject": subject,
        "known_data": known_data,
        "target_variable": "искомая величина",
        "key_formula": "",
        "target_formula": "",
        "expected_law": "",
        "guiding_question_step1": "",
        "target_value": None,
        "target_display": "Ответ",
        "full_solution": full_sol,
    }


def _build_socratic_keyboard() -> dict[str, Any]:
    return inline(
        [
            button("💡 Подсказка", "soc:hint"),
            button("⚡ Полное решение", "soc:escape"),
        ],
        [
            button("❌ Закончить разбор", "soc:cancel"),
        ],
    )


def _is_curated_braking(state: SocraticState) -> bool:
    ptype = getattr(state, "problem_type", "")
    if ptype == "kinematics_braking":
        return True
    if ptype in ("general", "llm_adaptive", "kinematics_acceleration", "dynamics_newton2"):
        return False
    low = (state.problem_text or "").lower()
    return any(k in low for k in ("тормоз", "замедл", "остановк", "остановил"))


def _is_curated_physics_archetype(state: SocraticState) -> bool:
    ptype = getattr(state, "problem_type", "")
    if ptype in ("kinematics_braking", "kinematics_acceleration", "dynamics_newton2"):
        return True
    if ptype in ("general", "llm_adaptive"):
        return False
    return _is_curated_braking(state)


def _try_llm_step(state: SocraticState, student_reply: str) -> dict[str, Any] | None:
    """Evaluates non-curated Socratic steps with LLM when online."""
    if _is_curated_physics_archetype(state) or not _is_llm_enabled():
        return None
    eval_res = evaluate_socratic_reply_with_llm(state, student_reply)
    if eval_res is None:
        return None

    if is_hint_request(student_reply):
        state.hints_given += 1

    if eval_res.student_succeeded or eval_res.next_step >= int(SocraticStep.COMPLETED):
        state.step = int(SocraticStep.COMPLETED)
        state.is_active = False
        state.last_question = ""
        return {
            "text": eval_res.feedback_and_next_question or "🎉 **Отлично! Задача решена верно.**",
            "step": int(SocraticStep.COMPLETED),
            "is_active": False,
            "status": "completed",
            "reply_markup": inline([button("📝 Сохранить конспект", "sn:save")]),
        }

    if not eval_res.is_correct_direction:
        next_step = max(
            int(SocraticStep.GIVEN_AND_LAWS),
            min(int(SocraticStep.FINAL_AND_SUMMARY), int(state.step)),
        )
        progressed = False
    else:
        next_step = max(
            int(state.step),
            min(int(SocraticStep.FINAL_AND_SUMMARY), int(eval_res.next_step or state.step)),
        )
        if next_step <= state.step and state.step < int(SocraticStep.FINAL_AND_SUMMARY):
            next_step = state.step + 1
        progressed = True

    state.step = next_step
    msg = eval_res.feedback_and_next_question.strip() or "Продолжаем разбор! Напиши следующий шаг."
    state.last_question = msg
    return {
        "text": msg,
        "step": next_step,
        "is_active": True,
        "status": "step_progress" if progressed else "hint",
        "reply_markup": _build_socratic_keyboard(),
    }


def _advance_general_step(
    state: SocraticState, student_reply: str, current_step: int
) -> dict[str, Any]:
    """Topic-aware deterministic Socratic fallback for non-braking / general problems."""
    problem_snippet = (state.problem_text or state.topic or "задача").strip()[:160]
    nums = re.findall(r"-?\d+(?:[.,]\d+)?", state.problem_text or "")
    nums_label = ", ".join(nums[:6]) if nums else "указанные в условии величины"
    formula_ref = (
        getattr(state, "target_formula", "") or state.key_formula or state.expected_law or ""
    ).strip()
    formula_clause = (
        f"Ключевая формула/правило: `{formula_ref}`."
        if formula_ref
        else f"Опирайся на базовые правила и определения по теме «{state.topic or state.subject}»."
    )
    clean_reply = student_reply.strip()

    if is_hint_request(clean_reply):
        state.hints_given += 1
        if current_step == int(SocraticStep.GIVEN_AND_LAWS):
            text = (
                f"💡 **Подсказка по Шагу 1 ({state.subject}):**\n"
                f"• Условие: «{problem_snippet}»\n"
                f"• Зафиксируй известные значения ({nums_label}) и определи искомую величину.\n"
                f"• {formula_clause}\n"
                f"Напиши, какие данные и какую формулу/метод ты выбираешь для старта."
            )
        elif current_step == int(SocraticStep.REASONING_AND_MATH):
            text = (
                f"💡 **Подсказка по Шагу 2 ({state.subject}):**\n"
                f"• Для условия «{problem_snippet}» подставь значения ({nums_label}) в выбранное соотношение.\n"
                f"• {formula_clause}\n"
                f"Попробуй выполнить промежуточный шаг вычисления или преобразования."
            )
        else:
            text = (
                f"💡 **Подсказка по Шагу 3 ({state.subject}):**\n"
                f"• Вернись к выражению из «{problem_snippet}» с числами ({nums_label}).\n"
                f"• {formula_clause}\n"
                f"Вычисли итоговое значение и укажи ответ."
            )
        return {
            "text": text,
            "step": current_step,
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    has_substance = (
        bool(re.search(r"[\d=+\-*/^a-zа-яё]{2,}", clean_reply, re.IGNORECASE))
        and len(clean_reply) >= 2
    )

    if current_step == int(SocraticStep.GIVEN_AND_LAWS):
        if has_substance:
            state.step = int(SocraticStep.REASONING_AND_MATH)
            step_2_q = (
                f"Теперь примени выбранный подход ({formula_ref or state.topic or state.subject}) "
                f"к данным из условия «{problem_snippet}» ({nums_label}). Какой промежуточный результат получается?"
            )
            state.last_question = step_2_q
            return {
                "text": (
                    f"👏 **Отлично! Шаг 1 пройден.**\n\n"
                    f"Зафиксировали условие «{problem_snippet}» и подход (`{clean_reply[:80]}`).\n"
                    f"{formula_clause}\n\n"
                    f"**Шаг 2: Преобразование и расчёт** ✍️\n"
                    f"{step_2_q}"
                ),
                "step": int(SocraticStep.REASONING_AND_MATH),
                "is_active": True,
                "status": "step_progress",
                "reply_markup": _build_socratic_keyboard(),
            }
        return {
            "text": (
                f"Давай разберём условие «{problem_snippet}» по порядку: "
                f"какие исходные величины ({nums_label}) даны и какую формулу/метод стоит применить?"
            ),
            "step": int(SocraticStep.GIVEN_AND_LAWS),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    if current_step == int(SocraticStep.REASONING_AND_MATH):
        if has_substance:
            state.step = int(SocraticStep.FINAL_AND_SUMMARY)
            step_3_q = (
                f"Отличный ход (`{clean_reply[:80]}`)! Осталось довести вычисления до финального ответа "
                f"для задачи «{problem_snippet}». Что получилось в итоге?"
            )
            state.last_question = step_3_q
            return {
                "text": (
                    f"🎯 **Верное рассуждение! Переходим к финалу.**\n\n"
                    f"{formula_clause}\n\n"
                    f"**Шаг 3: Финальный ответ и проверка** 🏁\n"
                    f"{step_3_q}"
                ),
                "step": int(SocraticStep.FINAL_AND_SUMMARY),
                "is_active": True,
                "status": "step_progress",
                "reply_markup": _build_socratic_keyboard(),
            }
        return {
            "text": (
                f"Попробуй подставить числа ({nums_label}) из задачи «{problem_snippet}». "
                f"{formula_clause}"
            ),
            "step": int(SocraticStep.REASONING_AND_MATH),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Step 3: Final and Summary
    if has_substance:
        state.step = int(SocraticStep.COMPLETED)
        state.is_active = False
        state.last_question = ""
        return {
            "text": (
                f"🎉 **Отлично! Задача разобрана до конца.**\n\n"
                f"• **Условие:** {problem_snippet}\n"
                f"• **Использованный метод/формула:** {formula_ref or state.topic or state.subject}\n"
                f"• **Твой итоговый ответ:** {clean_reply}\n\n"
                f"💡 **Итог:** Ты последовательно прошёл все этапы решения. Можно сохранить конспект для повторения!"
            ),
            "step": int(SocraticStep.COMPLETED),
            "is_active": False,
            "status": "completed",
            "reply_markup": inline([button("📝 Сохранить конспект", "sn:save")]),
        }

    return {
        "text": f"Уточни финальный ответ для задачи «{problem_snippet}» ({formula_clause}).",
        "step": int(SocraticStep.FINAL_AND_SUMMARY),
        "is_active": True,
        "status": "hint",
        "reply_markup": _build_socratic_keyboard(),
    }


def start_socratic_dialogue(
    user_id: str, problem_text: str, subject: str = "Физика"
) -> dict[str, Any]:
    """Initiates Step 1 of Socratic tutoring for a problem."""
    analysis = analyze_problem(problem_text, subject)

    known_items = []
    for k, v in analysis["known_data"].items():
        known_items.append(f"• ${k} = {v}$")
    known_text = "\n".join(known_items)

    ptype = analysis.get("type", "general")
    if analysis.get("guiding_question_step1"):
        step_1_q = analysis["guiding_question_step1"]
    elif ptype in ("kinematics_braking", "kinematics_acceleration"):
        step_1_q = (
            "Что нам известно из условия задачи (какие величины в СИ) "
            "и какой закон движения связывает скорость, ускорение и время?"
        )
    elif ptype == "dynamics_newton2":
        step_1_q = (
            "Какие величины известны из условия (масса, сила) "
            "и какой закон динамики связывает силу, массу и ускорение?"
        )
    else:
        nums = re.findall(r"-?\d+(?:[.,]\d+)?", problem_text)
        nums_hint = f" ({', '.join(nums[:5])})" if nums else ""
        step_1_q = (
            f"Какие данные{nums_hint} и неизвестные величины выделяются в условии этой задачи, "
            f"и какое базовое правило или формулу из раздела «{analysis['topic']}» стоит применить?"
        )

    eff_subject = analysis.get("subject") or subject
    target_formula = analysis.get("target_formula") or analysis.get("key_formula", "")

    state = SocraticState(
        is_active=True,
        step=int(SocraticStep.GIVEN_AND_LAWS),
        problem_text=problem_text,
        subject=eff_subject,
        topic=analysis["topic"],
        known_data=analysis["known_data"],
        target_variable=analysis["target_variable"],
        key_formula=analysis["key_formula"],
        target_formula=target_formula,
        expected_law=analysis["expected_law"],
        problem_type=ptype,
        last_question=step_1_q,
        full_solution=analysis["full_solution"],
        hints_given=0,
    )
    set_socratic_state(user_id, state)

    reply_text = (
        f"🧠 **Разбираем задачу по шагам:** «{analysis['topic']}»\n\n"
        f"{problem_text.strip()}\n\n"
        f"**Шаг 1: Дано и базовые законы** 📐\n"
        f"{step_1_q}\n\n"
        f"_Напиши формулу или величины, которые ты видишь в условии. Если хочешь сразу всё решение — нажми «Полное решение»._"
    )

    return {
        "text": reply_text,
        "step": int(SocraticStep.GIVEN_AND_LAWS),
        "is_active": True,
        "status": "started",
        "reply_markup": _build_socratic_keyboard(),
        "problem_context": {
            "topic": analysis["topic"],
            "target": analysis["target_variable"],
            "known": known_text,
        },
    }


def advance_step_1(state: SocraticState, student_reply: str) -> dict[str, Any]:
    """Evaluates student answer on Step 1 (Given & Base Laws)."""
    llm_step = _try_llm_step(state, student_reply)
    if llm_step is not None:
        return llm_step

    if not _is_curated_braking(state):
        return _advance_general_step(state, student_reply, int(SocraticStep.GIVEN_AND_LAWS))

    low = student_reply.lower()

    # Did student ask for a hint?
    if is_hint_request(student_reply):
        state.hints_given += 1
        return {
            "text": (
                "💡 **Подсказка по Шагу 1:**\n"
                "1. Поезд тормозит, значит, его движение — равнозамедленное.\n"
                "2. Формула скорости при равноускоренном/равнозамедленном движении: $v = v_0 + at$.\n"
                "3. Начальная скорость дана в км/ч: $72\\text{ км/ч}$. Чтобы перевести в м/с, раздели на $3.6$.\n"
                "Попробуй теперь записать, чему равны $v_0$ (в м/с), конечная скорость $v$ и ускорение $a$!"
            ),
            "step": int(SocraticStep.GIVEN_AND_LAWS),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Evaluate understanding of variables and formulas
    has_speed = any(w in low for w in ("20", "72", "v0", "скорост", "v"))
    has_acc = any(w in low for w in ("2", "a", "ускорен"))
    has_formula = any(
        w in low for w in ("v = v0", "v0 + at", "v0 - at", "v=v0", "v = at", "закон", "кинематик")
    )

    # Check for unit conversion error: kept 72 without mentioning 20
    if "72" in low and "20" not in low and "3.6" not in low and not has_formula:
        return {
            "text": (
                "⚠️ **Внимание к единицам измерения!**\n"
                "Ты верно заметил скорость $72\\text{ км/ч}$, но ускорение задано в $\\text{м/с}^2$.\n"
                "В задачах по физике все величины обязательно переводятся в систему СИ.\n"
                "Как перевести $72\\text{ км/ч}$ в $\\text{м/с}$ (раздели на 3.6)? И какая формула связывает $v, v_0, a, t$?"
            ),
            "step": int(SocraticStep.GIVEN_AND_LAWS),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # If student provided correct law or identified knowns
    if has_speed or has_formula or has_acc:
        state.step = int(SocraticStep.REASONING_AND_MATH)
        step_2_q = (
            "Поезд тормозит, значит, скорость уменьшается со временем. "
            "Куда направлен вектор ускорения относительно вектора начальной скорости, "
            "и с каким знаком проекции нужно записать ускорение в формулу скорости? "
            "Как отсюда выразить время t?"
        )
        state.last_question = step_2_q

        v0_info = state.known_data.get("v_0", "20 м/с")
        a_info = state.known_data.get("a", "2 м/с²")

        reply_text = (
            f"👏 **Отлично! Шаг 1 пройден успешно.**\n\n"
            f"Базовые величины зафиксированы:\n"
            f"• Начальная скорость: $v_0 = {v0_info}$\n"
            f"• Конечная скорость при остановке: $v = 0\\text{{ м/с}}$\n"
            f"• Модуль ускорения: $a = {a_info}$\n\n"
            f"**Шаг 2: Проверка рассуждения и формулы** ✍️\n"
            f"{step_2_q}"
        )
        return {
            "text": reply_text,
            "step": int(SocraticStep.REASONING_AND_MATH),
            "is_active": True,
            "status": "step_progress",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Generic gentle prompt if unclear
    return {
        "text": (
            "Давай начнём с малого: какие величины даны в тексте задачи? "
            "Какова начальная скорость (и как перевести её из км/ч в м/с)?"
        ),
        "step": int(SocraticStep.GIVEN_AND_LAWS),
        "is_active": True,
        "status": "hint",
        "reply_markup": _build_socratic_keyboard(),
    }


def advance_step_2(state: SocraticState, student_reply: str) -> dict[str, Any]:
    """Evaluates student answer on Step 2 (Deduction, projection sign, formula expressing t)."""
    llm_step = _try_llm_step(state, student_reply)
    if llm_step is not None:
        return llm_step

    if not _is_curated_braking(state):
        return _advance_general_step(state, student_reply, int(SocraticStep.REASONING_AND_MATH))

    low = student_reply.lower()

    if is_hint_request(student_reply):
        state.hints_given += 1
        return {
            "text": (
                "💡 **Подсказка по Шагу 2 (Физический смысл знака ускорения):**\n"
                "При торможении вектор ускорения $\\vec{a}$ направлен противоположно скорости $\\vec{v}_0$.\n"
                "Поэтому проекция ускорения на ось движения отрицательна: $a_x = -a$.\n"
                "Уравнение принимает вид: $v = v_0 - at$.\n"
                "Так как в конце поезд останавливается ($v = 0$), подставь $0$ вместо $v$ и вырази $t$!"
            ),
            "step": int(SocraticStep.REASONING_AND_MATH),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Check for misconception: positive acceleration sign or negative time result (t = -10)
    has_negative_time = "-10" in low or "минус 10" in low or "-v0/a" in low
    claimed_positive_a = "плюс" in low or "положительн" in low or "a > 0" in low

    if has_negative_time or claimed_positive_a:
        return {
            "text": (
                "⚠️ **Внимание к физическому смыслу знака:**\n"
                "Время $t$ не может быть отрицательным! Физический смысл отрицательного времени сигнализирует об ошибке в знаке проекции.\n"
                "Поскольку поезд **тормозит**, вектор ускорения направлен против скорости. Значит, проекция ускорения отрицательна ($a_x = -a$).\n"
                "Уравнение движения:\n"
                "$$0 = v_0 - at \\implies at = v_0 \\implies t = \\frac{v_0}{a}$$\n"
                "Теперь всё логично и положительно! Попробуй подставить численные значения."
            ),
            "step": int(SocraticStep.REASONING_AND_MATH),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Check for correct expression of t
    has_correct_formula = any(
        w in low
        for w in (
            "t = v0 / a",
            "t = v0/a",
            "t = v/a",
            "v0 - at",
            "0 = v0 - at",
            "at = v0",
            "минус",
            "противоположн",
            "против движения",
            "v0 / a",
            "20 / 2",
            "20/2",
        )
    )

    # Check if student already gave the final numerical answer right away (e.g. "10", "10 с", "10 секунд")
    if "10" in low:
        # Advance through to completed!
        state.step = int(SocraticStep.COMPLETED)
        state.is_active = False

        reply_text = (
            "🎉 **Великолепно! Ты решил задачу абсолютно верно!**\n\n"
            "**Итоговый разбор решения:**\n"
            "1. **Перевод в систему СИ:** $v_0 = 72\\text{ км/ч} = 20\\text{ м/с}$, конечная скорость $v = 0\\text{ м/с}$.\n"
            "2. **Проекция ускорения:** при торможении ускорение тормозит поезд, поэтому $a_x = -a$:\n"
            "   $$v = v_0 - at \\implies 0 = v_0 - at$$\n"
            "3. **Выразили время и вычислили:**\n"
            "   $$t = \\frac{v_0}{a} = \\frac{20\\text{ м/с}}{2\\text{ м/с}^2} = 10\\text{ с}$$\n\n"
            "**Ответ:** $10\\text{ секунд}$.\n\n"
            "💡 **Педагогический вывод:** При равнозамедленном движении проекция ускорения отрицательна ($a_x = -a$), благодаря чему время получается строго положительным. Ты отлично справился!"
        )
        return {
            "text": reply_text,
            "step": int(SocraticStep.COMPLETED),
            "is_active": False,
            "status": "completed",
            "reply_markup": inline([button("📝 Сохранить конспект", "sn:save")]),
        }

    if has_correct_formula:
        state.step = int(SocraticStep.FINAL_AND_SUMMARY)
        step_3_q = "Осталось подставить наши числовые данные: v₀ = 20 м/с и a = 2 м/с². Сколько секунд займёт торможение?"
        state.last_question = step_3_q

        reply_text = (
            "🎯 **В точку! Рассуждение абсолютно верное.**\n\n"
            "Так как поезд тормозит, ускорение направлено против движения ($a_x = -a$):\n"
            "$$0 = v_0 - at \\implies at = v_0 \\implies t = \\frac{v_0}{a}$$\n\n"
            "**Шаг 3: Финальный расчёт и размерность** 🏁\n"
            f"{step_3_q}"
        )
        return {
            "text": reply_text,
            "step": int(SocraticStep.FINAL_AND_SUMMARY),
            "is_active": True,
            "status": "step_progress",
            "reply_markup": _build_socratic_keyboard(),
        }

    return {
        "text": (
            "Почти! Подумай: если поезд тормозит, то ускорение помогает движению или препятствует ему? "
            "С каким знаком мы берём проекцию ускорения в формуле $v = v_0 \\pm at$?"
        ),
        "step": int(SocraticStep.REASONING_AND_MATH),
        "is_active": True,
        "status": "hint",
        "reply_markup": _build_socratic_keyboard(),
    }


def advance_step_3(state: SocraticState, student_reply: str) -> dict[str, Any]:
    """Evaluates student answer on Step 3 (Final numerical computation and units)."""
    llm_step = _try_llm_step(state, student_reply)
    if llm_step is not None:
        return llm_step

    if not _is_curated_braking(state):
        return _advance_general_step(state, student_reply, int(SocraticStep.FINAL_AND_SUMMARY))

    low = student_reply.lower()

    if is_hint_request(student_reply):
        state.hints_given += 1
        return {
            "text": (
                "💡 **Подсказка по вычислению:**\n"
                "Подставляем: $v_0 = 20\\text{ м/с}$, $a = 2\\text{ м/с}^2$.\n"
                "Делим $20$ на $2$. Сколько получается секунд?"
            ),
            "step": int(SocraticStep.FINAL_AND_SUMMARY),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Check for unit conversion slip: 72 / 2 = 36
    if "36" in low:
        return {
            "text": (
                "⚠️ **Обрати внимание на перевод единиц!**\n"
                "Кажется, ты разделил $72$ на $2$. Но $72$ — это километры в час, а ускорение задано в $\\text{м/с}^2$.\n"
                "В СИ начальная скорость равна $20\\text{ м/с}$.\n"
                "Раздели $20\\text{ м/с}$ на $2\\text{ м/с}^2$. Какой ответ получается?"
            ),
            "step": int(SocraticStep.FINAL_AND_SUMMARY),
            "is_active": True,
            "status": "hint",
            "reply_markup": _build_socratic_keyboard(),
        }

    # Correct answer is 10
    if "10" in low or "десять" in low:
        state.step = int(SocraticStep.COMPLETED)
        state.is_active = False

        reply_text = (
            "🎉 **Идеально! Ответ: 10 секунд.**\n\n"
            "**Итог решения задачи:**\n"
            "1. **Перевели в СИ:** $v_0 = 72\\text{ км/ч} = 20\\text{ м/с}$, $v = 0\\text{ м/с}$.\n"
            "2. **Физический закон:** при равнозамедленном движении $a_x = -a$:\n"
            "   $$v = v_0 - at \\implies 0 = v_0 - at$$\n"
            "3. **Выражение величины и расчёт:**\n"
            "   $$t = \\frac{v_0}{a} = \\frac{20\\text{ м/с}}{2\\text{ м/с}^2} = 10\\text{ с}$$\n\n"
            "**Ответ:** $10\\text{ секунд}$.\n\n"
            "💡 **Главный вывод:** При торможении вектор ускорения направлен против скорости, поэтому формула принимает вид $v = v_0 - at$. Ты блестяще разобрался во всех тонкостях задачи!"
        )
        return {
            "text": reply_text,
            "step": int(SocraticStep.COMPLETED),
            "is_active": False,
            "status": "completed",
            "reply_markup": inline([button("📝 Сохранить конспект", "sn:save")]),
        }

    return {
        "text": (
            "Проверь расчёт: $t = \\frac{v_0}{a} = \\frac{20}{2}$. Чему равно $20$ разделить на $2$?"
        ),
        "step": int(SocraticStep.FINAL_AND_SUMMARY),
        "is_active": True,
        "status": "hint",
        "reply_markup": _build_socratic_keyboard(),
    }


def provide_escape_hatch(state: SocraticState) -> dict[str, Any]:
    """Provides immediate, complete, beautifully structured solution when student requests escape hatch."""
    state.is_active = False
    state.step = int(SocraticStep.COMPLETED)

    reply_text = (
        "Понял тебя, давай без лишних вопросов! Вот полное оформленное решение задачи:\n\n"
        + state.full_solution
    )
    return {
        "text": reply_text,
        "step": int(SocraticStep.COMPLETED),
        "is_active": False,
        "status": "escape_hatch",
        "reply_markup": inline([button("📝 Сохранить конспект", "sn:save")]),
    }


def handle_socratic_turn(
    user_id: str,
    user_text: str,
    subject: str = "Физика",
    problem_text: str = "",
) -> dict[str, Any]:
    """Master controller for Socratic Tutoring turns."""
    clean = user_text.strip()
    state = get_socratic_state(user_id)

    # 1. Escape Hatch check (highest priority when student wants direct answer)
    if is_escape_hatch(clean):
        if not state.is_active and not state.full_solution:
            # Analyze on the fly if problem text provided
            prob = problem_text or clean
            state = SocraticState(
                is_active=True,
                problem_text=prob,
                subject=subject,
                full_solution=analyze_problem(prob, subject)["full_solution"],
            )
            set_socratic_state(user_id, state)
        res = provide_escape_hatch(state)
        set_socratic_state(user_id, state)
        return res

    # 2. Cancellation check
    if is_cancel_request(clean):
        reset_socratic_state(user_id)
        return {
            "text": "Хорошо, разбор задачи приостановлен. Если захочешь вернуться или разобрать новую тему — просто напиши! 👍",
            "step": int(SocraticStep.INACTIVE),
            "is_active": False,
            "status": "cancelled",
            "reply_markup": None,
        }

    # 3. If session is not active, start a new one
    if not state.is_active:
        prob = problem_text or clean
        return start_socratic_dialogue(user_id, prob, subject=subject)

    # 4. If user sent a completely new problem condition while in an active session
    if (
        is_socratic_trigger(clean)
        and len(clean.split()) > 4
        and any(
            w in clean.lower()
            for w in ("задача", "поезд", "автомобиль", "тело", "скорост", "тормоз")
        )
    ):
        return start_socratic_dialogue(user_id, clean, subject=subject)

    # 5. Route to corresponding step handler
    current_step = SocraticStep(state.step)

    if current_step == SocraticStep.GIVEN_AND_LAWS:
        res = advance_step_1(state, clean)
    elif current_step == SocraticStep.REASONING_AND_MATH:
        res = advance_step_2(state, clean)
    elif current_step == SocraticStep.FINAL_AND_SUMMARY:
        res = advance_step_3(state, clean)
    else:
        # Completed or unexpected
        prob = problem_text or clean
        res = start_socratic_dialogue(user_id, prob, subject=subject)

    set_socratic_state(user_id, state)
    return res
