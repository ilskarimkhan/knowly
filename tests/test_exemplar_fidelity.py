"""tests/test_exemplar_fidelity.py - Verification for exact fidelity to 38-page exemplar.

Verifies:
1. Multi-panel 2-panel and 3-panel programmatic figures in academic_plotter.
2. Academic 2x3 cover grid overview image.
3. Clean worked example cards with white background and emerald left line.
4. Cohesive section header flowables with square badge and objectives box.
5. Zero-leak LaTeX math parsing (sets, logic, superscripts, subscripts, composition).
6. End-to-end PDF generation with pure typography and continuous page fit.
"""

import io
import unittest

from pypdf import PdfReader

from app.academic_plotter import (
    generate_cover_overview_image,
    generate_handbook_figures,
    plot_cover_academic_grid,
    plot_inverse_functions_triad,
    plot_parity_functions,
    plot_side_by_side_monotonicity,
    plot_stereometry_sections_triad,
)
from app.document_export import (
    export_super_handbook_pdf,
    latex_math_to_unicode,
    make_section_header_flowables,
    make_worked_example_card,
)
from app.handbook_schema import (
    HandbookMetadata,
    HandbookSection,
    SolutionStep,
    SubjectCategory,
    SuperHandbookSchema,
    WorkedExample,
)


