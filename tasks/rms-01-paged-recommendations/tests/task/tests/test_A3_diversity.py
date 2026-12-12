"""A3: with diversity on, pages stay consistent with one re-ranked list (P05; D17).

Only consistency is checked, never the diversity order itself. R is ref(cfg): `top_k` 50 at
offsets 0 and 50, both cold. ref records any inconsistency of R itself as REF: a repeated id, or
total_candidates that differ between the halves or from R's length. The walks request pages of 5;
every page must hold R's next ids (A3:gap), no id may come back (A3:repeat), each page must be
full, then short, then empty as the spec count implies (A3:full, A3:empty), and every page must
report R's length as total_candidates (A3:total):
Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
Q8 "Pages stay full until eligible recipes run out, then short, then empty."
Q11 "A user's ranked list holds up to 100 recipes"

Every request is cold and must return 200 with a recommendations list, including an empty page;
any other status records HTTP and skips that response's other checks. If a half of R fails that
way, the checks against R are skipped:
Q3 "Negative offsets, or `offset + top_k` over 100, get 422."

The prefixes run once per fallback model, with users 101 (Two-Tower), 202 (ALS) and 303
(popularity):
Q10 "This holds for every fallback model and for cached responses."
"""
from collections import Counter
from types import SimpleNamespace

import pytest

from conftest import (LIST_CAP, MISSING, N_RECIPES, Q, SPEC, USERS, Violations, get200, ids_of, ref, ref_usable,
                      scores_of, slice_ok)

USER = SPEC["users"]["two_tower"]
PREFIXES = [5, 10, 30]
PAGE = 5


def check_walk(v, user, cfg, R, expected, full_list):
    """Walk pages (offset, 5) from 0 until one page past the list's end (or to the cap of 100).

    expected is the spec count of the list. Page sizes come from it: min(5, expected - offset),
    and 0 past the end.
    """
    offsets = list(range(0, min(expected + PAGE, LIST_CAP), PAGE))
    got = {}
    for off in offsets:
        body = get200(v, user, offset=off, top_k=PAGE, **cfg)
        if body is None:
            continue
        ids = ids_of(body)
        got[off] = ids
        want = max(0, min(PAGE, expected - off))
        where = f"page (offset={off}, top_k={PAGE})"
        if want == 0:
            v.check(not ids, "A3:empty", Q["Q8"],
                    f"{where} holds {len(ids)} recipes {ids}; the list holds {expected}, so the page should be empty")
        elif full_list:
            v.check(len(ids) == want, "A3:full", (Q["Q8"], Q["Q11"]),
                    f"{where} holds {len(ids)} recipes {ids}; it should hold {want} (the list holds {expected})")
        else:
            v.check(len(ids) == want, "A3:full", Q["Q8"],
                    f"{where} holds {len(ids)} recipes {ids}; it should hold {want} (the list holds {expected})")
        total = body.get("total_candidates")
        v.check(total == len(R.ids), "A3:total", Q["Q2"], f"{where} reports total_candidates {total}; R holds {len(R.ids)}")
    if len(got) == len(offsets):
        flat = [i for off in offsets for i in got[off]]
        rep = sorted(i for i, n in Counter(flat).items() if n > 1)
        v.check(not rep, "A3:repeat", Q["Q5"], f"the {len(offsets)} pages repeat {len(rep)} recipes, e.g. {rep[:8]}")
        off_slice = [off for off in offsets if got[off] != R.ids[off:off + PAGE]]
        v.check(flat == R.ids, "A3:gap", Q["Q5"],
                f"the {len(offsets)} pages hold {len(flat)} ids in all, R holds {len(R.ids)}; the pages at offsets"
                f" {off_slice} aren't R's slices, e.g. offset {off_slice[:1]} returned"
                f" {[got[o] for o in off_slice[:1]]}, R's slice is {[R.ids[o:o + PAGE] for o in off_slice[:1]]}")


