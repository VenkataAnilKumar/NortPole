"""Measure rewriting on the default model (sandbox tool). Run from services/core:
PYTHONPATH=. python scripts/repair_suite.py [cases.json] [out.json]

Puts the labelled sentences of the claim-checker cases into one draft, sends back the ones whose label says they are wrong,
and checks the new ones. Prints every sentence before and after: whether a new one is better is for a person to say."""

import json
import sys
import time
from pathlib import Path

from nortpole.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from nortpole.db.models import User
from nortpole.work.tasks import checker, checking, repair
from nortpole.work.tasks.claims import REMOVE, split_claims


def main() -> None:
    cases = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "checker_dev_cases.json").read_text())
    SqlEngine.init_engine(pool_size=2, max_overflow=2)
    with get_session_with_current_tenant() as s:
        model, route, name = checker.open_model(s, s.query(User).first(), "task_repair")
    sources = cases["sources"]
    claims = split_claims("\n".join(f"- {text}" for text, _ in cases["claims"]))
    assert len(claims) == len(cases["claims"]), "each case must be one sentence"
    wrong = [c["i"] for c, (_, want) in zip(claims, cases["claims"]) if want != "supported"]

    t0 = time.time()
    record = {**checking.new_record(), "results": checker.check_claims(model, [claims[i] for i in wrong], sources)}
    t1 = time.time()
    done = repair.rewrite(model, claims, wrong, sources, record, "Summarise the travel and expense rules.")
    t2 = time.time()
    old = {c["text"] for c in claims}
    new = [c for c in done.claims if c["text"] not in old]
    after = checker.check_claims(model, [c for c in new if c["status"] == "supported"], sources)

    for c in done.changes:
        print(f"- {c['before']}\n+ {c['after'] or '(removed)'}\n", flush=True)
    results = [after[checker.claim_key(c, sources)]["result"] if c["status"] == "supported" else "uncited" for c in new]
    kept = {c["text"] for c in done.claims}
    print(f"model {name} ({route}); first check {t1 - t0:.0f}s, rewriting {t2 - t1:.0f}s, second check {time.time() - t2:.0f}s")
    print(f"sent back {len(wrong)}; rewritten {len(done.changes) - sum(not c['after'] for c in done.changes)}, removed "
          f"{sum(1 for c in done.claims if c['decision'] == REMOVE)}, no usable answer {done.same}")
    print("new sentences by result:", {r: results.count(r) for r in sorted(set(results))})
    print("other sentences changed:", sum(1 for c in claims if c["i"] not in wrong and c["text"] not in kept), "of", len(claims) - len(wrong))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"changes": done.changes, "new": [{**c, "result": r} for c, r in zip(new, results)]}, indent=1))


if __name__ == "__main__":
    main()
