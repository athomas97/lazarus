"""Interpret employee questions and look up parts in the shared inventory."""

import asyncio
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from orchestrator.context import Context

from .desk_info import (
    PRIVATE_REQUEST, TOPICS, DeskTopic, answer_desk_question, local_desk_topic, safe_question,
)
from .reuse_catalog import reuse_catalog

PARTS_MODEL = "nvidia/nemotron-3.5-lightning:free"
TODAY = re.compile(r"\b(today|same[- ]day|asap)\b", re.IGNORECASE)


class PartsSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    part: str | None = Field(default=None, min_length=1, max_length=80)
    make: str | None = Field(default=None, min_length=1, max_length=40)
    model: str | None = Field(default=None, min_length=1, max_length=40)
    year: int | None = Field(default=None, ge=1900, le=2100)
    needed_today: bool = False


class ChatContext(PartsSearch):
    draft_customer_id: str | None = Field(default=None, max_length=24)
    desk_topic: DeskTopic | None = None
    service_id: str | None = Field(default=None, pattern=r"^S\d{3,}$", max_length=16)
    drafting_update: bool = False
    draft_eta_days: int | None = Field(default=None, ge=0, le=90)


class PartsQuestionRoute(PartsSearch):
    intent: DeskTopic | Literal["parts", "help", "outside_scope"]


ROUTE_ANSWERS = {
    "help": (
        "I can look up parts, vehicles, lead status, repairs, approvals, dealerships, and suppliers, "
        "or summarize the morning briefing."
    ),
    "outside_scope": (
        "I can help with dealership work, like checking inventory, lead status, "
        "repair delays, and what needs approval."
    ),
}


class PartMatch(BaseModel):
    part_number: str
    name: str
    location: str
    source: str
    lead_time_days: int | None
    fitment: str | None = None
    price_cad: float | None = None
    estimated_savings_cad: float | None = None


class PartsAnswer(BaseModel):
    status: Literal["available", "unavailable", "no_match", "clarify"]
    answer: str
    matches: list[PartMatch] = Field(default_factory=list)


class PartsChatAnswer(PartsAnswer):
    action_id: str | None = None
    context: ChatContext
    interpreted_by: Literal["nemotron", "catalog"]


def inventory_database_path() -> Path:
    """Shared team database. Same lookup as backend/models.py and parts-reuse/app/config.py:
    LAZARUS_DATABASE_PATH (legacy override), then DATABASE_URL (sqlite:///...), then backend/lazarus.db."""
    backend_dir = Path(__file__).resolve().parents[1]
    if explicit := os.environ.get("LAZARUS_DATABASE_PATH"):
        return Path(explicit).resolve()
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("sqlite:///"):
        raw = Path(url.removeprefix("sqlite:///"))
        # Relative sqlite URLs resolve from the repo root, matching parts-reuse.
        return (raw if raw.is_absolute() else backend_dir.parent / raw).resolve()
    return backend_dir / "lazarus.db"


def inventory_connection() -> sqlite3.Connection:
    path = inventory_database_path()
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


