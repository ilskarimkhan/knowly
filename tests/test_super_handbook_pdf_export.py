"""Unit and integration tests for Publishing-Grade PDF Study Guide & Exam Handbook engine."""

import io
import unittest

import pypdf

from app.document_export import export_pdf, export_super_handbook_pdf
from app.handbook_schema import (
    ExamSimulator,
    ExamSpecItem,
    ExpressCheckQuestion,
    FormulaItem,
    FormulaVariable,
    HandbookMetadata,
    HandbookSection,
    MultipleChoiceQuestion,
    SolutionStep,
    StructuredQuestion,
    SubjectCategory,
    SubQuestion,
    SuperHandbookSchema,
    TrilingualTerm,
    WorkedExample,
)
from app.study_notes import generate_fallback_super_handbook


class TestSuperHandbookPDFExport(unittest.TestCase):
    """Verifies the publishing-grade PDF generation, layout, typography, and pedagogical components."""

    def setUp(self):
        self.handbook = SuperHandbookSchema(
            metadata=HandbookMetadata(
                title="Физика 10 · 1-тоқсан · ТЖБ-ға дайындық",
                subtitle="Қысқа оқулық және ТЖБ-ға (СОЧ) дайындық кешені",
                subject=SubjectCategory.PHYSICS,
                grade=10,
                term=1,
                exam_type="ТЖБ (СОЧ)",
                target_tags=["#Кинематика", "#Динамика", "#Гравитация"],
            ),
            study_guide_tips=[
                "Әр бөлімді мұқият оқып, формулалардың қорытылуын жатқа жазыңыз.",
                "Есептерде ХБЖ (СИ) өлшем бірліктерін тексеруді ұмытпаңыз.",
            ],
            exam_spec_map=[
                ExamSpecItem(
                    objective_code="10.1.1.1",
                    description_kz="Түзусызықты бірқалыпты және айнымалы қозғалыс теңдеулерін қолдану",
                    description_ru="Применение уравнений прямолинейного движения",
                    cognitive_level="Қолдану",
                    question_ref="№1",
                    section_ref="Бөлім 1",
                    max_points=2,
                )
            ],
            sections=[
                HandbookSection(
                    section_number="1",
                    objective_code="10.1.1.1",
                    title="Кинематика негіздері мен үдеу",
                    definitions=[
                        {
                            "term": "Үдеу",
                            "definition": "Жылдамдықтың өзгеру шапшаңдығын сипаттайтын векторлық шама. Өлшем бірлігі: м/с².",
                        }
                    ],
                    theory_text_md="Түзусызықты теңайнымалы қозғалыс кезінде үдеу тұрақты болады: a = const.",
                    formulas=[
                        FormulaItem(
                            name="Жылдамдық теңдеуі",
                            latex=r"v = v_0 + at",
                            explanation="Кез келген уақыт мезетіндегі жылдамдық",
                            variables=[
                                FormulaVariable(symbol="v", name_kz="соңғы жылдамдық", unit="м/с")
                            ],
                        )
                    ],
                    key_laws_and_rules=["Еркін түсу кезінде үдеу g ≈ 9.8 м/с² болады."],
                    pitfalls_and_traps=["Тежелу кезінде а үдеу таңбасы теріс таңбаланады!"],
                    worked_examples=[
                        WorkedExample(
                            example_id="1.1",
                            title="Типтік есеп: Лақтырылған дене қозғалысы",
                            problem_statement="Бастапқы жылдамдығы 20 м/с дене 5 с ішінде тоқтады.",
                            solution_steps=[
                                SolutionStep(
                                    step_number=1,
                                    description="Үдеу формуласын қолдану: a = (v - v0) / t",
                                    formula_latex=r"a = \frac{v - v_0}{t}",
                                    allocated_marks=1,
                                    grading_descriptor="Формуланы таңдады",
                                ),
                                SolutionStep(
                                    step_number=2,
                                    description="Мәндерін қойып есептеу: a = (0 - 20) / 5 = -4 м/с²",
                                    formula_latex=r"a = -4\text{ м/с}^2",
                                    allocated_marks=1,
                                    grading_descriptor="Есептеуді дұрыс жүргізді",
                                ),
                            ],
                            final_answer="-4 м/с²",
                            total_marks=2,
                        )
                    ],
                    self_check_questions=[
                        ExpressCheckQuestion(
                            question="Үдеу нөлге тең болса қозғалыс қандай?",
                            correct_answer="Түзусызықты бірқалыпты",
                        )
                    ],
                )
            ],
            exam_simulator=ExamSimulator(
                exam_title="1-тоқсандық ТЖБ бақылау нұсқасы (35 балл)",
                duration_minutes=80,
                total_marks=35,
                passing_score=20,
                section_a_mcq=[
                    MultipleChoiceQuestion(
                        number=1,
                        objective_code="10.1.1.1",
                        text="Үдеудің өлшем бірлігі қандай?",
                        options={"A": "м/с", "B": "м/с²", "C": "м·с", "D": "км/сағ"},
                        correct_option="B",
                        explanation="м/с²",
                        mark=1,
                    )
                ],
                section_b_structured=[
                    StructuredQuestion(
                        number=2,
                        objective_code="10.1.1.1",
                        context_text="Дене 4 м/с² үдеумен түзусызықты теңүдемелі қозғалады.",
                        sub_questions=[
                            SubQuestion(
                                sub_label="a)",
                                text="3 секундтан кейінгі жылдамдығын табыңыз.",
                                allocated_marks=1,
                                criteria=["Жылдамдық формуласын жазды"],
                                model_answer="v = 12 м/с",
                            )
                        ],
                        total_marks=1,
                    )
                ],
            ),
            trilingual_glossary=[
                TrilingualTerm(
                    kz="Жылдамдық", ru="Скорость", en="Velocity", definition="Қозғалыс шапшаңдығы"
                )
            ],
        )

    def test_super_handbook_pdf_generation(self):
        """Validates that export_super_handbook_pdf generates a multi-page PDF with correct structure."""
        pdf_bytes = export_super_handbook_pdf(self.handbook)
        self.assertGreater(len(pdf_bytes), 20000)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 3)

        # Cover page text inspection
        p1_text = reader.pages[0].extract_text()
        self.assertIn("ФИЗИКА", p1_text)
        self.assertIn("10-СЫНЫП", p1_text)

        # Check section text
        full_text = "".join([p.extract_text() for p in reader.pages])
        self.assertIn("Кинематика", full_text)
        self.assertIn("Үдеу", full_text)
        self.assertTrue("есте сақта" in full_text.lower())
        self.assertTrue("жиі қате" in full_text.lower())
        self.assertTrue("мысал" in full_text.lower() or "типтік есеп" in full_text.lower())
        self.assertIn("балл", full_text.lower())

    def test_fallback_generator_physics(self):
        """Verifies deterministic fallback handbook generation for Physics."""
        hb = generate_fallback_super_handbook("Лақтырылған денелер", "Физика")
        self.assertEqual(hb.metadata.subject, SubjectCategory.PHYSICS)
        self.assertGreaterEqual(len(hb.sections), 2)
        self.assertIsNotNone(hb.exam_simulator)
        self.assertGreaterEqual(len(hb.trilingual_glossary), 4)

        pdf_bytes = export_super_handbook_pdf(hb)
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 3)

    def test_fallback_generator_biology(self):
        """Verifies deterministic fallback handbook generation for Biology."""
        hb = generate_fallback_super_handbook("Аминқышқылдары мен ферменттер", "Биология")
        self.assertEqual(hb.metadata.subject, SubjectCategory.BIOLOGY)
        self.assertGreaterEqual(len(hb.sections), 2)

        pdf_bytes = export_super_handbook_pdf(hb)
        self.assertGreater(len(pdf_bytes), 25000)
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 4)

    def test_legacy_export_pdf_auto_upgrade(self):
        """Verifies that legacy export_pdf automatically upgrades flat dictionary into rich visual PDF."""
        legacy_notes = {
            "title": "Кванттық физика негіздері",
            "subject": "Физика",
            "formulas": [r"E = h\nu", r"p = \frac{h}{\lambda}"],
            "summary": (
                "📌 **Анықтама:** Фотон — жарықтың элементар бөлшегі.\n\n"
                "💡 **Есте сақта!** Фотонның тыныштық массасы нөлге тең.\n\n"
                "⚠️ **Жиі қате:** Жарық жиілігі мен толқын ұзындығының байланысын шатастыру.\n\n"
                "✍️ **Мысал:** Жиілігі 5·10¹⁴ Гц жарық фотонының энергиясын есептеңіз."
            ),
            "cards": [
                {"q": "Фотонның тыныштық массасы неге тең?", "a": "0 (нөлге тең)."},
                {"q": "Планк тұрақтысының мәні қандай?", "a": "6.63 · 10⁻³⁴ Дж·с."},
            ],
        }
        pdf_bytes = export_pdf(legacy_notes)
        self.assertGreater(len(pdf_bytes), 20000)
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 2)

    def test_generate_study_artifact_tool_pdf(self):
        """Verifies end-to-end PDF generation through GenerateStudyArtifactTool."""
        import asyncio

        from app.agentic_engine import GenerateStudyArtifactTool

        tool = GenerateStudyArtifactTool()
        statuses = []

        async def _mock_status(msg):
            statuses.append(msg)

        res = asyncio.run(
            tool.execute(
                {"topic": "Лақтырылған денелер", "format": "pdf", "subject": "Физика"},
                user_id="test_user_handbook_1",
                on_status=_mock_status,
            )
        )
        self.assertTrue(res.is_success)
        self.assertIsNotNone(res.file_bytes)
        self.assertGreater(len(res.file_bytes), 25000)
        self.assertTrue(res.filename.endswith(".pdf"))
        self.assertTrue(res.filename.startswith("Oqulyq_"))
        self.assertGreaterEqual(len(statuses), 1)

        reader = pypdf.PdfReader(io.BytesIO(res.file_bytes))
        self.assertGreaterEqual(len(reader.pages), 4)


if __name__ == "__main__":
    unittest.main()
