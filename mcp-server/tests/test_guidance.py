"""The rules any MCP client needs arrive in the server instructions, tool descriptions and prompt."""
import re
from dataclasses import replace

from mcp import Client

from travel_mcp.server import build_server

from .conftest import Recorder, make_services


async def listing(settings, store):
    srv = build_server(make_services(settings, store, Recorder({}), Recorder({})))
    async with Client(srv) as c:
        tools = {t.name: t.description for t in (await c.list_tools()).tools}
        prompts = {p.name: p for p in (await c.list_prompts()).prompts}
        rendered = await c.get_prompt("plan_trip", {"request": "HYD to GOI on 2026-12-19"})
        return c.instructions, tools, prompts, rendered


async def test_instructions_carry_the_rules(settings, store):
    text, *_ = await listing(settings, store)
    flat = " ".join(text.split())
    for rule in [
        "answer only from search_policies passages",
        "citing source and fetched_on",
        "stale_warning",
        "rules weren't checked",
        "never use another airline's",
        'airlines=["DGCA"]',
        "usually the airline's basic fare",
        "never a premium fare type's",
        "never invent prices, fees, times or rules",
        "check the arithmetic",
        "only with their agreement",
        "if it might be a one-off, ask first",
        "call get_travel_preferences first",
        "Say which you applied",
        "is missing, ask",
        "don't repeat a search",
        "next ~12 hours",
        "Prices are INR",
        "only when the user asks to book",
    ]:
        assert rule.lower() in flat.lower(), rule


async def test_instructions_fit_and_put_the_important_rules_first(settings, store):
    text, *_ = await listing(settings, store)
    # Claude Code keeps only about the first 2,048 characters of a server's instructions.
    assert len(text) <= 2000, len(text)
    order = ["Policies:", "Fare types:", "Numbers:", "Preferences:", "Trips:", "Quota:", "Fares:", "About:"]
    positions = [text.index(h) for h in order]
    assert positions == sorted(positions)


async def test_instructions_leave_agent_only_rules_to_the_agent(settings, store):
    text, *_ = await listing(settings, store)
    # The per-request cap is enforced by the agent's guard; the server has no notion of a request.
    assert not re.search(r"at most \d+ searches", text)
    # Basic-fare names per airline live in the agent prompt only.
    for name in ("Saver", "Super Saver", "Basic", "Value"):
        assert name not in text, name


async def test_search_flights_states_its_quota_cost(settings, store):
    _, tools, *_ = await listing(settings, store)
    d = tools["search_flights"]
    assert "costs 1 of the user's 250 monthly SerpApi searches" in d
    assert "round trips too" in d and "stop at 225" in d
    assert "within 20 minutes is served from cache for free" in d
    assert "Search once" in d and "get_api_usage" in d


async def test_quota_text_follows_settings(settings, store):
    custom = replace(settings, serpapi_monthly_budget=100, search_ttl=24 * 3600)
    _, tools, *_ = await listing(custom, store)
    assert "1 of the user's 100 monthly SerpApi searches" in tools["search_flights"]
    assert "stop at 90" in tools["search_flights"] and "1440 minutes" in tools["search_flights"]
    assert "1 of the user's 100 monthly SerpApi searches" in tools["get_booking_options"]


async def test_tool_descriptions_carry_their_rules(settings, store):
    _, tools, *_ = await listing(settings, store)
    assert "only when the user asks to book one specific itinerary" in tools["get_booking_options"]
    p = " ".join(tools["search_policies"].split())
    for rule in ["Answer only from the passages", "fetched_on", "coverage.message",
                 "rules weren't checked", 'airlines=["DGCA"]', "premium fare type"]:
        assert rule in p, rule


async def test_plan_trip_prompt(settings, store):
    *_, prompts, rendered = await listing(settings, store)
    assert "plan_trip" in prompts
    assert [a.name for a in prompts["plan_trip"].arguments] == ["request"]
    text = rendered.messages[0].content.text
    assert "HYD to GOI on 2026-12-19" in text
    assert "get_travel_preferences" in text and "search_policies" in text and "DGCA" in text
