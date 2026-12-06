"""app/block_schema.py — Unified Catalog of 17 Typed Content Blocks for Academic Handbooks.

Implements a resilient Pydantic v2 Discriminated Union (`ContentBlock` on `type`)
aligned 1:1 with `app/prompts.py`, `app/handbook_pipeline.py`, and `app/templates/handbook.html`,
with automatic pre-validators coercing common LLM synonym keys.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

ALL_BLOCK_TYPES: tuple[str, ...] = (
    "prose",
    "definition_list",
    "formula_card",
    "theorem_proof",
    "worked_example",
    "timeline",
    "event_card",
    "cause_effect_chain",
    "primary_source",
    "comparison_table",
    "infographic_layers",
    "infographic_bars",
    "infographic_cycle",
    "key_takeaways",
    "common_traps",
    "visual_slot",
    "self_check",
)

BlockTypeLiteral = Literal[
    "prose",
    "definition_list",
    "formula_card",
    "theorem_proof",
    "worked_example",
    "timeline",
    "event_card",
    "cause_effect_chain",
    "primary_source",
    "comparison_table",
    "infographic_layers",
    "infographic_bars",
    "infographic_cycle",
    "key_takeaways",
    "common_traps",
    "visual_slot",
    "self_check",
]


# 1. prose
class ProseBlock(BaseModel):
    type: Literal["prose"] = "prose"
    subheading: str = ""
    paragraphs: list[str] = Field(default_factory=list, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("paragraphs"):
                raw = (
                    d.get("body") or d.get("text") or d.get("content") or d.get("explanation") or ""
                )
                if isinstance(raw, list):
                    d["paragraphs"] = [str(x).strip() for x in raw if str(x).strip()]
                elif str(raw).strip():
                    d["paragraphs"] = [p.strip() for p in str(raw).split("\n\n") if p.strip()]
        return d


# 2. definition_list
class DefinitionEntry(BaseModel):
    term: str
    definition: str


class DefinitionListBlock(BaseModel):
    type: Literal["definition_list"] = "definition_list"
    title: str = ""
    items: list[DefinitionEntry] = Field(default_factory=list, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("items") and d.get("definitions"):
            d = dict(d)
            d["items"] = d["definitions"]
        return d


# 3. formula_card
class FormulaCardBlock(BaseModel):
    type: Literal["formula_card"] = "formula_card"
    name: str
    latex: str
    variables: list[str] = Field(default_factory=list)
    domain_note: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("domain_note") and d.get("meaning"):
                d["domain_note"] = str(d["meaning"])
            if isinstance(d.get("variables"), str):
                d["variables"] = [d["variables"]] if d["variables"].strip() else []
        return d


# 4. theorem_proof
class TheoremProofBlock(BaseModel):
    type: Literal["theorem_proof"] = "theorem_proof"
    title: str
    statement: str
    proof_steps: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("statement") and d.get("formulation"):
                d["statement"] = str(d["formulation"])
            if not d.get("proof_steps") and d.get("proof"):
                raw_p = d["proof"]
                d["proof_steps"] = (
                    [str(x) for x in raw_p]
                    if isinstance(raw_p, list)
                    else [ln.strip() for ln in str(raw_p).splitlines() if ln.strip()]
                )
        return d


# 5. worked_example
class WorkedStep(BaseModel):
    action: str
    math: str = ""
    point_award: int = 1

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if "point_award" not in d and "points" in d:
                d["point_award"] = int(d["points"] or 1)
            if not d.get("action") and d.get("description"):
                d["action"] = str(d["description"])
        return d


class WorkedExampleBlock(BaseModel):
    type: Literal["worked_example"] = "worked_example"
    title: str
    example_kind: Literal["calculation", "case_analysis", "source_analysis", "code_walkthrough"] = (
        "case_analysis"
    )
    points: int = 3
    problem: str
    steps: list[WorkedStep] = Field(default_factory=list, min_length=1)
    final_answer: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if "example_kind" not in d and "mode" in d:
                d["example_kind"] = d["mode"]
            if d.get("example_kind") not in (
                "calculation",
                "case_analysis",
                "source_analysis",
                "code_walkthrough",
            ):
                d["example_kind"] = "case_analysis"
            if "points" not in d and "total_points" in d:
                d["points"] = int(d["total_points"] or 3)
        return d


# 6. timeline
class TimelineEventItem(BaseModel):
    date: str
    title: str
    significance: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("date"):
                d["date"] = str(d.get("year") or d.get("period") or "")
            if not d.get("significance"):
                d["significance"] = str(
                    d.get("summary") or d.get("desc") or d.get("description") or ""
                )
        return d


class TimelineBlock(BaseModel):
    type: Literal["timeline"] = "timeline"
    title: str = "Хронология ключевых этапов"
    events: list[TimelineEventItem] = Field(default_factory=list, min_length=1)


# 7. event_card
class EventCardBlock(BaseModel):
    type: Literal["event_card"] = "event_card"
    title: str
    date: str = ""
    actors: list[str] = Field(default_factory=list)
    summary: str
    outcome: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("date") and d.get("date_or_period"):
                d["date"] = str(d["date_or_period"])
            if not d.get("actors") and d.get("participants"):
                p = d["participants"]
                d["actors"] = (
                    p
                    if isinstance(p, list)
                    else [x.strip() for x in str(p).split(",") if x.strip()]
                )
            if not d.get("summary"):
                d["summary"] = str(
                    d.get("what_happened") or d.get("description") or d.get("cause") or ""
                )
            if not d.get("outcome"):
                d["outcome"] = str(d.get("consequence") or d.get("significance") or "")
        return d


# 8. cause_effect_chain
class CauseEffectLink(BaseModel):
    cause: str
    mechanism: str = ""
    effect: str


class CauseEffectChainBlock(BaseModel):
    type: Literal["cause_effect_chain"] = "cause_effect_chain"
    title: str = "Причинно-следственный механизм"
    links: list[CauseEffectLink] = Field(default_factory=list, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("links") and isinstance(d.get("steps"), list):
                steps = d["steps"]
                links = []
                for s in steps:
                    if isinstance(s, dict):
                        if s.get("cause") and s.get("effect"):
                            links.append(s)
                        else:
                            links.append(
                                {
                                    "cause": str(s.get("stage") or s.get("trigger") or ""),
                                    "mechanism": str(s.get("detail") or s.get("mechanism") or ""),
                                    "effect": str(d.get("final_outcome") or s.get("outcome") or ""),
                                }
                            )
                d["links"] = links
        return d


# 9. primary_source
class PrimarySourceBlock(BaseModel):
    type: Literal["primary_source"] = "primary_source"
    source_title: str
    author_or_origin: str = ""
    year: str = ""
    excerpt: str
    analysis_questions: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("source_title") and d.get("title"):
                d["source_title"] = str(d["title"])
            if not d.get("author_or_origin") and d.get("author_and_date"):
                d["author_or_origin"] = str(d["author_and_date"])
            if not d.get("excerpt"):
                d["excerpt"] = str(d.get("quote_text") or d.get("quote") or d.get("text") or "")
            if not d.get("analysis_questions") and d.get("takeaway"):
                d["analysis_questions"] = [str(d["takeaway"])]
        return d


# 10. comparison_table
class ComparisonTableBlock(BaseModel):
    type: Literal["comparison_table"] = "comparison_table"
    title: str = ""
    headers: list[str] = Field(..., min_length=2)
    rows: list[list[str]] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and isinstance(d.get("rows"), list):
            d = dict(d)
            d["rows"] = [[str(c) for c in r] for r in d["rows"] if isinstance(r, list)]
        return d


# 11. infographic_layers
class LayerEntry(BaseModel):
    name: str
    range_label: str = ""
    key_metric: str = ""
    description: str

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("range_label"):
                d["range_label"] = str(d.get("range") or d.get("bounds") or "")
            if not d.get("key_metric"):
                d["key_metric"] = str(d.get("metric") or d.get("temp") or d.get("value") or "")
            if not d.get("description"):
                d["description"] = str(d.get("desc") or "")
        return d


class InfographicLayersBlock(BaseModel):
    type: Literal["infographic_layers"] = "infographic_layers"
    title: str
    layers: list[LayerEntry] = Field(..., min_length=1)


# 12. infographic_bars
class BarEntry(BaseModel):
    label: str
    value: float
    note: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("note"):
                d["note"] = str(d.get("description") or d.get("desc") or "")
            raw_v = d.get("value", 0)
            if isinstance(raw_v, str):
                m = re.search(r"[-+]?\d+(?:[\.,]\d+)?", raw_v)
                d["value"] = float(m.group(0).replace(",", ".")) if m else 10.0
        return d


class InfographicBarsBlock(BaseModel):
    type: Literal["infographic_bars"] = "infographic_bars"
    title: str
    unit: str = "%"
    bars: list[BarEntry] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("bars") and d.get("items"):
            d = dict(d)
            d["bars"] = d["items"]
        return d


# 13. infographic_cycle
class CycleStageEntry(BaseModel):
    stage: str
    detail: str

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("stage"):
                d["stage"] = str(d.get("title") or d.get("name") or "")
            if not d.get("detail"):
                d["detail"] = str(d.get("description") or d.get("desc") or "")
        return d


class InfographicCycleBlock(BaseModel):
    type: Literal["infographic_cycle"] = "infographic_cycle"
    title: str
    stages: list[CycleStageEntry] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("stages") and d.get("steps"):
            d = dict(d)
            d["stages"] = d["steps"]
        return d


# 14. key_takeaways
class KeyTakeawaysBlock(BaseModel):
    type: Literal["key_takeaways"] = "key_takeaways"
    title: str = "Ключевые выводы"
    bullets: list[str] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("bullets"):
            d = dict(d)
            d["bullets"] = d.get("points") or d.get("items") or []
        return d


# 15. common_traps
class TrapEntry(BaseModel):
    mistake: str
    correction: str


class CommonTrapsBlock(BaseModel):
    type: Literal["common_traps"] = "common_traps"
    title: str = "Типичные ошибки и ловушки"
    traps: list[TrapEntry] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("traps") and d.get("items"):
            d = dict(d)
            d["traps"] = d["items"]
        return d


# 16. visual_slot
class VisualSlotBlock(BaseModel):
    type: Literal["visual_slot"] = "visual_slot"
    visual_id: str
    layout: Literal["wide", "split_right"] = "wide"
    discussion: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict):
            d = dict(d)
            if not d.get("discussion") and d.get("commentary"):
                d["discussion"] = str(d["commentary"])
            if d.get("layout") not in ("wide", "split_right"):
                raw_l = str(d.get("layout", "")).lower()
                d["layout"] = "split_right" if ("split" in raw_l or "square" in raw_l) else "wide"
        return d


# 17. self_check
class SelfCheckQuestion(BaseModel):
    q_id: str = ""
    question: str
    hint: str = ""
    answer: str

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("q_id") and d.get("id"):
            d = dict(d)
            d["q_id"] = str(d["id"])
        return d


class SelfCheckBlock(BaseModel):
    type: Literal["self_check"] = "self_check"
    questions: list[SelfCheckQuestion] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, d: Any) -> Any:
        if isinstance(d, dict) and not d.get("questions") and d.get("items"):
            d = dict(d)
            d["questions"] = d["items"]
        return d


ContentBlock = Annotated[
    ProseBlock
    | DefinitionListBlock
    | FormulaCardBlock
    | TheoremProofBlock
    | WorkedExampleBlock
    | TimelineBlock
    | EventCardBlock
    | CauseEffectChainBlock
    | PrimarySourceBlock
    | ComparisonTableBlock
    | InfographicLayersBlock
    | InfographicBarsBlock
    | InfographicCycleBlock
    | KeyTakeawaysBlock
    | CommonTrapsBlock
    | VisualSlotBlock
    | SelfCheckBlock,
    Field(discriminator="type"),
]


class TrilingualTerm(BaseModel):
    kz: str
    ru: str
    en: str


class ChapterDocument(BaseModel):
    """Flexible block-based chapter composed dynamically from the 17-block catalog."""

    chapter_num: int = 1
    objective_code: str = ""
    title: str
    learning_goal: str = ""
    subtopics: list[str] = Field(default_factory=list)
    blocks: list[ContentBlock] = Field(default_factory=list)
    glossary_terms: list[TrilingualTerm] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _unwrap_and_clean_blocks(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        d = dict(data)
        for wrap_key in ("chapter", "chapter_document", "data", "result"):
            if wrap_key in d and isinstance(d[wrap_key], dict) and "blocks" not in d:
                d = dict(d[wrap_key])
                break
        if not d.get("learning_goal") and d.get("goal"):
            d["learning_goal"] = str(d["goal"])
        if isinstance(d.get("blocks"), list):
            valid_blocks = []
            alias_map = {
                "text": "prose",
                "paragraph": "prose",
                "definitions": "definition_list",
                "formula": "formula_card",
                "proof": "theorem_proof",
                "example": "worked_example",
                "table": "comparison_table",
                "layers": "infographic_layers",
                "bars": "infographic_bars",
                "cycle": "infographic_cycle",
                "remember": "key_takeaways",
                "traps": "common_traps",
                "figure": "visual_slot",
                "image": "visual_slot",
                "quiz": "self_check",
            }
            for raw_b in d["blocks"]:
                if not isinstance(raw_b, dict):
                    continue
                b = dict(raw_b)
                b_type = str(b.get("type", "")).strip().lower()
                b_type = alias_map.get(b_type, b_type)
                if b_type in ALL_BLOCK_TYPES:
                    b["type"] = b_type
                    valid_blocks.append(b)
            d["blocks"] = valid_blocks
        if isinstance(d.get("glossary_terms"), list):
            clean_g = []
            for g in d["glossary_terms"]:
                if isinstance(g, dict) and g.get("kz") and g.get("ru") and g.get("en"):
                    clean_g.append(g)
            d["glossary_terms"] = clean_g
        return d
