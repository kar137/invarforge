"""The battery: the requests the reload blockers compare, and what a comparison sees.

43 requests: /recipes for users 101 and 102 (Two-Tower at v1), 202 (ALS) and 303 (popularity)
in six variants each; one plain /recipes for each routing user 108, 109, 204 and 205, who change
model between the file sets; two batch requests; five cold-starts; five similar-recipes requests;
similar users for 101; and the warm checks X and Y. Diversity-off requests send
`apply_diversity: false`, because the API default is true; the default-diversity requests send
neither diversity field.

X and Y are the warm checks: the live server sends them without flushing its cache, so the
answer it holds from before a reload can show through. The recommendation cache key holds the
user, top_k, exclusions and filters but not the diversity settings, so no other request shares
their key. `warm` sends one of them, or `users-101`, unflushed and also returns the `cached`
flag, which `project` drops; a fresh start's first answer is `cached: false`.

At a checkpoint without a Two-Tower model, only the 25 requests in NO_TT are compared. The 18
others answer there through quirks of the base code without a Two-Tower model (filters and
cold-start preferences are skipped when there is no feature service, and similar users fall
back to the ALS user mapping), which the prompt doesn't settle.

R1_TAGS gives each request R1 compares its facet tag; r2_tt_tag and R4_CATALOG give the tags R2
and R4 use where they differ by request.

`project` reduces a response to the fields a comparison sees: the status, and for a 200 the ids
in order, every recommendation field, the scores, `model_used`, `total_candidates` and the batch
counts. `differences` compares two projections, scores within a tolerance.

Standard library only; nothing here imports the service.
"""
from typing import NamedTuple

RECIPES = "/api/recommendations/recipes"
BATCH = "/api/recommendations/batch"
COLD_START = "/api/recommendations/cold-start"
SIMILAR = "/api/recommendations/recipes/similar"
USERS = "/api/recommendations/users"

TWO_TOWER_USERS = (101, 102)
ALS_USER = 202
POPULARITY_USER = 303
USER_IDS = (*TWO_TOWER_USERS, ALS_USER, POPULARITY_USER)
# Users who change model between the file sets (the world's routing table).
ROUTING_USERS = (108, 109, 204, 205)

CUISINE = "Thai"
COOK_FILTER = {"max_cook_time": 105, "difficulty": "easy"}
CALORIES_FILTER = {"max_calories": 600}
EXCLUDE = [1015, 1004, 1208, 1075]
SIMILAR_TO = {
    "catalog-a": 1284,        # a catalog recipe the Two-Tower mappings know
    "catalog-b": 1023,        # another one
    "not-in-catalog": 1303,   # mapped, but not in the catalog, so it has no precomputed embedding
    "unmapped": 1401,         # in no Two-Tower mapping
    "unknown": 9999,          # in no pool, mapping or catalog
}


class Request(NamedTuple):
    name: str
    path: str
    body: dict


def _recipes(user, variant):
    off = {"apply_diversity": False}
    return {
        "plain": {"user_id": user, "top_k": 10, **off},
        "default": {"user_id": user, "top_k": 12},
        "cuisine": {"user_id": user, "top_k": 9, "filters": {"cuisine": CUISINE}, **off},
        "cook": {"user_id": user, "top_k": 7, "filters": dict(COOK_FILTER), "diversity_weight": 0.7},
        "excl": {"user_id": user, "top_k": 8, "exclude_recipe_ids": list(EXCLUDE), **off},
        "cal": {"user_id": user, "top_k": 6, "filters": dict(CALORIES_FILTER), **off},
    }[variant]