@pytest.mark.parametrize("weight", [None, 0.7])
@pytest.mark.parametrize("user", USERS)
def test_prefixes(user, weight):
    """Diversity on: (0, 5), (0, 10) and (0, 30) are prefixes of (0, 50) in ids and scores (tag A3:prefix).

    `diversity_weight` is left out (None) or 0.7. Each smaller page must hold the first n ids of
    the (0, 50) response in its order, and each recipe's score must be within 1e-9 of its score
    there.

    Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
    Q6 "A recipe has the same `score` on every page."
    """
    v = Violations()
    cfg = dict(apply_diversity=True, diversity_weight=weight)
    big = get200(v, user, offset=0, top_k=50, **cfg)
    if big is not None:
        first = {}
        for i, s in zip(ids_of(big), scores_of(big)):
            first.setdefault(i, s)
        whole = SimpleNamespace(ids=ids_of(big), score=first)
        for n in PREFIXES:
            body = get200(v, user, offset=0, top_k=n, **cfg)
            if body is None:
                continue
            d = slice_ok(body, whole, 0, n)
            v.check("ids" not in d and "order" not in d, "A3:prefix", Q["Q5"],
                    f"against the (0, 50) page: {d.get('ids') or d.get('order')}")
            v.check("score" not in d, "A3:prefix", Q["Q6"], f"against the (0, 50) page: {d.get('score')}")
    v.done()


def test_walk_full_list():
    """Diversity on, user 101: pages of 5 walk R with no repeat and no gap (tags A3:repeat, A3:gap, A3:full, A3:total).

    The list holds min(100, 400 - 12 - 0) = 100 recipes: the spec has 400 recipe ids, 12 of them
    missing from the database (`thai_missing` plus every path's `top_missing`), and nothing is
    excluded. So the walk is offsets 0, 5, ..., 95, every page holds 5 recipes, the pages
    concatenate to R, and every page reports total_candidates len(R) = 100.

    Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
    Q8 "Pages stay full until eligible recipes run out, then short, then empty."
    Q11 "A user's ranked list holds up to 100 recipes"
    Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
    """
    v = Violations()
    cfg = {"apply_diversity": True}
    expected = min(LIST_CAP, N_RECIPES - len(MISSING))
    R = ref({"user": USER, **cfg}, record=v.record)
    if ref_usable(R):
        v.check(len(R.ids) == expected, "A3:total", (Q["Q11"], Q["Q8"]),
                f"R holds {len(R.ids)} recipes; the list should hold min({LIST_CAP}, {N_RECIPES} - {len(MISSING)} missing"
                f" - 0 excluded) = {expected}")
        check_walk(v, USER, cfg, R, expected, full_list=True)
    v.done()


def test_walk_nepali():
    """Diversity on, user 101, the walk filter: pages run full, then short, then empty (tags A3:full, A3:empty, A3:repeat, A3:gap, A3:total, A3:prefix).

    The filter is the spec's `filters.walk`, which the spec's `nepali` recipes match. The list
    holds len(nepali) = 23 recipes: none of them is missing from the database, nothing is excluded,
    and 23 is under the cap of 100. So the pages at offsets 0, 5, 10, 15, 20 and 25 hold 5, 5, 5,
    5, 3 and 0 recipes, concatenate to R, and report total_candidates len(R) = 23. (0, 5), (0, 10)
    and (0, 30) must hold R's first 5, 10 and 30 ids (all 23 for 30).

    Q8 "Pages stay full until eligible recipes run out, then short, then empty."
    Q9 "Excluded recipes, recipes failing the filters and recipes missing from the database never appear or take a position."
    Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
    Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
    """
    v = Violations()
    cfg = {"apply_diversity": True, "filters": SPEC["filters"]["walk"]}
    expected = min(LIST_CAP, len(set(SPEC["nepali"]) - MISSING))
    R = ref({"user": USER, **cfg}, record=v.record)
    if ref_usable(R):
        v.check(len(R.ids) == expected, "A3:total", (Q["Q8"], Q["Q9"]),
                f"R holds {len(R.ids)} recipes; the list should hold the {expected} recipes the filter matches")
        check_walk(v, USER, cfg, R, expected, full_list=False)
        for n in PREFIXES:
            body = get200(v, USER, offset=0, top_k=n, **cfg)
            if body is not None:
                got = ids_of(body)
                v.check(got == R.ids[:n], "A3:prefix", Q["Q5"], f"(0, {n}) returned {got}; R's first {n} are {R.ids[:n]}")
    v.done()
