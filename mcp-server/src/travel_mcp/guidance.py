"""What any MCP client is told about using these tools well.

Our own agent has a detailed system prompt and a code guard (agent/src/travel_agent/prompts.py and
guard.py); those stay the source of truth for it. Claude Desktop, Claude Code and other clients only
get what the server says, so the rules that keep answers honest live here too, stated generally:
no per-request search cap (that's the agent's guard), no airline-specific fare-type names (those sit
in the agent prompt), nothing that contradicts the agent. Numbers come from Settings, so the text
can't drift from what the code enforces.
"""
from __future__ import annotations

from .config import Settings

INSTRUCTIONS = """\
Flight tools for Indian domestic travel: live fares, day-of-travel status, airline fare rules and \
DGCA passenger rights with citations, and saved travel preferences.

Trip requests: call get_travel_preferences first and use them as defaults (home airport as origin, \
airlines, stops, departure window, budget); anything the user says now overrides them. Say which \
preferences you applied. You need origin, destination and date: if one is missing and preferences \
don't cover it, ask instead of guessing, and state the exact date you resolved relative dates to.

Quota: search_flights and get_booking_options spend the user's small monthly SerpApi plan, and \
get_flight_status / get_route_departures its AirLabs plan. Search once with the right filters, \
don't repeat a search to double-check, and keep to a few searches per request. get_api_usage shows \
what's left.

Fares and status: search_flights for fares on a future date; get_flight_status and \
get_route_departures only for flights in the next ~12 hours. Prices are INR and times are local \
airport time. Call get_booking_options only when the user asks to book one specific itinerary.

Policies: for baggage, fare types, change and cancellation fees, refunds or compensation, use \
search_policies and answer only from its passages, citing source and fetched_on and passing on any \
note or stale_warning. If coverage.message says an airline isn't indexed, tell the user its rules \
weren't checked; never use another airline's rules instead. For cancellations, refunds or changes, \
also search with airlines=["DGCA"]: the airline sets the fee, DGCA rules decide how it applies, \
whether taxes come back and the refund timeline.

Fare types: a search price doesn't say which fare type it is. It's usually the airline's basic \
fare, so quote that fare type's fee row and say so; never present a premium fare type's (Flexi, \
Flex, UpFront, Stretch, Business) lower fees as applying to the search price.

Numbers: never invent prices, fees, times or rules. Copy them exactly as the tools returned them; \
if you state a difference or saving, quote both numbers and check the arithmetic.

Preferences: update_travel_preferences changes the user's stored defaults. Save only what the user \
stated as lasting ('always aisle', 'stop suggesting SpiceJet'), and only with their agreement (your \
client may ask them to approve the call); if it might be a one-off for this trip, ask first.\
"""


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
