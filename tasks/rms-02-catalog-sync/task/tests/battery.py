"""The battery: the requests every sync scenario compares, and what a comparison sees.

Each scenario sends these 39 requests to the live server before and after its syncs, and to
the restarted server. A request's `groups` give its facet tag in each blocker that compares it,
at most one tag per blocker. B1 and B2 compare only the requests tagged for them; B3-B7 compare
every request. Diversity-off requests send `apply_diversity: false`, because the API default is
true; the default-diversity requests send neither diversity field.

X and Y are the warm-cache checks. The live server sends them, unflushed, as its last requests
before a sync and as its first requests after it. The recommendation cache key holds the user,
top_k, exclusions and filters but not the diversity settings, so no other request shares their
key.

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

CUISINE = "Thai"
COOK_FILTER = {"max_cook_time": 105, "difficulty": "easy"}
CALORIES_FILTER = {"max_calories": 600}
# Two recipes the typed edits change, one the conversions change, and one no scenario touches.
EXCLUDE = [1015, 1004, 1208, 1075]
SIMILAR_TO = {
    "edited": 1284,       # mapped; its features change in the typed edits
    "neighbour": 1023,    # mapped, never edited; an edited recipe is among its nearest
    "mapped-new": 1303,   # mapped but not in the startup catalog; the new-recipe scenario appends it
    "unmapped": 1401,     # unmapped; the new-recipe scenario appends it
    "unknown": 9999,      # in no pool, mapping or catalog
}


class Request(NamedTuple):
    name: str
    path: str
    body: dict
    groups: tuple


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
X = Request("warm-x", RECIPES, {"user_id": POPULARITY_USER, "top_k": 11, "apply_diversity": False},
            ("B1:cache", "B3:unmapped", "B4:convert", "B5:phantom", "B6:@k", "B7:after"))
Y = Request("warm-y", RECIPES, {"user_id": TWO_TOWER_USERS[0], "top_k": 9},
            ("B2:cache", "B3:mapped", "B4:unknown", "B5:phantom", "B6:@k", "B7:before"))

# Facet tags per request, B1-B5 (every request is also B6:@k, and B7:before or B7:after as below).
GROUPS = {
    "u101-plain": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u101-default": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u101-cuisine": ("B2:tt", "B3:unmapped", "B4:convert", "B5:partial"),
    "u101-cook": ("B2:tt", "B3:empty", "B4:convert", "B5:applied"),
    "u101-excl": ("B2:tt", "B3:mapped", "B4:order", "B5:phantom"),
    "u101-cal": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u102-plain": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u102-default": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u102-cuisine": ("B2:tt", "B3:unmapped", "B4:convert", "B5:partial"),
    "u102-cook": ("B2:tt", "B3:empty", "B4:convert", "B5:applied"),
    "u102-excl": ("B2:tt", "B3:mapped", "B4:order", "B5:phantom"),
    "u102-cal": ("B2:tt", "B3:mapped", "B4:unknown", "B5:phantom"),
    "u202-plain": ("B3:mapped", "B4:order", "B5:phantom"),
    "u202-default": ("B2:mmr", "B3:mapped", "B4:order", "B5:phantom"),
    "u202-cuisine": ("B3:unmapped", "B4:order", "B5:partial"),
    "u202-cook": ("B2:mmr", "B3:empty", "B4:order", "B5:applied"),
    "u202-excl": ("B3:mapped", "B4:order", "B5:phantom"),
    "u202-cal": ("B3:mapped", "B4:unknown", "B5:phantom"),
    "u303-plain": ("B1:pop", "B3:unmapped", "B4:convert", "B5:phantom"),
    "u303-default": ("B2:mmr", "B3:unmapped", "B4:convert", "B5:phantom"),
    "u303-cuisine": ("B1:pop", "B3:unmapped", "B4:convert", "B5:partial"),
    "u303-cook": ("B2:mmr", "B3:empty", "B4:order", "B5:applied"),
    "u303-excl": ("B1:pop", "B3:unmapped", "B4:convert", "B5:phantom"),
    "u303-cal": ("B1:pop", "B3:unmapped", "B4:unknown", "B5:phantom"),
    "batch-on": ("B2:batch", "B3:mapped", "B4:convert", "B5:phantom"),
    "batch-off": ("B2:batch", "B3:mapped", "B4:convert", "B5:phantom"),
    "cold-thai": ("B1:cold", "B3:unmapped", "B4:convert", "B5:partial"),
    "cold-quick": ("B1:cold", "B3:empty", "B4:convert", "B5:phantom"),
    "cold-vegan-easy": ("B1:cold", "B3:empty", "B4:order", "B5:applied"),
    "cold-italian": ("B1:cold", "B3:empty", "B4:convert", "B5:phantom"),
    "cold-excl": ("B1:cold", "B3:unmapped", "B4:convert", "B5:phantom"),
    "sim-edited": ("B2:similar", "B3:mapped", "B4:order", "B5:phantom"),
    "sim-neighbour": ("B2:similar", "B3:mapped", "B4:order", "B5:phantom"),
    "sim-mapped-new": ("B2:similar", "B3:mapped", "B4:order", "B5:phantom"),
    "sim-unmapped": ("B2:similar", "B3:unmapped", "B4:order", "B5:phantom"),
    "sim-unknown": ("B2:similar", "B3:unmapped", "B4:order", "B5:phantom"),
    "users-101": ("B3:mapped", "B4:order", "B5:phantom"),
}


# B7: the requests whose answers show the fraction sent before the append that empties
# cook_time (B7:before); every other request carries B7:after.
B7_BEFORE = frozenset({"u101-plain", "u101-default", "u101-excl", "sim-neighbour"})


def _tags(name):
    return GROUPS[name] + ("B6:@k", "B7:before" if name in B7_BEFORE else "B7:after")


def _battery():
    out = []
    for user in USER_IDS:
        for variant in VARIANTS:
            name = f"u{user}-{variant}"
            out.append(Request(name, RECIPES, _recipes(user, variant), _tags(name)))
    for name, top_k, extra in (("batch-on", 6, {}), ("batch-off", 5, {"apply_diversity": False})):
        body = {"user_ids": [TWO_TOWER_USERS[0], ALS_USER, POPULARITY_USER], "top_k": top_k, **extra}
        out.append(Request(name, BATCH, body, _tags(name)))
    for name, (prefs, exclude) in COLD_STARTS.items():
        body = {"preferences": prefs, "top_k": COLD_TOP_K, "exclude_recipe_ids": exclude}
        out.append(Request(name, COLD_START, body, _tags(name)))
    for role, rid in SIMILAR_TO.items():
        name = f"sim-{role}"
        out.append(Request(name, SIMILAR, {"recipe_id": rid, "top_k": SIMILAR_TOP_K}, _tags(name)))
    body = {"user_id": TWO_TOWER_USERS[0], "top_k": 5}
    out.append(Request("users-101", USERS, body, _tags("users-101")))
    return tuple(out)


BATTERY = _battery()
WARM = (X, Y)
ALL = BATTERY + WARM
BY_NAME = {r.name: r for r in ALL}


def tag_for(request, blocker):
    """The request's tag in `blocker` ("B1".."B7"), or None when that blocker doesn't compare it."""
    return next((t for t in request.groups if t.split(":")[0] == blocker), None)


def compared(blocker):
    """The requests `blocker` compares, in battery order (X and Y last)."""
    return [r for r in ALL if tag_for(r, blocker)]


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
        return [f"{where}ids {got_ids}, restart {want_ids}"]
    for w, g in zip(want, got):
        for field, value in w.items():
            other = g.get(field)
            if field in SCORE_FIELDS:
                numbers = isinstance(other, (int, float)) and isinstance(value, (int, float))
                if not (numbers and abs(other - value) <= tol):
                    out.append(f"{where}{field} of {w[key]} {other!r}, restart {value!r}")
            elif other != value:
                out.append(f"{where}{field} of {w[key]} {other!r}, restart {value!r}")
    return out


def differences(want, got, tol):
    """How projection `got` (live) differs from `want` (restart): a list of one-line details."""
    (want_status, want_body), (got_status, got_body) = want, got
    if want_status != got_status:
        return [f"status {got_status}, restart {want_status}"]
    if want_body is None:
        return []
    out = [f"{k} {got_body.get(k)!r}, restart {v!r}" for k, v in want_body.items()
           if k not in ("recommendations", "results", "similar_users") and got_body.get(k) != v]
    if "results" in want_body:
        want_users = [r["user_id"] for r in want_body["results"]]
        got_users = [r["user_id"] for r in got_body["results"]]
        if want_users != got_users:
            return out + [f"results for users {got_users}, restart {want_users}"]
        for w, g in zip(want_body["results"], got_body["results"]):
            where = f"user {w['user_id']}: "
            out += _items_differences(where, w["recommendations"], g["recommendations"], "recipe_id", tol)
    elif "similar_users" in want_body:
        out += _items_differences("", want_body["similar_users"], got_body["similar_users"], "user_id", tol)
    else:
        out += _items_differences("", want_body["recommendations"], got_body["recommendations"], "recipe_id", tol)
    return out
