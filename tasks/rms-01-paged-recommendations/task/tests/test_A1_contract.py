"""A1: the request contract of `offset` (P05; decisions.md D17 and its addendum).

Every request is cold: Redis is flushed before it. The 422 rows expect 422. Every other request
must return 200 with a recommendations list, including an empty page; any other status records
HTTP and skips that response's other checks:
Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
Q8 "Pages stay full until eligible recipes run out, then short, then empty."

The optional-offset, 422 and boundary rows leave `apply_diversity` and `diversity_weight` out of
the request, so they run with the API's default diversity settings. Pages are written
(offset, top_k).
"""
import pytest

from conftest import EXCLUDE, Q, SPEC, USERS, Violations, get200, ids_of, items_of, label, rec, same_score, scores_of

USER = SPEC["users"]["two_tower"]
OVER_100 = [(95, 10), (60, 50), (51, 50)]
BOUNDARY = [(90, 10), (50, 50), (0, 50)]


def test_offset_optional():
    """A request without `offset` is accepted as a page of the same list (tag A1:optional).

    User 101, `top_k` 10, default diversity settings, once without `offset` and once with `offset`
    0. `offset` is optional, so the request without it must get 200; its status is this test's own
    assertion, so another status is tagged A1:optional rather than HTTP. Both responses must report
    the same total_candidates, and a recipe in both must have the same score (within 1e-9). Which
    positions the request without `offset` returns isn't stated, so it isn't checked.

    Q1 "Add an optional integer `offset`."
    Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
    Q6 "A recipe has the same `score` on every page."
    """
    v = Violations()
    status, omitted = rec(USER, top_k=10, apply_diversity=None)
    if not v.check(status == 200 and items_of(omitted) is not None, "A1:optional", Q["Q1"],
                   f"{label(USER, top_k=10)} without offset returned status {status}: {str(omitted)[:200]}"):
        omitted = None
    zero = get200(v, USER, offset=0, top_k=10, apply_diversity=None)
    if omitted is not None and zero is not None:
        ta, tb = omitted.get("total_candidates"), zero.get("total_candidates")
        v.check(ta == tb, "A1:optional", Q["Q2"], f"total_candidates {ta} with offset omitted, {tb} with offset=0")
        sb = dict(zip(ids_of(zero), scores_of(zero)))
        bad = [(i, s, sb[i]) for i, s in zip(ids_of(omitted), scores_of(omitted)) if i in sb and not same_score(s, sb[i])]
        v.check(not bad, "A1:optional", Q["Q6"],
                f"scores differ for {len(bad)} recipes, e.g. (id, offset omitted, offset=0) {bad[:4]}")
    v.done()


def test_negative():
    """A negative `offset` gets 422 (tag A1:422).

    User 101, `offset` -1, `top_k` 10.

    Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
    """
    v = Violations()
    status, body = rec(USER, offset=-1, top_k=10, apply_diversity=None)
    v.check(status == 422, "A1:422", Q["Q3"],
            f"{label(USER, offset=-1, top_k=10)} returned status {status}, not 422: {str(body)[:120]}")
    v.done()


def test_over_100():
    """`offset + top_k` over 100 gets 422 (tag A1:422).

    User 101: (95, 10), (60, 50) and (51, 50) sum to 105, 110 and 101. Every `top_k` stays at
    or below 50.

    Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
    """
    v = Violations()
    for off, k in OVER_100:
        status, body = rec(USER, offset=off, top_k=k, apply_diversity=None)
        v.check(status == 422, "A1:422", Q["Q3"],
                f"{label(USER, offset=off, top_k=k)} (sum {off + k}) returned status {status}, not 422")
    v.done()


def test_boundary():
    """Pages that end inside the 100-recipe list get 200 (tag A1:200).

    User 101: (90, 10) and (50, 50) sum to exactly 100, which isn't over 100; (0, 50) is the first
    half of the list. Their status is this test's own assertion, so a status other than 200 is
    tagged A1:200 rather than HTTP.

    Q3 "Negative offsets, or `offset + top_k` over 100, get 422."
    Q2 "a response returns positions `offset` … `offset + top_k − 1`, with `total_candidates` set to the list's length."
    Q11 "A user's ranked list holds up to 100 recipes"
    """
    v = Violations()
    for off, k in BOUNDARY:
        status, body = rec(USER, offset=off, top_k=k, apply_diversity=None)
        v.check(status == 200, "A1:200", (Q["Q3"], Q["Q2"], Q["Q11"]),
                f"{label(USER, offset=off, top_k=k)} (sum {off + k}) returned status {status}: {str(body)[:200]}")
    v.done()


@pytest.mark.parametrize("user", USERS)
def test_excluded(user):
    """Excluded recipes never appear (tag A1:excluded), on every fallback model.

    `exclude_recipe_ids` is the path's exclude list in the spec: its #1 recipe and the recipes
    sharing that vector (101: 1002, 1011, 1019; 202: 1110, 1116, 1123; 303: 1292, 1301, 1309).
    Diversity off: `top_k` 10 at offsets 0, 10, ..., 90. Diversity on: (0, 50). No returned id may
    be an excluded one.

    Q9 "Excluded recipes, recipes failing the filters and recipes missing from the database never appear or take a position."
    Q4 "For the same user, exclusions, filters and diversity settings:"
    Q10 "This holds for every fallback model and for cached responses."
    """
    v = Violations()
    exclude = EXCLUDE[user]
    requests = [dict(offset=off, top_k=10, apply_diversity=False) for off in range(0, 100, 10)]
    requests.append(dict(offset=0, top_k=50, apply_diversity=True))
    for kw in requests:
        body = get200(v, user, exclude=exclude, **kw)
        if body is not None:
            seen = sorted(set(ids_of(body)) & set(exclude))
            v.check(not seen, "A1:excluded", Q["Q9"], f"{label(user, exclude=exclude, **kw)} returned excluded ids {seen}")
    v.done()
