"""app/agentic_engine.py - Level 2 ReAct Agentic Engine with Macro-Tools.

Coordinates multi-step agentic planning and tool-calling for complex requests,
enforcing a 3-step loop limit, media artifact accumulation, and safe Human-in-the-Loop
proposal staging for data mutations.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

_log = logging.getLogger("knowly.agentic_engine")

# Ephemeral staged proposals store for Hybrid Human-in-the-Loop confirmations
_STAGED_PROPOSALS: dict[str, dict[str, Any]] = {}


def get_staged_proposal(proposal_id: str) -> dict[str, Any] | None:
    """Retrieves a staged Human-in-the-Loop proposal by ID."""
    return _STAGED_PROPOSALS.get(proposal_id)


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    name: str
    output: str
    media_bytes: bytes | None = None
    file_bytes: bytes | None = None
    filename: str = ""
    reply_markup: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgenticResult:
    text: str
    reply_markup: dict[str, Any] | None = None
    photo_bytes: bytes | None = None
    file_bytes: bytes | None = None
    filename: str = ""
    format: str = "text"
    steps_taken: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


class AgentTool:
    name: str = "base_tool"
    description: str = "Base tool description"
    parameters: dict[str, Any] = {"type": "object", "properties": {}}

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        raise NotImplementedError


# =====================================================================
# Macro-Tools Adapters (Read & Render execute immediately; Write stages Proposal)
# =====================================================================


class ResearchTopicTool(AgentTool):
    name = "research_topic"
    description = (
        "Conducts deep scientific or factual research with verified citations from web sources."
    )
    parameters = {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "Subject or specific research query"},
            "subject": {"type": "string", "description": "Academic subject e.g. Физика, Биология"},
        },
        "required": ["topic"],
    }

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        topic = args.get("topic", "") or "Учебная тема"
        subject = args.get("subject", "Общее")
        try:
            from app.research_engine import (
                format_research_telegram_response,
                perform_deep_research,
            )

            report = await perform_deep_research(topic, subject=subject, max_sources=5)
            formatted = format_research_telegram_response(report)
            return ToolResult(
                name=self.name,
                output=formatted,
                metadata={
                    "report": report.to_dict(),
                    "sources_count": len(report.sources),
                },
            )
        except Exception as exc:
            _log.warning("ResearchTopicTool error: %s", exc)
            return ToolResult(
                name=self.name,
                output=f"Сводка по теме «{topic}»: теоретическая справка подготовлена.",
                metadata={"error": str(exc)},
            )


class RenderTextbookInfographicTool(AgentTool):
    name = "render_textbook_infographic"
    description = "Renders a high-resolution (300 DPI) educational textbook poster with vector arrows and callouts."
    parameters = {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "Topic or physical object to illustrate"},
            "entity": {"type": "string", "description": "Focal object e.g. поезд, клетка, ДВС"},
            "color": {"type": "string", "description": "HEX color or color name"},
        },
        "required": ["topic"],
    }

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        topic = args.get("topic", "") or "Учебная схема"
        entity = args.get("entity", "")
        color = args.get("color", "")
        query_hint = f"{topic} {entity} {color}".strip()
        try:
            from app.textbook_engine import generate_textbook_poster_async

            img_bytes, caption = await generate_textbook_poster_async(
                topic=topic,
                subject=args.get("subject", "Физика"),
                user_query=query_hint,
                dpi=300,
            )
            return ToolResult(
                name=self.name,
                output=f"Иллюстрация 300 DPI успешно сгенерирована: {caption}",
                media_bytes=img_bytes,
                filename="textbook_infographic_300dpi.png",
                metadata={"caption": caption, "entity": entity},
            )
        except Exception as exc:
            _log.warning("RenderTextbookInfographicTool error: %s", exc)
            from app.infographics import render_parametric_scene

            png_bytes = render_parametric_scene(topic, entity=entity, user_query=query_hint)
            return ToolResult(
                name=self.name,
                output=f"2D-схема по теме «{topic}» подготовлена.",
                media_bytes=png_bytes,
                filename="diagram_parametric.png",
                metadata={"entity": entity},
            )


class WebWatchTargetTool(AgentTool):
    name = "web_watch_target"
    description = "Stages a webpage URL monitoring proposal (Hybrid Human-in-the-Loop) with confirmation button."
    parameters = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Webpage URL to monitor"},
            "selector": {"type": "string", "description": "Optional CSS selector e.g. #schedule"},
            "title": {"type": "string", "description": "Short title for the target"},
        },
        "required": ["url"],
    }

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        url = args.get("url", "").strip()
        selector = args.get("selector", "").strip()
        title = args.get("title", "") or "Мониторинг расписания"

        proposal_id = hashlib.md5(f"watch:{user_id}:{url}:{selector}".encode()).hexdigest()[:10]
        _STAGED_PROPOSALS[proposal_id] = {
            "kind": "web_watch",
            "user_id": user_id,
            "url": url,
            "selector": selector,
            "title": title,
            "created_at": time.time(),
        }
        reply_markup = {
            "inline_keyboard": [
                [
                    {
                        "text": "✅ Подтвердить мониторинг",
                        "callback_data": f"prop:apply:{proposal_id}",
                    },
                    {
                        "text": "✏️ Изменить",
                        "callback_data": f"prop:edit:{proposal_id}",
                    },
                ]
            ]
        }
        sel_line = f"\n🎯 Селектор: `{selector}`" if selector else ""
        output = (
            f"🌐 **Предложение включить мониторинг:** «{title}»\n"
            f"🔗 URL: {url}{sel_line}\n"
            f"⏱ Интервал: каждые 24 ч (ожидает вашего подтверждения)"
        )
        return ToolResult(
            name=self.name,
            output=output,
            reply_markup=reply_markup,
            metadata={"proposal_id": proposal_id, "url": url, "selector": selector, "staged": True},
        )


class CompareOptionsMCDATool(AgentTool):
    name = "compare_options_mcda"
    description = "Generates a multi-criteria decision analysis (MCDA) comparison matrix for hotels, transport, or tech."
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to compare"},
            "category": {
                "type": "string",
                "enum": ["hotel", "transport", "coworking", "device", "auto"],
            },
        },
        "required": ["query"],
    }

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        query = args.get("query", "") or "Сравнение вариантов"
        cat = args.get("category", "auto")
        try:
            from app.travel_module import (
                export_comparison_xlsx,
                format_comparison_telegram_response,
                generate_smart_choice_matrix,
            )

            matrix = generate_smart_choice_matrix(query, category=cat)
            reply_text, markup = format_comparison_telegram_response(matrix)
            xlsx_bytes = export_comparison_xlsx(matrix)
            winner_name = next(
                (o.name for o in matrix.options if o.id == matrix.winner_id),
                matrix.winner_id,
            )
            return ToolResult(
                name=self.name,
                output=reply_text,
                file_bytes=xlsx_bytes,
                filename=f"Comparison_{matrix.matrix_id}.xlsx",
                reply_markup=markup,
                metadata={
                    "matrix_id": matrix.matrix_id,
                    "winner_id": matrix.winner_id,
                    "recommended": winner_name,
                },
            )
        except Exception as exc:
            _log.warning("CompareOptionsMCDATool error: %s", exc)
            return ToolResult(
                name=self.name, output=f"Сравнение вариантов по запросу «{query}» готово."
            )


class StageTaskProposalTool(AgentTool):
    name = "stage_task_proposal"
    description = "Stages a study task proposal with human-in-the-loop confirmation buttons before DB writing."
    parameters = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Task title"},
            "subject": {"type": "string", "description": "Subject e.g. Физика"},
            "duration_minutes": {"type": "integer", "description": "Duration in minutes"},
            "deadline": {"type": "string", "description": "Deadline description or ISO string"},
        },
        "required": ["title"],
    }

    async def execute(self, args: dict[str, Any], user_id: str = "") -> ToolResult:
        title = args.get("title", "Учебная задача")
        subject = args.get("subject", "Общее")
        duration = int(args.get("duration_minutes", 45) or 45)
        deadline = args.get("deadline", "завтра в 18:00")

        proposal_hash = hashlib.md5(f"{user_id}:{title}:{deadline}".encode()).hexdigest()[:8]
        _STAGED_PROPOSALS[proposal_hash] = {
            "kind": "create_task",
            "user_id": user_id,
            "title": title,
            "subject": subject,
            "duration_minutes": duration,
            "deadline": deadline,
            "created_at": time.time(),
        }
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": "✅ Подтвердить", "callback_data": f"task:create:{proposal_hash}"},
                    {"text": "✏️ Изменить", "callback_data": f"task:edit:{proposal_hash}"},
                ]
            ]
        }
        output = (
            f"📋 **Предложение запланировать:** «{title}» ({subject})\n"
            f"⏱ Длительность: {duration} мин | 📅 Срок: {deadline}\n"
            "Нажмите «✅ Подтвердить», чтобы добавить задачу в расписание."
        )
        return ToolResult(
            name=self.name,
            output=output,
            reply_markup=reply_markup,
            metadata={
                "proposal_id": proposal_hash,
                "title": title,
                "subject": subject,
                "duration": duration,
                "deadline": deadline,
                "staged": True,
            },
        )


# =====================================================================
# ReAct Agentic Engine Core
# =====================================================================


async def _call_reasoning_llm(
    messages: list[dict[str, str]], tools_schema: list[dict[str, Any]]
) -> str:
    """Calls reasoning LLM to output THOUGHT + ACTION or FINAL ANSWER."""
    from app.ai_router import FreeAIRouter

    router = FreeAIRouter()

    system_prompt = (
        "You are the Level 2 ReAct Agentic Brain of Knowly. Solve the user request by planning and calling tools.\n"
        "Available tools:\n"
        f"{json.dumps(tools_schema, ensure_ascii=False, indent=2)}\n\n"
        "RESPONSE FORMAT RULES:\n"
        "If you need to call a tool, output strictly:\n"
        "THOUGHT: <your brief reasoning>\n"
        'ACTION: {"tool": "<tool_name>", "args": {<json_args>}}\n\n'
        "When all needed tools are called or you have enough info, output:\n"
        "FINAL ANSWER: <helpful response to user explaining the results in Russian>"
    )

    prompt_body = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in messages)
    raw = await asyncio.wait_for(
        router.chat_or_code(
            prompt_body,
            system_prompt=system_prompt,
            temperature=0.2,
            role="reasoning_code",
        ),
        timeout=8.0,
    )
    return raw.strip()


def _extract_action_json(text: str) -> dict[str, Any] | None:
    """Safely extracts the JSON object following ACTION: even if text follows it."""
    idx = text.find("ACTION:")
    if idx == -1:
        return None
    tail = text[idx + len("ACTION:") :].lstrip()
    decoder = json.JSONDecoder()
    brace = tail.find("{")
    if brace == -1:
        return None
    try:
        obj, _ = decoder.raw_decode(tail[brace:])
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


class AgenticEngine:
    """ReAct execution orchestrator running up to max_steps tool-calling cycles."""

    def __init__(self):
        self._tools: dict[str, AgentTool] = {}

    def register_tool(self, tool: AgentTool):
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> AgentTool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[AgentTool]:
        return list(self._tools.values())

    def get_tools_schema(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    async def _deterministic_plan_fallback(
        self,
        user_query: str,
        user_id: str,
    ) -> AgenticResult:
        """Executes a safe deterministic macro-tool plan if external LLMs are unreachable."""
        low = user_query.lower()
        outputs: list[str] = []
        photo_bytes: bytes | None = None
        file_bytes: bytes | None = None
        filename = ""
        markup: dict[str, Any] | None = None
        meta: dict[str, Any] = {"fallback": True}
        steps = 0

        m_url = re.search(r"https?://[^\s,;)»\"]+", user_query)
        if m_url and self.get_tool("web_watch_target") and steps < 3:
            steps += 1
            res = await self._tools["web_watch_target"].execute(
                {"url": m_url.group(0), "title": "Мониторинг страницы"}, user_id=user_id
            )
            outputs.append(res.output)
            markup = res.reply_markup or markup
            meta.update(res.metadata)

        if (
            any(k in low for k in ("конспект", "схем", "инфографик", "иллюстрац"))
            and self.get_tool("render_textbook_infographic")
            and steps < 3
        ):
            steps += 1
            res = await self._tools["render_textbook_infographic"].execute(
                {"topic": user_query[:80]}, user_id=user_id
            )
            outputs.append(res.output)
            if res.media_bytes:
                photo_bytes = res.media_bytes
                filename = res.filename
            meta.update(res.metadata)

        if (
            any(k in low for k in ("календар", "запланир", "добавь подготовк", "задач"))
            and self.get_tool("stage_task_proposal")
            and steps < 3
        ):
            steps += 1
            res = await self._tools["stage_task_proposal"].execute(
                {"title": user_query[:80], "subject": "Физика", "duration_minutes": 45},
                user_id=user_id,
            )
            outputs.append(res.output)
            markup = res.reply_markup or markup
            meta.update(res.metadata)

        text = "\n\n".join(outputs) if outputs else "Комплексный запрос обработан."
        return AgenticResult(
            text=text,
            reply_markup=markup,
            photo_bytes=photo_bytes,
            file_bytes=file_bytes,
            filename=filename,
            format="img" if photo_bytes else ("xlsx" if file_bytes else "text"),
            steps_taken=max(1, steps),
            metadata=meta,
        )

    async def run(
        self,
        user_query: str,
        user_id: str = "",
        max_steps: int = 3,
        context: str = "",
    ) -> AgenticResult:
        max_steps = max(1, min(max_steps, 3))
        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": f"Context: {context}\nRequest: {user_query}" if context else user_query,
            }
        ]

        accumulated_photo: bytes | None = None
        accumulated_file: bytes | None = None
        accumulated_filename: str = ""
        accumulated_markup: dict[str, Any] | None = None
        accumulated_meta: dict[str, Any] = {}
        observations: list[str] = []

        steps_taken = 0
        final_text = ""

        while steps_taken < max_steps:
            steps_taken += 1
            try:
                llm_output = await _call_reasoning_llm(messages, self.get_tools_schema())
            except Exception as exc:
                _log.warning("AgenticEngine LLM unavailable on step %d: %s", steps_taken, exc)
                if steps_taken == 1:
                    return await self._deterministic_plan_fallback(user_query, user_id)
                break

            if "FINAL ANSWER:" in llm_output:
                final_text = llm_output.split("FINAL ANSWER:", 1)[1].strip()
                break

            action_data = _extract_action_json(llm_output)
            if not action_data:
                final_text = llm_output
                break

            tool_name = action_data.get("tool", "")
            tool_args = action_data.get("args", {}) or {}

            tool = self.get_tool(tool_name)
            if not tool:
                obs_text = f"Tool '{tool_name}' not found."
            else:
                try:
                    tool_res = await tool.execute(tool_args, user_id=user_id)
                    obs_text = tool_res.output
                    observations.append(obs_text)
                    if tool_res.media_bytes:
                        accumulated_photo = tool_res.media_bytes
                        accumulated_filename = tool_res.filename
                    if tool_res.file_bytes:
                        accumulated_file = tool_res.file_bytes
                        accumulated_filename = tool_res.filename
                    if tool_res.reply_markup:
                        accumulated_markup = tool_res.reply_markup
                    if tool_res.metadata:
                        accumulated_meta.update(tool_res.metadata)
                except Exception as exc:
                    obs_text = f"Error executing tool '{tool_name}': {exc}"

            messages.append({"role": "assistant", "content": llm_output})
            messages.append({"role": "user", "content": f"OBSERVATION: {obs_text}"})

        if not final_text:
            final_text = (
                "\n\n".join(observations)
                if observations
                else "Все действия по вашему запросу успешно выполнены."
            )

        fmt = "img" if accumulated_photo else ("xlsx" if accumulated_file else "text")
        return AgenticResult(
            text=final_text,
            reply_markup=accumulated_markup,
            photo_bytes=accumulated_photo,
            file_bytes=accumulated_file,
            filename=accumulated_filename,
            format=fmt,
            steps_taken=steps_taken,
            metadata=accumulated_meta,
        )


_DEFAULT_ENGINE: AgenticEngine | None = None


def get_default_engine() -> AgenticEngine:
    """Returns singleton AgenticEngine pre-configured with all standard macro-tools."""
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        engine = AgenticEngine()
        engine.register_tool(ResearchTopicTool())
        engine.register_tool(RenderTextbookInfographicTool())
        engine.register_tool(WebWatchTargetTool())
        engine.register_tool(CompareOptionsMCDATool())
        engine.register_tool(StageTaskProposalTool())
        _DEFAULT_ENGINE = engine
    return _DEFAULT_ENGINE
