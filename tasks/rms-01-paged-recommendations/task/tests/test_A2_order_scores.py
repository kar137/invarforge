"""A2: every page is a slice of one ordered list with fixed scores; exclusions change no other score and keep the list in order (P05; D17).

R is ref(cfg): `top_k` 50 at offsets 0 and 50, both cold. ref records any inconsistency of R
itself as REF: a repeated id, or total_candidates that differ between the halves or from R's
length:
Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."

Every request is cold and must return 200 with a recommendations list; any other status records
HTTP and skips that response's other checks. If a half of R fails that way, the checks against R
are skipped:
Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
Q8 "Pages stay full until eligible recipes run out, then short, then empty."

Each test runs once per fallback model, with users 101 (Two-Tower), 202 (ALS) and 303
(popularity):
Q10 "This holds for every fallback model and for cached responses."
"""
import pytest

from conftest import (EXCLUDE, LIST_CAP, MISSING, N_RECIPES, PATH_OF, Q, SCORE_TOL, SPEC, USERS, Violations, get200,
                      ref, ref_usable, same_score, slice_ok)

PAGES = [(0, 5), (5, 5), (10, 5), (0, 15)]
WALK = SPEC["filters"]["walk"]
SETTINGS = {"off": {"apply_diversity": False}, "on": {"apply_diversity": True},
            "on-0.7": {"apply_diversity": True, "diversity_weight": 0.7},
            "on-0.95": {"apply_diversity": True, "diversity_weight": 0.95}}


def top_group(user):
    """Every recipe at the path's highest raw score in the spec, those missing from the database included."""
    order = SPEC["paths"][PATH_OF[user]]["full_order"]
    top = max(e["raw"] for e in order)
    return sorted(e["id"] for e in order if e["raw"] == top)


@pytest.mark.parametrize("with_exclusions", [False, True], ids=["plain", "excluded"])
@pytest.mark.parametrize("user", USERS)
def test_pages(user, with_exclusions):
    """Diversity off: (0, 5), (5, 5), (10, 5) and (0, 15) are slices of R (tags A2:ids, A2:score, A2:total).

    Each response must hold R's ids at its positions, in R's order (A2:ids), and each recipe's
    score must be within 1e-9 of its score in R (A2:score). total_candidates must equal len(R)
    on every response (A2:total), and len(R) must be the spec count (A2:total). The spec has 400
    recipe ids, 12 of them missing from the database (`thai_missing` plus every path's
    `top_missing`). Plain: nothing excluded, so min(100, 400 - 12) = 100. Excluded: every
    request sends the path's exclude list in the spec (101: 1002, 1011, 1019; 202: 1110, 1116,
    1123; 303: 1292, 1301, 1309; none of them missing), which take no position, so the list is
    still min(100, 400 - 12 - 3) = 100.

    Q5 "The list doesn't depend on `offset` or `top_k`: at the same offset, `top_k = n` returns the first n items of any larger `top_k`."
    Q6 "A recipe has the same `score` on every page."
    Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
    Q11 "A user's ranked list holds up to 100 recipes"
    Q8 "Pages stay full until eligible recipes run out, then short, then empty."
    Q9 "Excluded recipes, recipes failing the filters and recipes missing from the database never appear or take a position."
    Q4 "For the same user, exclusions, filters and diversity settings:"
    """
    v = Violations()
    kw = {"apply_diversity": False}
    if with_exclusions:
        kw["exclude"] = EXCLUDE[user]
    gone = MISSING | set(kw.get("exclude", ()))
    expected = min(LIST_CAP, N_RECIPES - len(gone))
    R = ref({"user": user, **kw}, record=v.record)
    if ref_usable(R):
        v.check(len(R.ids) == expected, "A2:total", (Q["Q11"], Q["Q8"], Q["Q9"]),
                f"R holds {len(R.ids)} recipes; the list should hold min({LIST_CAP}, {N_RECIPES} - {len(MISSING)} missing"
                f" - {len(gone) - len(MISSING)} excluded) = {expected}")
        for off, k in PAGES:
            body = get200(v, user, offset=off, top_k=k, **kw)
            if body is None:
                continue
            d = slice_ok(body, R, off, k)
            v.check("ids" not in d and "order" not in d, "A2:ids", Q["Q5"], d.get("ids") or d.get("order"))
            v.check("score" not in d, "A2:score", Q["Q6"], d.get("score"))
            v.check("total" not in d, "A2:total", Q["Q2"], d.get("total"))
    v.done()


