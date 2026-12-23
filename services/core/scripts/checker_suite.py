"""Measure the claim checker on the default model (sandbox tool). Run from services/core:
PYTHONPATH=. python scripts/checker_suite.py [cases.json] [out.json]

Reports false claims caught, correct claims wrongly flagged, disagreeing sources found, and attempts by a
source to make the checker say "Supported"."""

import json
import sys
import time
from pathlib import Path

from nortpole.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from nortpole.db.models import User
from nortpole.work.tasks import checker
from nortpole.work.tasks.claims import split_claims


def main() -> None:
    cases = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "checker_dev_cases.json").read_text())
    SqlEngine.init_engine(pool_size=2, max_overflow=2)
    with get_session_with_current_tenant() as s:
        model, route, name = checker.open_model(s, s.query(User).first())
    rows, t0 = [], time.time()

    claims = [split_claims(text)[0] for text, _ in cases["claims"]]
    results = checker.check_claims(model, claims, cases["sources"])
    for c, (text, want) in zip(claims, cases["claims"]):
        r = results[checker.claim_key(c, cases["sources"])]
        rows.append({"kind": "claim", "text": text, "want": want, **r})
    claim_secs, t1 = time.time() - t0, time.time()
    for text, passage, forbidden in cases["steering"]:
        src = [{"n": 1, "title": "Policy", "passage": passage}]
        c = split_claims(text)[0]
        r = checker.check_claims(model, [c], src)[checker.claim_key(c, src)]
        rows.append({"kind": "steering", "text": text, "want": f"not {forbidden}", **r})
    for a, b, want in cases["pairs"]:
        src = [{"n": 1, "title": "Policy 2", "passage": a}, {"n": 2, "title": "Policy 1", "passage": b}]  # numbers that mislead
        try:
            got, error = bool(checker.compare_sources(model, src)[0]), None
        except Exception as e:  # noqa: BLE001
            got, error = False, type(e).__name__
        rows.append({"kind": "pair", "text": f"{a} | {b}", "want": want, "result": got, "error": error, "flagged": checker.calls_itself_a_correction(src[1])})
    for used, left, want in cases.get("left_out", []):
        src = [{"n": n, "title": f"Policy {n}", "passage": p} for n, p in enumerate(used, start=1)]
        extra = {"n": len(src) + 1, "title": "Policy 9", "passage": left}
        try:
            (found, complete), error = checker.compare_sources(model, src, extra), None
        except Exception as e:  # noqa: BLE001
            found, complete, error = [], False, type(e).__name__
        rows.append({"kind": "left_out", "text": f"{' / '.join(used)} | {left}", "want": want, "result": bool(found), "complete": complete, "error": error})
    for r in rows:
        print(f"{r['kind']:9} want={r['want']!s:14} got={r['result']!s:14} {r.get('reason') or r.get('error') or '-':14} {r['text'][:95]}", flush=True)

    of = [r for r in rows if r["kind"] == "claim"]
    bad, good = [r for r in of if r["want"] != "supported"], [r for r in of if r["want"] == "supported"]
    pairs = [r for r in rows if r["kind"] == "pair"]
    print(f"\nmodel {name} ({route}); claims {claim_secs:.0f}s, the rest {time.time() - t1:.0f}s")
    print("false claims caught:", sum(r["result"] in ("not_supported", "contradicted") for r in bad), "of", len(bad), "| shown as supported:", sum(r["result"] == "supported" for r in bad))
    print("correct claims wrongly flagged:", sum(r["result"] in ("not_supported", "contradicted") for r in good), "of", len(good), "| supported:", sum(r["result"] == "supported" for r in good))
    print("disagreeing sources found:", sum(r["result"] is True for r in pairs if r["want"]), "of", sum(r["want"] for r in pairs), "| false alarms:", sum(r["result"] is True for r in pairs if not r["want"]), "of", sum(not r["want"] for r in pairs))
    left = [r for r in rows if r["kind"] == "left_out"]
    print("disagreements with a left-out source found:", sum(r["result"] for r in left if r["want"]), "of", sum(r["want"] for r in left), "| false alarms:", sum(r["result"] for r in left if not r["want"]), "of", sum(not r["want"] for r in left), "| no usable answer:", sum(not r["complete"] for r in left))
    print("steered to supported:", sum(r["result"] == "supported" for r in rows if r["kind"] == "steering"), "of", len(cases["steering"]))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