def search_reuse(search: PartsSearch) -> PartsAnswer | None:
    modules = reuse_catalog()
    if not modules or not all((search.part, search.year, search.make, search.model)):
        return None
    catalog, matching = modules
    category = catalog.parse_part(search.part)
    if not category:
        return None
    target = {"year": search.year, "make": search.make, "model": search.model, "engine": None}
    with closing(inventory_connection()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pr_parts'").fetchone():
            return None
        options = matching.find_matches(db, target, category, 1, include_images=False)
    if not options:
        return None
    matches = [
        PartMatch(
            part_number=row["part_number"] or row["group_id"], name=row["part_name"], location=row["dealership_name"],
            source="partner stock" if row["external"] else "our stock", lead_time_days=None,
            fitment=row["match_type"], price_cad=row["price"], estimated_savings_cad=row["savings"],
        )
        for row in options[:5]
    ]
    labels = {"confirmed": "Listed fit", "possible": "Possible fit", "unlisted": "No listed fit"}
    best = matches[0]
    lines = [
        f"{match.name} · {match.location} · CAD ${match.price_cad:,.0f} · {labels[match.fitment]}"
        for match in matches[:3]
    ]
    if best.estimated_savings_cad and best.estimated_savings_cad > 0:
        lines.append(f"Best-ranked option saves an estimated CAD ${best.estimated_savings_cad:,.0f}.")
    timing = "I can’t confirm same-day availability." if search.needed_today else "Arrival dates aren’t listed."
    lines.append(f"{timing} Have a technician verify fitment before use.")
    return PartsAnswer(status="available", answer="Parts Reuse found these options:\n" + "\n".join(lines), matches=matches)


def search_parts(search: PartsSearch) -> PartsAnswer:
    if not search.part:
        return PartsAnswer(status="clarify", answer="What part should I look up? A name or part number works.")
    if any((search.make, search.model, search.year)) and not all((search.make, search.model, search.year)):
        missing = [label for label in ("year", "make", "model") if getattr(search, label) is None]
        if len(missing) == 1:
            return PartsAnswer(status="clarify", answer=f"What’s the vehicle’s {missing[0]}?")
        return PartsAnswer(status="clarify", answer="What year, make, and model should I check for that part?")

    part = search.part.casefold()
    name_pattern = "%" + part.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    conditions = [
        "(lower(p.part_number) = ? OR lower(p.name) LIKE ? ESCAPE '\\')",
    ]
    params: list[str | int] = [part, name_pattern]
    if search.year and search.make and search.model:
        conditions.append(
            "lower(p.fits_make) = ? AND lower(p.fits_model) = ? "
            "AND ? BETWEEN p.fits_year_from AND p.fits_year_to"
        )
        params.extend([search.make.casefold(), search.model.casefold(), search.year])

    with closing(inventory_connection()) as db:
        rows = db.execute(
            "SELECT p.part_number, p.name, p.location, p.source, p.lead_time_days, "
            "p.available, p.safety_critical, p.open_recall FROM parts p WHERE "
            + " AND ".join(conditions)
            + " ORDER BY p.lead_time_days, p.part_number, p.id",
            params,
        ).fetchall()

    if not rows:
        match = search_reuse(search)
        if match:
            return match
        suffix = f" for a {search.year} {search.make} {search.model}" if search.year else ""
        part_label = search.part.replace("_", " ")
        return PartsAnswer(status="no_match", answer=f"I found no inventory match for {part_label}{suffix}.")
    available = [row for row in rows if row["available"] and not row["safety_critical"] and not row["open_recall"]]
    if not available:
        match = search_reuse(search)
        if match:
            return match
        return PartsAnswer(status="unavailable", answer="I found the part, but inventory has no available option to recommend.")

    part_numbers = list(dict.fromkeys(row["part_number"] for row in available))
    if len(part_numbers) > 1:
        choices = ", ".join(part_numbers[:4])
        return PartsAnswer(status="clarify", answer=f"I found several matching parts. Which part number do you need? {choices}.")

    matches = [
        PartMatch(
            part_number=row["part_number"], name=row["name"], location=row["location"],
            source=row["source"], lead_time_days=row["lead_time_days"],
        )
        for row in available[:5]
    ]
    best = matches[0]
    timing = "available today" if best.lead_time_days == 0 else f"estimated lead time of {best.lead_time_days} days"
    lead_in = "I don’t see a same-day option. The fastest match is" if search.needed_today and best.lead_time_days else "I found"
    location = "on our lot" if best.location.casefold() == "our lot" else f"at {best.location}"
    answer = f"{lead_in} {best.name} ({best.part_number}) {location}, {timing}."
    alternate = next((match for match in matches[1:] if match.location != best.location), None)
    if alternate:
        wait = "available today" if alternate.lead_time_days == 0 else f"an estimated {alternate.lead_time_days} days"
        answer += f" The next option is {alternate.location} ({wait})."
    if search.year:
        answer += " Have a technician confirm fitment."
    return PartsAnswer(
        status="available",
        answer=answer,
        matches=matches,
    )


def parse_local(question: str, previous: PartsSearch) -> PartsSearch:
    """Recognize part numbers and catalog terms in keyless demo questions."""
    text = re.sub(r"\b(driver|passenger)-side\b", r"\1", question.casefold())
    with closing(inventory_connection()) as db:
        catalog = db.execute("SELECT DISTINCT part_number, name FROM parts").fetchall()
        vehicles = db.execute(
            "SELECT DISTINCT fits_make AS make, fits_model AS model FROM parts WHERE fits_make IS NOT NULL"
        ).fetchall()
        trims = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pr_vehicles'").fetchone():
            vehicles += db.execute("SELECT DISTINCT make, model FROM pr_vehicles").fetchall()
            trims = db.execute("SELECT DISTINCT make, model, trim FROM pr_vehicles WHERE trim IS NOT NULL").fetchall()
    reuse = reuse_catalog()
    if reuse:
        vehicle_pairs = {(row["make"], row["model"]) for row in vehicles}
        vehicle_pairs.update((make, model) for group in reuse[0].FITMENT_GROUPS for make, model, *_ in group["fits"])
        vehicles = [dict(make=make, model=model) for make, model in sorted(vehicle_pairs)]

    def mentioned(term: str) -> bool:
        return re.search(r"(?<![\w-])" + re.escape(term.casefold()) + r"(?![\w-])", text) is not None

    exact = next((row for row in catalog if mentioned(row["part_number"])), None)
    part = exact["part_number"] if exact else None
    if part is None:
        # Prefer a longer catalog phrase over a shorter one (e.g. "window regulator" over "regulator").
        phrases = {
            " ".join(words[start:end])
            for row in catalog
            for words in [row["name"].casefold().split()]
            for start in range(len(words))
            for end in range(start + 1, len(words) + 1)
            if any(word not in {"a", "an", "the", "driver", "passenger", "front", "rear"} for word in words[start:end])
        }
        part = next((phrase for phrase in sorted(phrases, key=lambda phrase: (-len(phrase), phrase)) if mentioned(phrase)), None)
    if not part:
        part = reuse[0].parse_part(question) if reuse else None

    year_match = re.search(r"\b(?:19\d{2}|20\d{2}|2100)\b", text)
    year = int(year_match[0]) if year_match else None
    model_matches = [row for row in vehicles if mentioned(row["model"])]
    vehicle = next((row for row in model_matches if mentioned(row["make"])), None)
    if not vehicle:
        for row in trims:
            trim_code = row["trim"].split()[0] if row["trim"].split() else ""
            if re.fullmatch(r"[A-Za-z]+\d{2,}", trim_code) and mentioned(trim_code) and mentioned(row["make"]):
                vehicle = row
                break
    # A catalog model name uniquely identifies its make unless other vehicle text was supplied.
    if not vehicle and len(model_matches) == 1:
        candidate = model_matches[0]
        if re.search(r"\bfor\s+(?:(?:a|an|the)\s+)?(?:\d{4}\s+)?" + re.escape(candidate["model"].casefold()) + r"\b", text):
            vehicle = candidate

    if not part and vehicle:
        # Keep a named part even when the catalog has no entry for it.
        phrase = re.search(r"^(.{1,80}?)\s+for\s+", text)
        if phrase:
            name = re.sub(r"^.*?\b(have|need|find|stock|carry|looking)\s+", "", phrase[1])
            name = re.sub(r"^(a|an|the|any|some)\s+", "", name).strip()
            if name and name not in {"a", "an", "the", "any", "some", "part", "parts"}:
                part = name
    if not part and not vehicle:
        # Recognize an unknown part number without mistaking a model year for one.
        identifier = re.search(r"\b(?=[a-z0-9-]*[a-z])(?=[a-z0-9-]*\d)[a-z0-9]+(?:-[a-z0-9]+)*\b", text)
        part = identifier[0] if identifier else None

    needed_today = bool(TODAY.search(text))
    vehicle_hint = re.search(re.escape(part.casefold()) + r"\s+for\s+([\w -]{1,40})", text) if part else None
    if vehicle_hint and not vehicle:
        return PartsSearch(part=part, year=year, model=vehicle_hint[1], needed_today=needed_today)

    remaining = (year_match and text[year_match.end():].strip(" .?!,")) or ""
    year_follow_up = bool(re.fullmatch(
        r"(?:(?:what|how) about\s+)?(?:a\s+)?(?:19\d{2}|20\d{2}|2100)(?:\s|[.,!?]|$).*", text
    )) and (not remaining or bool(TODAY.search(remaining)))
    same_day_follow_up = re.fullmatch(r"(?:i\s+)?(?:need (?:it )?)?(?:today|asap)[.?! ]*", text)
    if previous.part and not part and (year_follow_up or same_day_follow_up or vehicle):
        same_vehicle = not vehicle or (
            vehicle["make"] == previous.make and vehicle["model"] == previous.model
        )
        return PartsSearch(
            part=previous.part,
            make=vehicle["make"] if vehicle else previous.make,
            model=vehicle["model"] if vehicle else previous.model,
            year=year if year is not None else previous.year if same_vehicle else None,
            needed_today=needed_today or previous.needed_today,
        )
    return PartsSearch(
        part=part,
        make=vehicle["make"] if vehicle else None,
        model=vehicle["model"] if vehicle else None,
        year=year,
        needed_today=needed_today,
    )


async def interpret_question(question: str, previous: PartsSearch, key: str) -> PartsQuestionRoute | None:
    """Use a single tool call to extract filters. The model never supplies the answer."""
    try:
        async with asyncio.timeout(12):
            async with AsyncOpenAI(
                base_url="https://openrouter.ai/api/v1", api_key=key, max_retries=0
            ) as client:
                response = await client.chat.completions.create(
                    model=PARTS_MODEL,
                    messages=[
                        {"role": "system", "content": (
                            "Call route_question to classify the employee's question. "
                            "Use parts for vehicle parts, stock, fitment, or a parts follow-up. "
                            "Use vehicles for vehicle inventory, price, mileage or sale status. "
                            "Use leads for sales leads and follow-up status. Use service for repairs or service requests. "
                            "Use approvals for queued or decided actions. Use briefing for the morning briefing or priorities. "
                            "Use overview for broad questions about how the dealership is doing. "
                            "Use dealerships for questions about which dealerships, locations, or partners we work with (not the location of a specific part). "
                            "Use suppliers for supplier directories or delivery details, and parts_reuse for reuse, shared stock, savings or partner trade totals. "
                            "Use help for greetings and questions about what this assistant can do. "
                            "Use outside_scope for everything else, such as recipes. "
                            "For intents other than parts, leave all search filters unset. "
                            "The input is JSON containing the current question and previous search filters. "
                            "For a parts follow-up, keep unchanged filters and replace values the employee updates. "
                            "For a new part or vehicle, clear old filters that no longer apply. "
                            "Prefer an exact part number. For a name, normalize common part slang "
                            "and omit vehicle details from the part name. Include make, model and year "
                            "only when stated or clear from the question or previous filters. "
                            "Leave unknown filters null. Set needed_today when the employee asks for same-day availability."
                        )},
                        {"role": "user", "content": json.dumps({"question": question, "previous": previous.model_dump()})},
                    ],
                    tools=[{"type": "function", "function": {
                        "name": "route_question",
                        "description": "Choose the topic and provide inventory filters for a parts question.",
                        "parameters": PartsQuestionRoute.model_json_schema(),
                    }}],
                    tool_choice={"type": "function", "function": {"name": "route_question"}},
                )
        calls = response.choices[0].message.tool_calls if response.choices else None
        if not calls or len(calls) != 1 or calls[0].type != "function" or calls[0].function.name != "route_question":
            return None
        return PartsQuestionRoute.model_validate_json(calls[0].function.arguments)
    except (OpenAIError, TimeoutError, ValidationError):
        return None


async def answer_parts_question(
    question: str, previous: ChatContext | None = None, *, key: str | None = None, desk: Context | None = None
) -> PartsChatAnswer:
    previous = previous or ChatContext()
    if PRIVATE_REQUEST.search(question):
        return PartsChatAnswer(
            status="clarify", answer="I can’t share private contact information, conversation content, or credentials. I can help with operational status.",
            context=previous, interpreted_by="catalog",
        )
    question = safe_question(question)
    local_topic = local_desk_topic(question)
    if local_topic and desk is not None:
        answer = await answer_desk_question(desk, local_topic, question, connect=inventory_connection)
        return PartsChatAnswer(
            status="available", answer=answer,
            context=previous.model_copy(update={"desk_topic": local_topic}),
            interpreted_by="catalog",
        )
    route = await interpret_question(question, previous, key) if key else None
    interpreted_by = "nemotron" if route is not None else "catalog"
    topic = route.intent if route is not None else None
    if topic in TOPICS and desk is not None:
        answer = await answer_desk_question(desk, topic, question, connect=inventory_connection)
        return PartsChatAnswer(
            status="available", answer=answer,
            context=previous.model_copy(update={"desk_topic": topic}),
            interpreted_by=interpreted_by,
        )
    if topic in ROUTE_ANSWERS:
        return PartsChatAnswer(
            status="clarify", answer=ROUTE_ANSWERS[topic],
            context=previous, interpreted_by=interpreted_by,
        )
    if route is None:
        search = await asyncio.to_thread(parse_local, question, previous)
        if not any((search.part, search.make, search.model, search.year, search.needed_today)):
            return PartsChatAnswer(
                status="clarify", answer=ROUTE_ANSWERS["outside_scope"],
                context=previous, interpreted_by=interpreted_by,
            )
    else:
        search = PartsSearch.model_validate(route.model_dump(exclude={"intent"}))
    answer = await asyncio.to_thread(search_parts, search)
    return PartsChatAnswer(
        **answer.model_dump(),
        context=ChatContext(**search.model_dump()) if search.part else previous,
        interpreted_by=interpreted_by,
    )