VARIANTS = ("plain", "default", "cuisine", "cook", "excl", "cal")
COLD_STARTS = {
    "cold-thai": ({"cuisine_preferences": [CUISINE]}, []),
    "cold-quick": ({"max_cook_time": 30}, []),
    "cold-vegan-easy": ({"dietary_preferences": ["Vegan"], "difficulty_preference": "easy"}, []),
    "cold-italian": ({"cuisine_preferences": ["Italian"], "max_cook_time": 90}, []),
    "cold-excl": ({"dietary_preferences": ["Vegetarian"]}, list(EXCLUDE)),
}
COLD_TOP_K = 8
SIMILAR_TOP_K = 6
X = Request("warm-x", RECIPES, {"user_id": POPULARITY_USER, "top_k": 11, "apply_diversity": False})
Y = Request("warm-y", RECIPES, {"user_id": TWO_TOWER_USERS[0], "top_k": 9})


def _battery():
    out = []
    for user in USER_IDS:
        for variant in VARIANTS:
            out.append(Request(f"u{user}-{variant}", RECIPES, _recipes(user, variant)))
    for user in ROUTING_USERS:
        out.append(Request(f"route-{user}", RECIPES, _recipes(user, "plain")))
    for name, top_k, extra in (("batch-on", 6, {}), ("batch-off", 5, {"apply_diversity": False})):
        body = {"user_ids": [TWO_TOWER_USERS[0], ALS_USER, POPULARITY_USER], "top_k": top_k, **extra}
        out.append(Request(name, BATCH, body))
    for name, (prefs, exclude) in COLD_STARTS.items():
        body = {"preferences": prefs, "top_k": COLD_TOP_K, "exclude_recipe_ids": exclude}
        out.append(Request(name, COLD_START, body))
    for role, rid in SIMILAR_TO.items():
        out.append(Request(f"sim-{role}", SIMILAR, {"recipe_id": rid, "top_k": SIMILAR_TOP_K}))
    out.append(Request("users-101", USERS, {"user_id": TWO_TOWER_USERS[0], "top_k": 5}))
    return tuple(out)


BATTERY = _battery()
WARM = (X, Y)
REQUESTS = BATTERY + WARM
BY_NAME = {r.name: r for r in REQUESTS}
USERS_101 = BY_NAME["users-101"]

# The requests compared at a checkpoint without a Two-Tower model.
NO_TT = tuple(
    [f"u{user}-{variant}" for user in USER_IDS for variant in ("plain", "default", "excl")]
    + [f"route-{user}" for user in ROUTING_USERS]
    + ["batch-on", "batch-off"]
    + [f"sim-{role}" for role in SIMILAR_TO]
    + [X.name, Y.name])

# R1 (v1 to v2): each request it compares, with its facet tag. Each answer differs between a
# fresh start on v1 and one on v2; the others (popularity without diversity, cold-start, 303's
# default diversity, whose picks coincide, and the similar-recipes requests that answer 404 on
# both) can't show a stale load.
R1_TAGS = {
    **{f"u{user}-{variant}": "R1:tt" for user in TWO_TOWER_USERS for variant in VARIANTS},
    "batch-on": "R1:tt",
    "batch-off": "R1:tt",
    f"u{ALS_USER}-default": "R1:mmr",
    f"u{ALS_USER}-cook": "R1:mmr",
    f"u{POPULARITY_USER}-cook": "R1:mmr",
    **{f"u{ALS_USER}-{variant}": "R1:als" for variant in ("plain", "cuisine", "excl", "cal")},
    **{f"route-{user}": "R1:route" for user in ROUTING_USERS},
    "sim-catalog-a": "R1:similar",
    "sim-catalog-b": "R1:similar",
    "users-101": "R1:fs",
}

# Battery answers that read the catalog's popularity order at v1: the popularity users and
# cold-start. (X reads it too; R4 checks it warm, with the cached flag.)
R4_CATALOG = frozenset(
    [f"u{POPULARITY_USER}-{variant}" for variant in VARIANTS]
    + list(COLD_STARTS) + ["route-109", "route-205"])


def diversity_on(request):
    """Whether the request asks for MMR re-ranking (the API default is on)."""
    return request.path in (RECIPES, BATCH) and request.body.get("apply_diversity", True)