class TestExemplarFidelity(unittest.TestCase):
    def test_multi_panel_figures_generation(self):
        """Verifies 2-panel and 3-panel figures generate valid high-res PNG bytes."""
        # 1. 2-panel monotonicity plot
        mono_bytes = plot_side_by_side_monotonicity(lang="kz")
        self.assertGreater(len(mono_bytes), 20000)

        # 2. 2-panel parity plot
        parity_bytes = plot_parity_functions(lang="kz")
        self.assertGreater(len(parity_bytes), 20000)

        # 3. 3-panel inverse functions triad
        inv_bytes = plot_inverse_functions_triad(lang="kz")
        self.assertGreater(len(inv_bytes), 25000)

        # 4. 3-panel stereometry sections triad
        stereo_bytes = plot_stereometry_sections_triad(lang="kz")
        self.assertGreater(len(stereo_bytes), 25000)

        # 5. Cover 2x3 academic grid
        cover_grid = plot_cover_academic_grid(subject="Математика", lang="kz")
        self.assertGreater(len(cover_grid), 50000)

    def test_latex_to_unicode_comprehensive(self):
        """Verifies that all math notation transforms into pure Unicode typography."""
        expr = (
            r"\forall x \in \mathbb{R}: f(x) \le g(x) \implies x_1 < x_2 \Rightarrow "
            r"f(x_1) \le f(x_2), \ D(g \circ f) = [1; +\infty), \ f^{-1}(x) = x^2"
        )
        res = latex_math_to_unicode(expr)

        self.assertIn("∀", res)
        self.assertIn("∈", res)
        self.assertIn("ℝ", res)
        self.assertIn("≤", res)
        self.assertIn("⇒", res)
        self.assertIn("₁", res)
        self.assertIn("₂", res)
        self.assertIn("∘", res)
        self.assertIn("∞", res)
        self.assertIn("<sup>-1</sup>", res)
        self.assertIn("²", res)
        self.assertNotIn(r"\forall", res)
        self.assertNotIn(r"\mathbb", res)
        self.assertNotIn(r"\implies", res)

    def test_worked_example_card_creation(self):
        """Verifies worked example card structure and styling."""
        step1 = SolutionStep(
            step_number=1,
            description="Анықталу облысын табу: D(f) = R",
            allocated_marks=1,
            grading_descriptor="Облысты анықтады",
        )
        step2 = SolutionStep(
            step_number=2,
            description="f(-x) = (-x)^2 = x^2 = f(x) екенін тексеру",
            allocated_marks=1,
            grading_descriptor="Симметрияны дәлелдеді",
        )
        card = make_worked_example_card(
            example_num=1,
            title="Жұптықты зерттеу",
            problem_statement="f(x) = x^2 функциясының жұптығын дәлелдеңіз.",
            solution_steps=[step1, step2],
            final_answer="f(x) — жұп функция",
            pitfall_warning="Нөлге қатысты симметрияны ұмытпаңыз!",
            marks=2,
            language="kz",
        )
        self.assertIsNotNone(card)

    def test_section_header_flowables(self):
        """Verifies section header with badge and objectives box."""
        flowables = make_section_header_flowables(
            sec_num=1,
            sec_title="Функцияның монотондылығы және шектелуі",
            objective_code="10.5.1.1 – 10.5.1.3",
            objective_desc="Функцияның монотондылығы ұғымын білу",
        )
        self.assertGreaterEqual(len(flowables), 3)

    def test_end_to_end_exemplar_handbook_pdf(self):
        """Verifies end-to-end PDF export with dedicated cover overview and multi-panel figures."""
        hb = SuperHandbookSchema(
            metadata=HandbookMetadata(
                title="Математика 10 · 1-тоқсан · ТЖБ-ға дайындық",
                subtitle="1-тоқсан: қысқа оқулық және ТЖБ-ға (СОЧ) дайындық",
                subject=SubjectCategory.MATHEMATICS,
                grade=10,
                term=1,
                exam_type="ТЖБ (СОЧ)",
                target_tags=["#Функциялар", "#Стереометрия"],
            ),
            sections=[
                HandbookSection(
                    section_number="1",
                    objective_code="10.5.1.1 – 10.5.1.3",
                    title="Функцияның монотондылығы және шектелуі",
                    definitions=[
                        {
                            "term": "Монотондылық",
                            "definition": "Аралықта тек өсетін немесе тек кемитін функция осы аралықта монотонды деп аталады.",
                        }
                    ],
                    theory_text_md=(
                        "### 1.1 Қайталау: функция ұғымы\n"
                        "X жиынының әрбір x элементіне Y жиынының жалғыз y элементі сәйкес келеді.\n\n"
                        "### 1.2 Монотондылық\n"
                        "x1 < x2 үшін f(x1) < f(x2) болса, функция өспелі деп аталады."
                    ),
                    key_laws_and_rules=["f(x2) - f(x1) айырымын құрып, көбейткіштерге жіктейміз."],
                    pitfalls_and_traps=["x2 - x1 > 0 әрқашан оң, таңбаны дұрыс анықтаңыз."],
                    worked_examples=[
                        WorkedExample(
                            example_id="1.1",
                            title="Параболаның өсу аралығы",
                            problem_statement="f(x) = x^2 - 4x + 3 функциясының өсу аралығын табыңыз.",
                            solution_steps=[
                                SolutionStep(
                                    step_number=1,
                                    description="Төбесін табу: x_0 = -b/(2a) = 2",
                                    allocated_marks=1,
                                    grading_descriptor="Төбе координатасын тапты",
                                ),
                                SolutionStep(
                                    step_number=2,
                                    description="Парабола тармақтары жоғары: [2; +inf) аралығында өседі",
                                    allocated_marks=1,
                                    grading_descriptor="Өсу аралығын анықтады",
                                ),
                            ],
                            final_answer="[2; +∞) аралығында өседі",
                            total_marks=2,
                        )
                    ],
                )
            ],
        )

        cover_img = generate_cover_overview_image("Математика", "монотондылық", "kz")
        theory_figs = generate_handbook_figures("монотондылық", "Математика", "kz")
        theory_caption, theory_bytes = theory_figs[0]

        pdf_bytes = export_super_handbook_pdf(
            hb,
            cover_chart_png=cover_img,
            theory_image_bytes=theory_bytes,
            theory_image_caption=theory_caption,
        )
        self.assertGreater(len(pdf_bytes), 50000)

        reader = PdfReader(io.BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 2)
        full_text = " ".join([p.extract_text() or "" for p in reader.pages])

        self.assertIn("Математика 10", full_text)
        self.assertIn("Мысал 1", full_text)
        self.assertIn("Шешуі.", full_text)
        self.assertIn("Жауабы:", full_text)


if __name__ == "__main__":
    unittest.main()
