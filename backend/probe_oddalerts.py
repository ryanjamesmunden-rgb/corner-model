"""Does OddAlerts carry what this model is actually missing?

THE QUESTION, AND WHY THE SALES PAGE DOES NOT ANSWER IT.

This model's one permanent data gap is HISTORICAL corner timings: for a match that has
been played, the minute each corner was won. probe_corner_halves.py settled that the
current provider has none on any route (13 Oct 2026, issue #260), which is why the chase
splits on every fixture page are full-match corners filed under a half-time state rather
than corners won while behind.

OddAlerts' v2 prediction carries a `corners` section "including timing profiles". That is
a PREDICTED corner profile from their simulation — an output, not a record of what
happened. Feeding it into lambda would make this site a blend of someone else's model
rather than an independent one with its own measurable record, and it would still leave
the historical gap exactly where it is, because you cannot backfill 13,000 played matches
from a pre-match simulation.

So the only question worth paying to answer is whether their NON-prediction endpoints —
fixtures, teams, stats — carry per-match corner data for games already played, and whether
any of it is broken down by minute or by half.

WHAT THIS PROBE DOES. It walks the documented endpoints for one played fixture in one of
the leagues this site actually prices, and reports, for each: the HTTP status, the
top-level keys, and whether anything in the payload looks like a corner count, a minute,
or a half split. It asserts nothing about shapes it has not seen — the published
documentation expands the Predictions section only, so everything else here is discovery.

IT SPENDS REQUESTS, NOT CREDITS IN THE API-FOOTBALL SENSE: the documented limit is 300 a
minute on the standard endpoints and 120 on predictions, and this makes well under thirty.

RUN IT WITH:  ODDALERTS_TOKEN=... python3 probe_oddalerts.py [fixture_id]
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://data.oddalerts.com/api"
TOKEN = os.environ.get("ODDALERTS_TOKEN", "")

#: The leagues whose edges this site lives on. A corner feed that covers the Premier
#: League and nothing below it is worth nothing here, so coverage is checked where it
#: matters rather than where it is easiest to demonstrate.
LEAGUES_THAT_MATTER = [
    "Ligue 2", "League One", "League Two",
    "Segunda Division", "Bundesliga 2", "Eliteserien",
]

#: Anything in a payload whose key looks like one of these is worth reporting. Deliberately
#: broad: the point is to find out what exists, not to confirm a guess.
CORNER_HINTS = ("corner", "corners")
TIMING_HINTS = ("minute", "minutes", "timing", "time", "half", "ht_", "first_half",
                "second_half", "period", "events")


def get(path, **params):
    """One GET, returning (status, parsed-or-text). Never raises on an HTTP error.

    The token is a QUERY PARAMETER on this API, not a header. That is worth knowing
    before any integration: it means the key travels in the URL, so it lands in access
    logs and in anything that records request URLs, and it cannot be injected by a
    header-based secret proxy the way a Bearer token can.
    """
    params = {k: v for k, v in params.items() if v is not None}
    params["api_token"] = TOKEN
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            body = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(body)
            except ValueError:
                return r.status, body[:400]
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        return e.code, body
    except Exception as e:                                   # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def walk(obj, path=""):
    """Every (dotted key, value) in a payload, so hints can be found wherever they sit."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        # One element is enough to learn a list's shape, and a 35k-character prediction
        # walked in full buries the answer in noise.
        if obj:
            yield from walk(obj[0], f"{path}[]")
    else:
        yield path, obj


def hits(payload, words):
    out = []
    for key, val in walk(payload):
        low = key.lower()
        if any(w in low for w in words):
            out.append((key, val))
    return out[:12]


def report(label, path, **params):
    status, body = get(path, **params)
    print(f"\n--- {label}")
    print(f"    GET {path}  ->  HTTP {status}")
    if status != 200 or not isinstance(body, (dict, list)):
        print(f"    {str(body)[:260]}")
        return None
    top = list(body.keys()) if isinstance(body, dict) else f"list[{len(body)}]"
    print(f"    top-level: {top}")
    corner = hits(body, CORNER_HINTS)
    timing = hits(body, TIMING_HINTS)
    print(f"    corner-ish keys ({len(corner)}):")
    for k, v in corner:
        print(f"      {k} = {str(v)[:90]}")
    if not corner:
        print("      (none)")
    print(f"    timing-ish keys ({len(timing)}):")
    for k, v in timing:
        print(f"      {k} = {str(v)[:90]}")
    if not timing:
        print("      (none)")
    return body


def main():
    if not TOKEN:
        sys.exit("ODDALERTS_TOKEN is not set. Export it and run again; it is never "
                 "printed by this script.")
    fixture = sys.argv[1] if len(sys.argv) > 1 else None

    print("PROBE: does OddAlerts carry HISTORICAL corner data, by minute or by half?")
    print("=" * 74)
    print("A predicted corner profile is not an answer to this. What would be an answer "
          "is a played match whose corners are broken down by time.")

    # 1. What competitions exist at all, and are the six that matter among them.
    comps = report("competitions", "/competitions")
    if isinstance(comps, dict):
        rows = comps.get("data") or []
        names = [str(r.get("name", "")) for r in rows if isinstance(r, dict)]
        print(f"\n    {len(names)} competitions listed")
        for want in LEAGUES_THAT_MATTER:
            found = [n for n in names if want.lower() in n.lower()]
            print(f"      {want:<20} {'YES  ' + found[0] if found else 'not found'}")

    # 2. A fixture, and everything hanging off it. Without an id the caller gets the
    #    endpoints' shapes from the list form, which still answers the corner question.
    report("fixtures (list)", "/fixtures")
    if fixture:
        report("fixture (one)", f"/fixtures/{fixture}")
        report("stats", f"/stats/{fixture}")
        report("odds", f"/odds/{fixture}")
        # Predictions v1 is included with API access; v2 is the paid add-on. Asking for
        # v2 without it returns 403, which is itself a useful thing to see rather than
        # something to avoid.
        report("prediction v1", f"/predictions/generate/{fixture}")
        report("prediction v2 corners", f"/predictions/generate/{fixture}",
               version=2, detail="summary", include="corners,timing")

    print("\n" + "=" * 74)
    print("READ IT LIKE THIS:")
    print("  Corner keys on a PLAYED fixture's stats, with minutes      -> the gap closes.")
    print("  Corner keys only under /predictions                        -> it is a model's")
    print("    output, not history, and the gap stays exactly where it is.")
    print("  Corner totals with no minute anywhere                      -> no better than")
    print("    the current provider, which already gives full-match totals for free.")


if __name__ == "__main__":
    main()