@pytest.mark.parametrize("filtered", [False, True], ids=["plain", "walk"])
@pytest.mark.parametrize("user", USERS)
def test_order(user, filtered):
    """Diversity off: R is ordered by score, equal scores by lower recipe id (tag A2:order).

    Plain: no filters. Walk: the spec's `filters.walk`, whose 23 recipes (all in the database)
    sit at final positions 16-69 of every path; on Two-Tower they share one score, so their order
    is by id. For every two consecutive items of R: scores within 1e-9 count as equal, and then
    the first id must be the lower; otherwise the first score must be the higher.

    Q7 "Without diversity re-ranking the list is ordered by score, equal scores by lower recipe id."
    Q4 "For the same user, exclusions, filters and diversity settings:"
    """
    v = Violations()
    cfg = {"user": user, "apply_diversity": False}
    if filtered:
        cfg["filters"] = WALK
    R = ref(cfg, record=v.record)
    if ref_usable(R):
        bad = []
        for k in range(len(R.ids) - 1):
            a, b, sa, sb = R.ids[k], R.ids[k + 1], R.scores[k], R.scores[k + 1]
            numbers = all(isinstance(x, (int, float)) for x in (sa, sb)) and all(isinstance(x, int) for x in (a, b))
            if not numbers:
                ok = False
            elif abs(sa - sb) <= SCORE_TOL:
                ok = a < b
            else:
                ok = sa > sb
            if not ok:
                bad.append((k, a, b, sa, sb))
        v.check(not bad, "A2:order", Q["Q7"],
                f"{len(bad)} of {max(len(R.ids) - 1, 0)} consecutive pairs of R are out of order, e.g."
                f" (position, id, next id, score, next score) {bad[:4]}")
    v.done()


@pytest.mark.parametrize("diversity", [False, True], ids=["off", "on"])
@pytest.mark.parametrize("user", USERS)
def test_exclusion_scores(user, diversity):
    """Excluding the recipes at the top of the ranking changes no other recipe's score (tag A2:excl).

    R is ref for the user with diversity off, or on with the default weight. RX is ref for the
    same settings with `exclude_recipe_ids` set to every recipe at the path's highest raw score
    in the spec, those missing from the database included (101: 1002, 1007, 1011, 1019;
    202: 1110; 303: 1288, 1292). Every recipe in both R and RX must have the same score in both,
    within 1e-9.

    Q12 "Exclusions never change another recipe's `score`."
    """
    v = Violations()
    cfg = {"user": user, "apply_diversity": diversity}
    R = ref(cfg, record=v.record)
    RX = ref({**cfg, "exclude": top_group(user)}, record=v.record)
    if ref_usable(R) and ref_usable(RX):
        both = [rid for rid in RX.score if rid in R.score]
        changed = [(rid, RX.score[rid], R.score[rid]) for rid in both if not same_score(RX.score[rid], R.score[rid])]
        v.check(not changed, "A2:excl", Q["Q12"],
                f"excluding {top_group(user)} changed the score of {len(changed)} of the {len(both)} recipes in both lists,"
                f" e.g. (id, with the exclusions, without) {changed[:4]}")
    v.done()


