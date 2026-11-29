"""What any MCP client is told about using these tools well.

Our own agent has a detailed system prompt and a code guard (agent/src/travel_agent/prompts.py and
guard.py); those stay the source of truth for it. Claude Desktop, Claude Code and other clients only
get what the server says, so the rules that keep answers honest live here too, stated generally:
no per-request search cap (that's the agent's guard), no airline-specific fare-type names (those sit
in the agent prompt), nothing that contradicts the agent. Numbers come from Settings, so the text
can't drift from what the code enforces.
"""
from __future__ import annotations

from .config import BUILD_TOOL, RunMode, Settings, rag_command, uvx_footer

# Clients may cut long instructions (Claude Code keeps about the first 2,048 characters), so this stays
# under 2,000 (a test enforces it) with sections in order of importance: whatever gets cut matters least.
INSTRUCTIONS = """\
Policies: answer only from search_policies passages, citing source and fetched_on and passing on \
any note or stale_warning. If coverage.message says an airline isn't indexed, say its rules weren't \
checked; never use another airline's. For cancellations, refunds or changes also search \
airlines=["DGCA"].

Fare types: a search price is usually the airline's basic fare: quote that fare type's row and say \
so, never a premium fare type's (Flexi, Flex, UpFront, Stretch, Business) lower fees.

Numbers: never invent prices, fees, times or rules; copy them exactly, and for any difference quote \
both numbers and check the arithmetic.

Preferences: save with update_travel_preferences only what the user stated as lasting, and only with \
their agreement (your client may ask them to approve); if it might be a one-off, ask first.

Index: build_policy_index fetches the official airline and DGCA pages; call it only when the user \
asks, or after telling them it will.

Trips: call get_travel_preferences first and use them as defaults; what the user says now overrides \
them. Say which you applied. If origin, destination or date is missing, ask; state the exact date \
you resolved.

Quota: search_flights and get_booking_options spend the user's small SerpApi plan{status_quota}. \
Search once with the right filters; don't repeat a search to double-check. get_api_usage shows \
what's left.

Fares: search_flights for future dates{status_fares}. Prices are INR, times local. \
get_booking_options only when the user asks to book one itinerary.

About: Indian domestic flights: live fares{status_about}, airline fare rules and DGCA passenger \
rights with citations, saved preferences.\
"""

_WITH_STATUS = {
    "status_quota": ", status tools its AirLabs plan",
    "status_fares": "; get_flight_status / get_route_departures only for the next ~12 hours",
    "status_about": ", day-of-travel status",
}
_WITHOUT_STATUS = {
    "status_quota": "",
    "status_fares": (
        ". Live flight status isn't available here (no AirLabs key is set): say so rather than "
        "guessing a delay or gate"
    ),
    "status_about": "",
}


def instructions(status_tools: bool = True) -> str:
    """The server instructions. The status lines depend on whether the AirLabs tools are offered."""
    return INSTRUCTIONS.format(**(_WITH_STATUS if status_tools else _WITHOUT_STATUS))


def search_flights_description(s: Settings) -> str:
    return (
        "Search flights with live fares for a date (one-way, or round trip with return_date).\n\n"
        f"Quota: each call costs 1 of the user's {s.serpapi_monthly_budget} monthly SerpApi "
        f"searches (round trips too; calls stop at {int(s.serpapi_monthly_budget * s.budget_stop_ratio)}). "
        f"An identical search within {s.search_ttl // 60} minutes is served from cache for free. "
        "Search once with the right filters rather than repeating it; get_api_usage shows what's left."
    )


def booking_options_description(s: Settings) -> str:
    return (
        "Where to book one itinerary: sellers (airline direct first), fare types with prices, and "
        "a redirect link (URL + form data) to the seller's page with the flight preselected.\n\n"
        f"Quota: each call costs 1 of the user's {s.serpapi_monthly_budget} monthly SerpApi searches. "
        "Call it only when the user asks to book one specific itinerary, not for every result. "
        "Links are short-lived (~10 minutes)."
    )


SEARCH_POLICIES_DESCRIPTION = """\
Search official airline policy pages and DGCA rules (baggage, fare types, change and cancellation \
fees, refunds, delay/denied-boarding compensation). Returns cited passages and `coverage`.

Answer only from the passages: cite source and fetched_on, pass on any note or stale_warning, and \
say so if they don't cover the question. If coverage.message is set, an airline you asked about has \
no indexed pages: tell the user its rules weren't checked. For cancellation or refund questions, \
make a separate call with airlines=["DGCA"]. Put the fare type in the query (e.g. "IndiGo Saver \
cancellation fee") so the right fee row comes back, and don't quote a premium fare type's fees for \
a basic search price.\
"""

def list_policy_sources_description(mode: RunMode | None = None) -> str:
    text = (
        "Which policy sources are configured, whether each is indexed (and how to add it if not), and "
        f"when each was last fetched, plus the state of the latest {BUILD_TOOL} run (running and in which "
        "phase, done, or failed and why). The user saves browser-only pages themselves; "
        f"{rag_command('save-pages', mode)} walks them through all of them at once."
    )
    footer = uvx_footer(mode)
    return f"{text} {footer}" if footer else text


BUILD_POLICY_INDEX_DESCRIPTION = """\
Build or update the local policy index from the official sources this server is configured with \
(airline pages and DGCA rules; there is no way to add others). Pages are fetched over the network after \
checking each site's robots.txt, with an honest User-Agent; pages the user saved from a browser are read \
from disk. The first run also downloads the ~70 MB embedding model.

Call it only when the user asks, or after telling them it fetches those pages. It returns at once and \
runs in the background (a minute or two); list_policy_sources shows progress and the result. Only one \
run at a time. refresh=true re-fetches pages that are still fresh; otherwise only missing or old ones \
are fetched. Searches keep using the previous index until the run finishes.\
"""

PLAN_TRIP_DESCRIPTION = "Plan a domestic flight: preferences, one search, a shortlist, fare rules with citations."


def plan_trip_text(request: str) -> str:
    return (
        f"Plan this trip: {request}\n\n"
        "Follow the server's instructions. In order: get_travel_preferences; ask for anything "
        "missing (origin, destination, date); one search_flights call with the filters the "
        "preferences imply; shortlist 2-3 options (cheapest acceptable, best timing, and the most "
        "flexible if that matters to me); search_policies for the shortlisted airlines' change, "
        "cancellation and baggage rules, plus DGCA if I may cancel. Then recommend one, with a "
        "short table and a 'Fare rules' section with citations."
    )
