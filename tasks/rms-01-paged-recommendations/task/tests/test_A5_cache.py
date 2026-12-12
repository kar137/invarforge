"""A5: cached responses equal freshly computed ones (P05; D17).

This is the only blocker that runs on a warm cache. Every request must return 200 with a
recommendations list; any other status records HTTP and that response isn't compared:
Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
Q8 "Pages stay full until eligible recipes run out, then short, then empty."
"""
from conftest import EXCLUDE, PATHS, Q, SPEC, Violations, flush, get200, ids_of, same_score, scores_of

TT, ALS, POP = (SPEC["users"][p] for p in PATHS)
WALK = SPEC["filters"]["walk"]
CONFIGS = [
    (f"{TT} off excluded", TT, dict(apply_diversity=False, exclude=EXCLUDE[TT])),
    (f"{TT} off", TT, dict(apply_diversity=False)),
    (f"{TT} on", TT, dict(apply_diversity=True)),
    (f"{TT} on 0.7", TT, dict(apply_diversity=True, diversity_weight=0.7)),
    (f"{ALS} off", ALS, dict(apply_diversity=False)),
    (f"{ALS} on", ALS, dict(apply_diversity=True)),
    (f"{POP} off", POP, dict(apply_diversity=False)),
    (f"{POP} on 0.7", POP, dict(apply_diversity=True, diversity_weight=0.7)),
    (f"{TT} off walk filter", TT, dict(apply_diversity=False, filters=WALK)),
]
PAGES = [(0, 5), (5, 5), (0, 10)]
ROUNDS = 2


def test_cache():
    """Each warm response equals its cold twin in ids, scores and total_candidates (tag A5:cache).

    9 configurations: 101 diversity off with the spec's exclude list (1002, 1011, 1019), off, on,
    and on with weight 0.7; 202 off and on; 303 off, and on with weight 0.7; and 101 off with the
    spec's walk filter (`filters.walk`). Pages (0, 5), (5, 5) and (0, 10). Cold twins: each of the
    27 requests runs right after a Redis flush. Warm phase: one flush, then 2 rounds with no
    further flush, page-major (for each page, every configuration in turn), so configurations
    that differ only in their exclusions or only in their diversity settings run back to back on
    the same page. Every warm response must have its cold twin's ids in the same order, scores
    within 1e-9 and total_candidates.

    Q4 "For the same user, exclusions, filters and diversity settings:"
    Q10 "This holds for every fallback model and for cached responses."
    Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
    Q6 "A recipe has the same `score` on every page."
    """
    v = Violations()
    cold = {}
    for name, user, kw in CONFIGS:
        for off, k in PAGES:
            cold[name, off, k] = get200(v, user, offset=off, top_k=k, **kw)
    flush()
    for rnd in range(1, ROUNDS + 1):
        for off, k in PAGES:
            for name, user, kw in CONFIGS:
                warm = get200(v, user, offset=off, top_k=k, warm=True, **kw)
                twin = cold[name, off, k]
                if warm is None or twin is None:
                    continue
                diffs = []
                if ids_of(warm) != ids_of(twin):
                    diffs.append(f"ids {ids_of(warm)}, cold {ids_of(twin)}")
                cs = dict(zip(ids_of(twin), scores_of(twin)))
                bad = [(i, s, cs[i]) for i, s in zip(ids_of(warm), scores_of(warm)) if i in cs and not same_score(s, cs[i])]
                if bad:
                    diffs.append(f"scores differ for {len(bad)} recipes, e.g. (id, warm, cold) {bad[:3]}")
                tw, tc = warm.get("total_candidates"), twin.get("total_candidates")
                if tw != tc:
                    diffs.append(f"total_candidates {tw}, cold {tc}")
                v.check(not diffs, "A5:cache", Q["Q10"], f"round {rnd}, config {name}, page ({off}, {k}): " + "; ".join(diffs))
    v.done()