def r2_tt_tag(request):
    """R2's tag for a NO_TT request after the Two-Tower files are removed."""
    if request.path == SIMILAR:
        return "R2:similar"
    return "R2:mmr" if diversity_on(request) else "R2:tt"


def warm(server, name):
    """Send request `name` to `server` without flushing its cache: (status, projection, cached).

    `cached` is the response's `cached` flag (/recipes only), or None when it has none.
    """
    request = BY_NAME[name]
    status, body = server.post(request.path, request.body, flush=False)
    cached = body.get("cached") if isinstance(body, dict) else None
    return status, project(request.path, status, body), cached


# What a comparison sees of a 200 response, by field.
ITEM_FIELDS = ("recipe_id", "title", "score", "reason", "cuisine", "dietary_type", "cook_time", "difficulty",
               "calories_per_serving", "avg_rating", "chef", "likes", "comments")
LIST_FIELDS = ("user_id", "model_used", "total_candidates")
BATCH_FIELDS = ("model_used", "total_users", "successful_count", "failed_count")
USERS_FIELDS = ("user_id", "model_used")
SIMILAR_USER_FIELDS = ("user_id", "similarity_score", "common_preferences")
SCORE_FIELDS = ("score", "similarity_score")


def _pick(d, fields):
    return {f: d.get(f) for f in fields}


def project(path, status, body):
    """(status, the compared fields of a 200 body, or None for any other status)."""
    if status != 200 or not isinstance(body, dict):
        return status, None
    if path == BATCH:
        out = _pick(body, BATCH_FIELDS)
        out["results"] = [{"user_id": r.get("user_id"),
                           "recommendations": [_pick(i, ITEM_FIELDS) for i in r.get("recommendations") or []]}
                          for r in body.get("results") or []]
    elif path == USERS:
        out = _pick(body, USERS_FIELDS)
        out["similar_users"] = [_pick(u, SIMILAR_USER_FIELDS) for u in body.get("similar_users") or []]
    else:
        out = _pick(body, LIST_FIELDS)
        out["recommendations"] = [_pick(i, ITEM_FIELDS) for i in body.get("recommendations") or []]
    return status, out


def _items_differences(where, want, got, key, tol):
    out = []
    want_ids, got_ids = [i[key] for i in want], [i[key] for i in got]
    if want_ids != got_ids:
        return [f"{where}ids {got_ids}, fresh start {want_ids}"]
    for w, g in zip(want, got):
        for field, value in w.items():
            other = g.get(field)
            if field in SCORE_FIELDS:
                numbers = isinstance(other, (int, float)) and isinstance(value, (int, float))
                if not (numbers and abs(other - value) <= tol):
                    out.append(f"{where}{field} of {w[key]} {other!r}, fresh start {value!r}")
            elif other != value:
                out.append(f"{where}{field} of {w[key]} {other!r}, fresh start {value!r}")
    return out


def differences(want, got, tol):
    """How projection `got` (live) differs from `want` (fresh start): a list of one-line details."""
    (want_status, want_body), (got_status, got_body) = want, got
    if want_status != got_status:
        return [f"status {got_status}, fresh start {want_status}"]
    if want_body is None:
        return []
    out = [f"{k} {got_body.get(k)!r}, fresh start {v!r}" for k, v in want_body.items()
           if k not in ("recommendations", "results", "similar_users") and got_body.get(k) != v]
    if "results" in want_body:
        want_users = [r["user_id"] for r in want_body["results"]]
        got_users = [r["user_id"] for r in got_body["results"]]
        if want_users != got_users:
            return out + [f"results for users {got_users}, fresh start {want_users}"]
        for w, g in zip(want_body["results"], got_body["results"]):
            where = f"user {w['user_id']}: "
            out += _items_differences(where, w["recommendations"], g["recommendations"], "recipe_id", tol)
    elif "similar_users" in want_body:
        out += _items_differences("", want_body["similar_users"], got_body["similar_users"], "user_id", tol)
    else:
        out += _items_differences("", want_body["recommendations"], got_body["recommendations"], "recipe_id", tol)
    return out
