"""tests/test_adaptive_intelligence.py - TDD tests for Task 4 Adaptive LLM Intelligence.

Verifies:
  1. Adaptive LLM Socratic Tutor (structured analysis/evaluation + non-corrupted general offline fallback).
  2. Grounded Snippet Synthesis in Deep Research (LLM synthesis, snippet-grounded offline fallback, no querybox.asp).
  3. Dynamic Tailored MCDA Matrices (LLM matrix, named-option offline extraction, normalized Excel weights).
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import openpyxl
from cryptography.fernet import Fernet

from app.db import db
from app.session_context import SocraticState, clear_session_cache, reset_socratic_state


class TestAdaptiveIntelligence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "adaptive_intel.db")
        self._env_patch = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self._env_patch.start()
        clear_session_cache()
        self.user = f"adapt_user_{uuid4().hex[:8]}"
        reset_socratic_state(self.user)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
                (self.user,),
            )

    def tearDown(self):
        reset_socratic_state(self.user)
        clear_session_cache()
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 1. Adaptive LLM Socratic Tutor
    # ------------------------------------------------------------------

    async def test_socratic_llm_analysis_and_evaluation_when_online(self):
        from app.socratic_tutor import (
            SocraticProblemAnalysis,
            SocraticStep,
            SocraticStepEvaluation,
            advance_step_2,
            analyze_problem_with_llm,
            evaluate_socratic_reply_with_llm,
            handle_socratic_turn,
        )

        mock_analysis = SocraticProblemAnalysis(
            subject="Химия",
            topic="Молярная масса и количество вещества",
            givens_summary="n(CO2) = 2 моль, M(C) = 12 г/моль, M(O) = 16 г/моль",
            core_law="m = n * M",
            guiding_question_step1="Какую формулу связи массы вещества и количества моль нужно применить для CO2?",
            target_formula="m = n * M",
            final_solution_explanation="M(CO2) = 12 + 2*16 = 44 г/моль; m = 2 * 44 = 88 г.",
        )
        mock_eval_step2 = SocraticStepEvaluation(
            is_correct_direction=True,
            student_succeeded=False,
            feedback_and_next_question="Верно! M(CO2) = 44 г/моль. Теперь подставь n = 2 моль в m = n * M.",
            next_step=3,
        )
        mock_eval_done = SocraticStepEvaluation(
            is_correct_direction=True,
            student_succeeded=True,
            feedback_and_next_question="Отлично! Масса 2 моль CO2 равна 88 г.",
            next_step=4,
        )

        with patch.dict(
            os.environ,
            {"KNOWLY_OFFLINE": "0", "GEMINI_API_KEY": "fake_test_key"},
            clear=False,
        ):
            with patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new_callable=AsyncMock,
                side_effect=[mock_analysis, mock_eval_step2, mock_eval_done],
            ) as mock_chat:
                # Runs safely even inside active asyncio loop (IsolatedAsyncioTestCase)
                r1 = handle_socratic_turn(
                    self.user,
                    "Вычисли массу 2 моль углекислого газа CO2",
                    subject="Химия",
                )
                self.assertEqual(r1["step"], int(SocraticStep.GIVEN_AND_LAWS))
                self.assertTrue(r1["is_active"])
                self.assertIn("CO2", r1["text"])
                self.assertNotIn("72 км/ч", r1["text"])

                r2 = handle_socratic_turn(self.user, "m = n * M, M(CO2) = 44 г/моль")
                self.assertEqual(r2["step"], int(SocraticStep.FINAL_AND_SUMMARY))
                self.assertTrue(r2["is_active"])
                self.assertIn("44", r2["text"])

                r3 = handle_socratic_turn(self.user, "m = 88 г")
                self.assertEqual(r3["step"], int(SocraticStep.COMPLETED))
                self.assertFalse(r3["is_active"])
                self.assertEqual(r3["status"], "completed")
                self.assertIn("88", r3["text"])
                self.assertEqual(mock_chat.await_count, 3)

            # Verify Step 2 does NOT regress to Step 1 when is_correct_direction=False, next_step=1
            step2_state = SocraticState(
                is_active=True,
                step=int(SocraticStep.REASONING_AND_MATH),
                problem_text="Вычисли массу 2 моль углекислого газа CO2",
                subject="Химия",
                problem_type="llm_adaptive",
            )
            with patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new_callable=AsyncMock,
                return_value=SocraticStepEvaluation(
                    is_correct_direction=False,
                    student_succeeded=False,
                    feedback_and_next_question="Посчитай молярную массу CO2: 12 + 2*16.",
                    next_step=1,
                ),
            ):
                hint_res = advance_step_2(step2_state, "подскажи")
                self.assertEqual(hint_res["step"], int(SocraticStep.REASONING_AND_MATH))
                self.assertEqual(step2_state.step, int(SocraticStep.REASONING_AND_MATH))
                self.assertEqual(hint_res["status"], "hint")
                self.assertTrue(hint_res["is_active"])

        # Verify offline/missing-key guard returns None without hitting network
        self.assertIsNone(analyze_problem_with_llm("x^2 - 5x + 6 = 0", subject="Математика"))
        st = SocraticState(is_active=True, step=1, problem_text="x^2 - 5x + 6 = 0")
        self.assertIsNone(evaluate_socratic_reply_with_llm(st, "D = 1"))

    def test_socratic_offline_general_problem_never_mentions_train_fixtures(self):
        from app.socratic_tutor import (
            SocraticStep,
            advance_step_1,
            advance_step_2,
            advance_step_3,
            handle_socratic_turn,
        )

        problem = "Реши уравнение x^2 - 5x + 6 = 0"
        r1 = handle_socratic_turn(self.user, problem, subject="Математика")
        self.assertEqual(r1["step"], int(SocraticStep.GIVEN_AND_LAWS))
        self.assertIn("Шаг 1", r1["text"])

        state = SocraticState(
            is_active=True,
            step=1,
            problem_text=problem,
            subject="Математика",
            topic="Квадратное уравнение",
            target_formula="D = b^2 - 4ac",
            key_formula="D = b^2 - 4ac",
        )

        forbidden = ("72 км/ч", "20 м/с", "2 м/с²", "10 секунд", "поезд")

        h1 = advance_step_1(state, "подскажи")
        s1 = advance_step_1(state, "Коэффициенты a=1, b=-5, c=6, найдём дискриминант D = b^2 - 4ac")
        h2 = advance_step_2(state, "подскажи")
        s2 = advance_step_2(state, "D = (-5)^2 - 4*1*6 = 1")
        h3 = advance_step_3(state, "подскажи")
        s3 = advance_step_3(state, "x1 = 2, x2 = 3")

        for resp in (r1, h1, s1, h2, s2, h3, s3):
            low = resp["text"].lower()
            for bad in forbidden:
                self.assertNotIn(bad.lower(), low, f"Leaked '{bad}' in response: {resp['text']}")

        self.assertEqual(s1["step"], int(SocraticStep.REASONING_AND_MATH))
        self.assertEqual(s2["step"], int(SocraticStep.FINAL_AND_SUMMARY))
        self.assertEqual(s3["step"], int(SocraticStep.COMPLETED))
        self.assertFalse(s3["is_active"])
        self.assertIn("D = b^2 - 4ac", h1["text"] + s1["text"] + h2["text"])

    # ------------------------------------------------------------------
    # 2. Grounded Snippet Synthesis in Deep Research
    # ------------------------------------------------------------------

    async def test_research_llm_synthesis_and_no_querybox(self):
        from app.research_engine import (
            LLMResearchSection,
            LLMResearchSynthesis,
            SourceReference,
            perform_deep_research,
            synthesize_report_with_llm,
        )

        fake_sources = [
            SourceReference(
                source_id=1,
                title="Квантовая запутанность — Википедия",
                url="https://ru.wikipedia.org/wiki/Квантовая_запутанность",
                domain="ru.wikipedia.org",
                snippet="Квантовая запутанность — квантовомеханическое явление, при котором состояния двух или большего числа объектов оказываются взаимозависимыми.",
            ),
            SourceReference(
                source_id=2,
                title="Quantum entanglement — Wikipedia",
                url="https://en.wikipedia.org/wiki/Quantum_entanglement",
                domain="en.wikipedia.org",
                snippet="Measurements of physical properties such as spin on entangled particles can be correlated across arbitrary distances.",
            ),
        ]

        # Offline guard returns None
        self.assertIsNone(
            await synthesize_report_with_llm("Квантовая запутанность", "Физика", fake_sources, [])
        )

        mock_llm_report = LLMResearchSynthesis(
            executive_summary="Квантовая запутанность описывает взаимозависимые квантовые состояния частиц [1], при которых измерения спина коррелируют на расстоянии [2].",
            sections=[
                LLMResearchSection(
                    heading="1. Природа запутанности",
                    content="Состояния двух и более объектов оказываются неразрывно связаны независимо от расстояния [1][2].",
                    key_takeaways=["Взаимозависимость состояний [1]", "Корреляция измерений [2]"],
                ),
            ],
            formulas=["|\\Psi^-\\rangle = \\frac{1}{\\sqrt{2}}(|01\\rangle - |10\\rangle)"],
        )

        with patch.dict(
            os.environ,
            {"KNOWLY_OFFLINE": "0", "GEMINI_API_KEY": "fake_test_key"},
            clear=False,
        ):
            with (
                patch(
                    "app.research_engine.fetch_wikipedia_sources",
                    new_callable=AsyncMock,
                    side_effect=[fake_sources, [], [], [], [], [], [], []],
                ),
                patch(
                    "app.research_engine.fetch_wikimedia_diagrams",
                    new_callable=AsyncMock,
                    return_value=[],
                ),
                patch(
                    "app.media_orchestrator.search_educational_web",
                    new_callable=AsyncMock,
                    return_value=[],
                ),
                patch(
                    "app.media_orchestrator.search_educational_videos",
                    new_callable=AsyncMock,
                    return_value=[],
                ),
                patch(
                    "app.ai_router.FreeAIRouter.chat_structured",
                    new_callable=AsyncMock,
                    return_value=mock_llm_report,
                ),
            ):
                report = await perform_deep_research(
                    "Квантовая запутанность", subject="Физика", max_sources=5
                )

        self.assertIn("взаимозависим", report.executive_summary.lower())
        self.assertEqual(len(report.sources), 2)
        for src in report.sources:
            self.assertNotIn("querybox.asp", src.url)
            self.assertNotIn("cyberleninka.ru/search", src.url)

    async def test_research_offline_fallback_grounds_snippets_and_never_emits_querybox(self):
        from app.research_engine import (
            SourceReference,
            build_default_report_from_sources,
            perform_deep_research,
        )

        sources = [
            SourceReference(
                source_id=1,
                title="Фотосинтез — Википедия",
                url="https://ru.wikipedia.org/wiki/Фотосинтез",
                domain="ru.wikipedia.org",
                snippet="Фотосинтез — сложный химический процесс преобразования энергии видимого света в энергию химических связей органических веществ с участием хлорофилла.",
            ),
            SourceReference(
                source_id=2,
                title="Хлоропласты — Википедия",
                url="https://ru.wikipedia.org/wiki/Хлоропласты",
                domain="ru.wikipedia.org",
                snippet="В тилакоидах хлоропластов протекают световые реакции, сопровождающиеся выделением молекулярного кислорода.",
            ),
        ]

        report = build_default_report_from_sources("Фотосинтез", "Биология", sources, [])
        all_text = report.executive_summary + " " + " ".join(s.content for s in report.sections)
        self.assertIn("хлорофилла", all_text.lower())
        self.assertIn("тилакоидах", all_text.lower())
        self.assertIn("[1]", all_text)
        self.assertIn("[2]", all_text)
        # Never cite [3]/[4]/[5] when only 2 sources exist
        self.assertNotIn("[3]", all_text)
        self.assertNotIn("[4]", all_text)
        self.assertNotIn("[5]", all_text)

        # Also check perform_deep_research offline never emits elibrary.ru/querybox.asp
        off_report = await perform_deep_research(
            "Фотосинтез и хлоропласты", "Биология", max_sources=5
        )
        for src in off_report.sources:
            self.assertNotIn("querybox.asp", src.url)

    # ------------------------------------------------------------------
    # 3. Dynamic Tailored MCDA Matrices & Normalized Excel Weights
    # ------------------------------------------------------------------

    def test_mcda_llm_matrix_when_online(self):
        from app.travel_module import (
            LLMCriterionSchema,
            LLMOptionSchema,
            LLMSmartChoiceSchema,
            generate_llm_choice_matrix,
            generate_smart_choice_matrix,
        )

        # Offline guard returns None
        self.assertIsNone(generate_llm_choice_matrix("Сравни AWS, GCP и Azure"))

        fake_schema = LLMSmartChoiceSchema(
            title="Сравнение облачных провайдеров (AWS vs GCP vs Azure)",
            category="general",
            criteria=[
                LLMCriterionSchema(key="pricing", label="Стоимость ($/мес)", weight=0.30),
                LLMCriterionSchema(key="compute", label="Вычисления и Kubernetes", weight=0.30),
                LLMCriterionSchema(key="ai_ml", label="AI/ML сервисы", weight=0.20),
                LLMCriterionSchema(key="docs", label="Документация и DX", weight=0.20),
            ],
            options=[
                LLMOptionSchema(
                    id="opt_1",
                    name="AWS",
                    price_val=120.0,
                    price_label="$120/мес",
                    rating=4.8,
                    scores={"pricing": 7.5, "compute": 9.4, "ai_ml": 8.8, "docs": 8.5},
                    pros=["Самая широкая экосистема сервисов"],
                    cons=["Сложное ценообразование"],
                    badge="Лидер рынка",
                ),
                LLMOptionSchema(
                    id="opt_2",
                    name="GCP",
                    price_val=105.0,
                    price_label="$105/мес",
                    rating=4.7,
                    scores={"pricing": 8.5, "compute": 9.2, "ai_ml": 9.5, "docs": 9.0},
                    pros=["Лучший GKE и интеграция с TPU/Vertex AI"],
                    cons=["Меньше регионов в СНГ"],
                    badge="Топ для AI",
                ),
                LLMOptionSchema(
                    id="opt_3",
                    name="Azure",
                    price_val=115.0,
                    price_label="$115/мес",
                    rating=4.5,
                    scores={"pricing": 8.0, "compute": 8.7, "ai_ml": 8.6, "docs": 8.2},
                    pros=["Глубокая интеграция с Active Directory и GitHub"],
                    cons=["Перегруженный портал"],
                    badge="Enterprise",
                ),
            ],
            verdict="Для AI/ML и Kubernetes оптимален GCP ($105/мес).",
            winner_id="opt_2",
        )

        with patch.dict(
            os.environ,
            {"KNOWLY_OFFLINE": "0", "GEMINI_API_KEY": "fake_test_key"},
            clear=False,
        ):
            with patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new_callable=AsyncMock,
                return_value=fake_schema,
            ):
                mat = generate_smart_choice_matrix(
                    "Сравни облачные провайдеры AWS, GCP и Azure",
                    user_id=self.user,
                )

        self.assertEqual(len(mat.criteria), 4)
        self.assertAlmostEqual(sum(c.weight for c in mat.criteria), 1.0, places=3)
        self.assertEqual([o.name for o in mat.options], ["AWS", "GCP", "Azure"])
        self.assertEqual(mat.winner_id, "opt_2")
        self.assertIn("$105/мес", mat.to_markdown())

    def test_mcda_offline_general_extracts_named_options_not_hotels(self):
        from app.travel_module import generate_smart_choice_matrix

        mat = generate_smart_choice_matrix(
            "Сравни FastAPI, Django и Flask",
            user_id=self.user,
        )
        self.assertEqual(mat.category, "general")
        names = [o.name for o in mat.options]
        self.assertEqual(names, ["FastAPI", "Django", "Flask"])
        md = mat.to_markdown()
        self.assertNotIn("Бизнес-отель", md)
        self.assertNotIn("26 000 ₸", md)
        self.assertNotIn("Алматы", md)

    def test_export_comparison_xlsx_normalizes_non_unit_weights(self):
        from app.travel_module import (
            Criterion,
            OptionItem,
            SmartChoiceMatrix,
            export_comparison_xlsx,
        )

        # Weights sum to 0.8 (not 1.0)
        c1 = Criterion(key="perf", label="Скорость", weight=0.4)
        c2 = Criterion(key="dx", label="Удобство", weight=0.4)
        opt = OptionItem(
            id="opt_1",
            name="FastAPI",
            price_val=0.0,
            price_label="Open Source",
            rating=4.9,
            scores={"perf": 8.0, "dx": 6.0},
            pros=["Быстрый"],
            cons=["Нужен ASGI"],
            badge="Топ",
        )
        matrix = SmartChoiceMatrix(
            matrix_id="normtest",
            title="Сравнение фреймворков",
            category="general",
            criteria=[c1, c2],
            options=[opt],
            verdict="FastAPI лидирует.",
            winner_id="opt_1",
        )

        expected_score = matrix.calculate_total_score(opt)  # (8*0.4 + 6*0.4) / 0.8 = 7.0
        self.assertEqual(expected_score, 7.0)

        xlsx_bytes = export_comparison_xlsx(matrix)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        ws = wb["Матрица сравнения"]

        # Row 5, last column (col 7 = G): E5=8.0, F5=6.0 -> =(E5*0.4+F5*0.4)/0.8
        formula = str(ws.cell(row=5, column=7).value)
        self.assertTrue(formula.startswith("="))
        self.assertIn("/0.8", formula)

        # Evaluate formula numerically using cell values
        e5 = float(ws["E5"].value)
        f5 = float(ws["F5"].value)
        computed = eval(
            formula.lstrip("=").replace("E5", str(e5)).replace("F5", str(f5)),
            {"__builtins__": {}},
            {},
        )
        self.assertEqual(round(computed, 2), expected_score)


if __name__ == "__main__":
    unittest.main()