@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("user", USERS)
def test_exclusion_keeps_list(user, setting):
    """Excluding recipes outside the list leaves it unchanged (tag A2:keep); excluding recipes in it moves the rest up in order (tag A2:up).

    R is ref for the user with diversity off, or on with the default weight, 0.7 or 0.95.

    Outside: each exclusion set holds only recipes outside R: the spec's Thai recipes (the 20
    lowest-scored on every path) that R doesn't hold, and, with diversity on, the recipes at
    positions 50-99 of the user's diversity-off list that R doesn't hold. With a set excluded, the
    list must be R again: the same ids in the same order, each score within 1e-9 of R's, and the
    same total_candidates (A2:keep).

    Inside: three steps, each excluding recipes the list holds on top of the earlier ones. R1 is ref
    with R's first two recipes excluded, R2 adds R1's first and second-to-last, and R3 adds R2's
    first and third-to-last. The second and third steps also exclude a recipe near the end, so a
    refill that reorders the end is caught. Each list must start with the previous list's other
    recipes, in that list's order (A2:up). None of the excluded recipes is missing from the
    database, so each list still holds min(100, 400 - 12 - its 2, 4 or 6 exclusions) = 100 recipes
    (A2:up). The steps stop at the first one that fails, since the next would build on a list
    already shown wrong.

    Q13 "Excluding recipes the list doesn't hold leaves it unchanged."
    Q14 "Excluding recipes it holds removes them, and the rest move up in the same order."
    Q8 "Pages stay full until eligible recipes run out, then short, then empty."
    Q11 "A user's ranked list holds up to 100 recipes"
    """
    v = Violations()
    cfg = {"user": user, **SETTINGS[setting]}
    R = ref(cfg, record=v.record)
    if ref_usable(R):
        outside = {"Thai": sorted(set(SPEC["thai"]) - set(R.ids))}
        if cfg["apply_diversity"]:
            plain = ref({"user": user, "apply_diversity": False}, record=v.record)
            if ref_usable(plain):
                outside["positions 50-99 without diversity"] = sorted(set(plain.ids[50:100]) - set(R.ids))
        for name, exclude in outside.items():
            if not exclude:
                continue
            RX = ref({**cfg, "exclude": exclude}, record=v.record)
            if not ref_usable(RX):
                continue
            moved = [(k, a, b) for k, (a, b) in enumerate(zip(R.ids, RX.ids)) if a != b]
            rescored = [(rid, RX.score[rid], R.score[rid]) for rid in R.ids
                        if rid in RX.score and not same_score(RX.score[rid], R.score[rid])]
            v.check(RX.ids == R.ids and not rescored and RX.total == R.total, "A2:keep", Q["Q13"],
                    f"excluding the {len(exclude)} {name} recipes outside the list changed it: {len(RX.ids)} ids against"
                    f" {len(R.ids)}, total {RX.total} against {R.total}, {len(moved)} positions differ, e.g."
                    f" (position, without, with) {moved[:4]}; {len(rescored)} scores differ, e.g. {rescored[:3]}")
        before, excluded = R, []
        for step in (lambda L: L.ids[:2], lambda L: [L.ids[0], L.ids[-2]], lambda L: [L.ids[0], L.ids[-3]]):
            if len(before.ids) < 3:
                break
            more = step(before)
            excluded = excluded + more
            after = ref({**cfg, "exclude": excluded}, record=v.record)
            if not ref_usable(after):
                break
            rest = [rid for rid in before.ids if rid not in more]
            gone = MISSING | set(excluded)
            expected = min(LIST_CAP, N_RECIPES - len(gone))
            first = next((k for k, (a, b) in enumerate(zip(rest, after.ids)) if a != b), None)
            kept = v.check(after.ids[:len(rest)] == rest, "A2:up", Q["Q14"],
                           f"with {excluded} excluded, the list doesn't start with the {len(rest)} recipes left of the list"
                           f" before excluding {more}, in their order: first difference at position {first},"
                           f" {rest[first:first + 3] if first is not None else rest[len(after.ids):len(after.ids) + 3]} expected,"
                           f" {after.ids[first:first + 3] if first is not None else []} returned")
            full = v.check(len(after.ids) == expected, "A2:up", (Q["Q8"], Q["Q11"]),
                           f"with {excluded} excluded, the list holds {len(after.ids)} recipes; it should hold min({LIST_CAP},"
                           f" {N_RECIPES} - {len(MISSING)} missing - {len(gone) - len(MISSING)} excluded) = {expected}")
            if not (kept and full):
                break
            before = after
    v.done()
