#!/usr/bin/env python3
"""Generate the synthetic development world for the ML backend.

usage: devdata.py --out DIR [--repo /repo/ML_Backend]

Writes, under DIR:
  models/two_tower/{two_tower_model.pth,model_config.pkl,scalers.pkl}
  models/als_model_20250101_000000.pkl
  processed/mappings.pkl
  data/recipes.csv
  seed.sql   (schema, users 1-10, all recipes, recipe comments)

The world is generic: 20,000 catalog recipes (ids 1-20000, rows in random order), 20 Two-Tower
users (ids 1-20) and 17 ALS users (ids 1-5 and 21-32). Ids 20001-20050 are known to the trained
models (ID mapping, Two-Tower embeddings, ALS items) and to the database, but have no catalog row.
The catalog has no calories column: calories_per_serving lives in the database, and it is still a
Two-Tower recipe feature, which the feature service reads as 0.0 for every catalog row.

The Two-Tower weights use the repo's own TwoTowerModel, wired so that the recipe tower computes

  embedding = normalize(E[idx] + F @ x),   x = (cook_time, calories_per_serving, popularity_score)

F has at most one feature per embedding dimension, with power-of-two weights, and E is on the k/16
grid in [2, 4]. Each pre-normalisation component is therefore E plus at most one exact product,
rounded once whatever the batch shape, and every user-recipe cosine is positive. The user tower
returns its embedding unchanged (its one feature, age, has zero weight).

Every artifact is built and checked in memory before any file is written; a failed check exits
non-zero. All randomness comes from numpy.random.default_rng(15), drawn in a fixed order, so the
output is reproducible.
"""
import argparse
import csv
import hashlib
import io
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CUISINES = ["Italian", "Indian", "Mexican", "Chinese", "Japanese", "Thai", "American"]
DIETARY_TYPES = ["Vegan", "Vegetarian", "Non-Vegetarian"]
DIFFICULTIES = ["Easy", "Medium", "Hard"]
CSV_COLUMNS = ["recipe_id", "title", "cuisine", "dietary_type", "cook_time", "difficulty",
               "avg_rating", "popularity_score"]
CSV_INT_COLUMNS = ["recipe_id", "cook_time"]
CSV_FLOAT_COLUMNS = ["avg_rating", "popularity_score"]

N_CATALOG = 20000
N_MAPPED = 20050  # ids N_CATALOG+1 .. N_MAPPED are mapped and in the database, not in the catalog
TT_USERS = list(range(1, 21))
ALS_USERS = list(range(1, 6)) + list(range(21, 33))
DB_USERS = list(range(1, 11))
N_COMMENTS = 30
EMBEDDING_DIM = 32
USER_FEATURE_COLS = ["age"]
RECIPE_FEATURE_COLS = ["cook_time", "calories_per_serving", "popularity_score"]
HIDDEN_DIM = 2 * (EMBEDDING_DIM + len(RECIPE_FEATURE_COLS))
# recipe feature -> (weight, embedding dims it adds to)
FEATURE_WEIGHTS = {
    "cook_time": (2.0 ** -6, range(0, 8)),
    "calories_per_serving": (2.0 ** -9, range(8, 12)),
    "popularity_score": (2.0 ** 0, range(12, 20)),
}
GRID_STEPS = (32, 64)  # recipe embedding entries are k/16 for k in this inclusive range: [2, 4]
ALS_FACTORS = 8
ALS_FILE = "als_model_20250101_000000.pkl"
PICKLE_PROTOCOL = 4
ATOL = 1e-6


def check(ok, what):
    if not ok:
        sys.exit(f"devdata: check failed: {what}")


def pickled(obj):
    return pickle.dumps(obj, protocol=PICKLE_PROTOCOL)


def matches_catalog(got, want):
    """Frame equality for catalog columns, except that floats may differ by about 1e-16:
    read_csv's default float parser does not round-trip every repr-written value exactly."""
    got, want = got.reset_index(drop=True), want.reset_index(drop=True)
    if list(got.columns) != list(want.columns) or len(got) != len(want):
        return False
    return all(
        np.allclose(got[c].to_numpy(), want[c].to_numpy(), rtol=0, atol=1e-15) if c in CSV_FLOAT_COLUMNS
        else (got[c] == want[c]).all()
        for c in got.columns)


def sql_str(s):
    return "'" + s.replace("'", "''") + "'"


def feature_map(torch):
    """The EMBEDDING_DIM x len(RECIPE_FEATURE_COLS) matrix F, from FEATURE_WEIGHTS."""
    fmap = torch.zeros(EMBEDDING_DIM, len(RECIPE_FEATURE_COLS))
    for j, col in enumerate(RECIPE_FEATURE_COLS):
        weight, dims = FEATURE_WEIGHTS[col]
        fmap[list(dims), j] = weight
    return fmap


def tower_state(prefix, emb_name, emb, fmap, torch):
    """Weights that make an encoder return emb + fmap @ features, before normalisation:
    fc.0 = [I; -I] over [emb; features] (rows past 2(d+f) are zero padding), ReLU, fc.3 = I, ReLU,
    fc.6 = [P, -P] with P = [I | fmap], so P relu(z) - P relu(-z) = P z; every bias is 0."""
    d, f = fmap.shape
    n_in, h = d + f, HIDDEN_DIM
    p = torch.cat([torch.eye(d), fmap], dim=1)
    fc0 = torch.zeros(h, n_in)
    fc0[:n_in] = torch.eye(n_in)
    fc0[n_in:2 * n_in] = -torch.eye(n_in)
    fc6 = torch.zeros(d, h)
    fc6[:, :n_in] = p
    fc6[:, n_in:2 * n_in] = -p
    return {
        f"{prefix}.{emb_name}.weight": torch.from_numpy(emb),
        f"{prefix}.fc.0.weight": fc0,
        f"{prefix}.fc.0.bias": torch.zeros(h),
        f"{prefix}.fc.3.weight": torch.eye(h),
        f"{prefix}.fc.3.bias": torch.zeros(h),
        f"{prefix}.fc.6.weight": fc6,
        f"{prefix}.fc.6.bias": torch.zeros(d),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default="/repo/ML_Backend")
    args = ap.parse_args()

    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        sys.exit(f"devdata: {out} is not empty")

    sys.dont_write_bytecode = True
    sys.path.insert(0, args.repo)
    import torch
    from api.models.model_loader import TwoTowerModel
    from api.services.feature_service import FeatureService

    rng = np.random.default_rng(15)
    n = N_MAPPED
    cuisine = rng.integers(0, len(CUISINES), n)
    dietary = rng.integers(0, len(DIETARY_TYPES), n)
    difficulty = rng.integers(0, len(DIFFICULTIES), n)
    cook_time = rng.integers(10, 121, n)
    calories = rng.integers(150, 901, n)
    avg_rating = np.round(rng.uniform(3.0, 5.0, n), 1)
    popularity = rng.uniform(0.0, 1.0, n)
    author = rng.integers(DB_USERS[0], DB_USERS[-1] + 1, n)
    likes = rng.integers(0, 500, n)
    row_order = rng.permutation(N_CATALOG)
    user_emb = rng.uniform(0.0, 1.0, (len(TT_USERS), EMBEDDING_DIM)).astype(np.float32)
    recipe_emb = (rng.integers(GRID_STEPS[0], GRID_STEPS[1] + 1, (n, EMBEDDING_DIM)) / 16).astype(np.float32)
    als_user = rng.uniform(0.0, 1.0, (len(ALS_USERS), ALS_FACTORS))
    als_item = rng.uniform(0.0, 1.0, (n, ALS_FACTORS))
    comment_recipes = rng.integers(1, N_CATALOG + 1, N_COMMENTS)

    recipe_ids = list(range(1, n + 1))  # recipe id r is row r-1 of every per-recipe array
    recipes = [{
        "recipe_id": rid,
        "title": f"{CUISINES[cuisine[rid - 1]]} dish {rid}",
        "cuisine": CUISINES[cuisine[rid - 1]],
        "dietary_type": DIETARY_TYPES[dietary[rid - 1]],
        "cook_time": int(cook_time[rid - 1]),
        "difficulty": DIFFICULTIES[difficulty[rid - 1]],
        "calories_per_serving": int(calories[rid - 1]),
        "avg_rating": float(avg_rating[rid - 1]),
        "popularity_score": float(popularity[rid - 1]),
        "author_id": int(author[rid - 1]),
        "like_count": int(likes[rid - 1]),
    } for rid in recipe_ids]
    catalog = [recipes[i] for i in row_order]  # catalog rows in random order
    absent_ids = recipe_ids[N_CATALOG:]
    comments_per_recipe = {rid: 0 for rid in recipe_ids}
    for rid in comment_recipes:
        comments_per_recipe[int(rid)] += 1
    files = {}

    # Recipes CSV
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for r in catalog:
        w.writerow([repr(r[c]) if isinstance(r[c], float) else r[c] for c in CSV_COLUMNS])
    csv_text = buf.getvalue()
    files["data/recipes.csv"] = csv_text.encode()

    df = pd.read_csv(io.StringIO(csv_text))
    check(csv_text.partition("\n")[0]
          == "recipe_id,title,cuisine,dietary_type,cook_time,difficulty,avg_rating,popularity_score"
          and list(df.columns) == CSV_COLUMNS, "catalog header")
    check(len(df) == N_CATALOG and sorted(df["recipe_id"]) == recipe_ids[:N_CATALOG],
          "catalog ids are exactly 1-20000")
    check(not df["recipe_id"].is_monotonic_increasing, "catalog rows are in shuffled order")
    check(789 in set(df["recipe_id"]), "catalog holds id 789")
    for col in CSV_COLUMNS:
        if col in CSV_INT_COLUMNS:
            check(pd.api.types.is_integer_dtype(df[col]), f"read_csv reads {col} as int")
        elif col in CSV_FLOAT_COLUMNS:
            check(pd.api.types.is_float_dtype(df[col]), f"read_csv reads {col} as float")
        else:
            check(pd.api.types.is_object_dtype(df[col]), f"read_csv reads {col} as text")
    check(df["popularity_score"].notna().all() and (df["popularity_score"] > 0).all(),
          "popularity_score is positive, never NaN")
    check(matches_catalog(df, pd.DataFrame(catalog)[CSV_COLUMNS]), "catalog round-trips through read_csv")
    check(absent_ids == list(range(20001, 20051)) and not set(df["recipe_id"]) & set(absent_ids),
          "ids 20001-20050 are mapped but absent from the catalog")

    # ID mappings (Python ints); catalog ids come first
    recipe_id_mapping = {rid: rid - 1 for rid in recipe_ids}
    user_id_mapping = {uid: k for k, uid in enumerate(TT_USERS)}
    check(set(list(recipe_id_mapping)[:N_CATALOG]) == set(df["recipe_id"]),
          "recipe_id_mapping lists the catalog ids first")
    check(sorted(recipe_id_mapping.values()) == list(range(n)), "recipe_id_mapping is a bijection onto 0..n-1")
    files["processed/mappings.pkl"] = pickled({
        "user_id_mapping": user_id_mapping,
        "recipe_id_mapping": recipe_id_mapping,
    })

    # Two-Tower model
    config = {
        "n_users": len(TT_USERS),
        "n_recipes": n,
        "user_feature_dim": len(USER_FEATURE_COLS),
        "recipe_feature_dim": len(RECIPE_FEATURE_COLS),
        "embedding_dim": EMBEDDING_DIM,
        "hidden_dim": HIDDEN_DIM,
        "user_feature_cols": USER_FEATURE_COLS,
        "recipe_feature_cols": RECIPE_FEATURE_COLS,
    }
    check(config["recipe_feature_cols"] == ["cook_time", "calories_per_serving", "popularity_score"],
          "recipe_feature_cols")
    check(config["hidden_dim"] == 70, "hidden_dim is 2(d+f) = 70")
    check(config["n_recipes"] == max(recipe_id_mapping.values()) + 1, "n_recipes covers every mapped id")
    model = TwoTowerModel(
        n_users=config["n_users"], n_recipes=config["n_recipes"],
        user_feature_dim=config["user_feature_dim"], recipe_feature_dim=config["recipe_feature_dim"],
        embedding_dim=EMBEDDING_DIM, hidden_dim=HIDDEN_DIM,
    )
    fmap = feature_map(torch)
    user_fmap = torch.zeros(EMBEDDING_DIM, len(USER_FEATURE_COLS))
    state = {}
    state.update(tower_state("user_encoder", "user_embedding", user_emb, user_fmap, torch))
    state.update(tower_state("recipe_encoder", "recipe_embedding", recipe_emb, fmap, torch))
    expected = model.state_dict()
    check(set(state) == set(expected), f"state_dict keys {sorted(set(state) ^ set(expected))}")
    for k, v in expected.items():
        check(state[k].shape == v.shape and state[k].dtype == v.dtype, f"shape and dtype of {k}")
    check(all(not state[k].any() for k in state if k.endswith(".bias")), "every bias is zero")
    check(((fmap != 0).sum(dim=1) <= 1).all(), "at most one feature per embedding dim")
    weights = fmap[fmap != 0]
    check(bool((weights > 0).all() and (torch.log2(weights) == torch.round(torch.log2(weights))).all()),
          "feature weights are powers of two")
    steps = recipe_emb * 16
    check((steps == np.round(steps)).all() and recipe_emb.min() >= 2 and recipe_emb.max() <= 4,
          "recipe embeddings are on the k/16 grid in [2, 4]")
    user_in = EMBEDDING_DIM + len(USER_FEATURE_COLS)
    check(not state["user_encoder.fc.0.weight"][2 * user_in:].any()
          and not state["user_encoder.fc.6.weight"][:, 2 * user_in:].any(),
          "user tower padding rows of fc.0 and columns of fc.6 are zero")
    model.load_state_dict(state, strict=True)
    model.eval()

    # The formula, through the repo's model. Catalog rows read calories as 0.0 (the column is absent);
    # the ids without a catalog row are checked with all their features, which exercises every weight.
    feature_service = FeatureService(df, config, {})
    x_catalog = np.column_stack([
        df["cook_time"].to_numpy(dtype=np.float64),
        np.zeros(N_CATALOG),
        df["popularity_score"].to_numpy(dtype=np.float64),
    ])
    for k in range(0, N_CATALOG, 97):
        got = feature_service.get_recipe_features(int(df["recipe_id"].iloc[k]))
        check(np.array_equal(got, x_catalog[k].astype(np.float32)),
              "catalog features match what the feature service reads")
    x_absent = np.array([[float(recipes[rid - 1][c]) for c in RECIPE_FEATURE_COLS] for rid in absent_ids])
    idx = np.concatenate([df["recipe_id"].to_numpy(), np.array(absent_ids)]) - 1
    x64 = np.vstack([x_catalog, x_absent])
    idx_t = torch.from_numpy(idx)
    x_t = torch.from_numpy(x64.astype(np.float32))
    with torch.no_grad():
        exact = torch.from_numpy(recipe_emb[idx]) + x_t @ fmap.T
        pre = model.recipe_encoder(idx_t, x_t)
        pre_chunked = torch.cat([model.recipe_encoder(idx_t[i:i + 333], x_t[i:i + 333])
                                 for i in range(0, len(idx), 333)])
        check(torch.equal(pre, exact) and torch.equal(pre_chunked, exact),
              "pre-normalisation recipe vectors equal E[idx] + F x exactly, at two batch shapes")
        recipe_vecs = model.get_recipe_embedding(idx_t, x_t)
        want = torch.nn.functional.normalize(
            torch.from_numpy(recipe_emb[idx].astype(np.float64) + x64 @ fmap.double().numpy().T), p=2, dim=-1)
        check(torch.allclose(recipe_vecs.double(), want, rtol=0, atol=ATOL),
              f"recipe embedding == normalize(E[idx] + F x) within {ATOL}")
        user_ids_t = torch.arange(len(TT_USERS))
        user_x = torch.zeros(len(TT_USERS), len(USER_FEATURE_COLS))
        check(torch.equal(model.user_encoder(user_ids_t, user_x), torch.from_numpy(user_emb)),
              "the user tower returns its embedding unchanged")
        user_vecs = model.get_user_embedding(user_ids_t, user_x)
        want_u = torch.nn.functional.normalize(torch.from_numpy(user_emb.astype(np.float64)), p=2, dim=-1)
        check(torch.allclose(user_vecs.double(), want_u, rtol=0, atol=ATOL),
              f"user embedding == normalize(E_user[idx]) within {ATOL}")
        check(bool((user_vecs @ recipe_vecs.T > 0).all()), "every user-recipe cosine is positive")
    pth = io.BytesIO()
    torch.save(model.state_dict(), pth)
    files["models/two_tower/two_tower_model.pth"] = pth.getvalue()
    files["models/two_tower/model_config.pkl"] = pickled(config)
    files["models/two_tower/scalers.pkl"] = pickled({})

    # ALS model (the only ALS pickle in this world), keyed as the loader reads it
    als_item_mapping = {rid: rid - 1 for rid in recipe_ids}
    check(set(als_item_mapping) == set(recipe_id_mapping) and als_item.shape[0] == len(als_item_mapping),
          "ALS items cover every mapped id")
    files[f"models/{ALS_FILE}"] = pickled({
        "user_factors": als_user,
        "item_factors": als_item,
        "user_mapping": {uid: k for k, uid in enumerate(ALS_USERS)},
        "item_mapping": als_item_mapping,
    })
    check(sum(1 for p in files if p.startswith("models/als_model_")) == 1, "exactly one ALS pickle")

    # Database seed: schema, users, every recipe with calories (agreeing with the CSV), comments
    db = pd.DataFrame(recipes).set_index("recipe_id")
    check(list(db.index) == recipe_ids and db["calories_per_serving"].notna().all(),
          "the database holds ids 1-20050, all with calories_per_serving")
    check(matches_catalog(db.loc[df["recipe_id"]].reset_index()[CSV_COLUMNS], df),
          "database rows agree with the catalog")
    lines = [
        "CREATE TABLE users (id int PRIMARY KEY, display_name text);",
        "CREATE TABLE recipes (id int PRIMARY KEY, title text, cuisine text, dietary_type text, "
        "cook_time int, difficulty text, calories_per_serving double precision, "
        "avg_rating double precision, author_id int, like_count int, comment_count int);",
        "CREATE TABLE recipe_comments (id serial PRIMARY KEY, recipe_id int);",
        "INSERT INTO users (id, display_name) VALUES",
        ",\n".join(f"  ({u}, {sql_str(f'Chef {u}')})" for u in DB_USERS) + ";",
        "INSERT INTO recipes (id, title, cuisine, dietary_type, cook_time, difficulty, "
        "calories_per_serving, avg_rating, author_id, like_count, comment_count) VALUES",
        ",\n".join(
            f"  ({r['recipe_id']}, {sql_str(r['title'])}, {sql_str(r['cuisine'])}, "
            f"{sql_str(r['dietary_type'])}, {r['cook_time']}, {sql_str(r['difficulty'])}, "
            f"{r['calories_per_serving']}, {r['avg_rating']!r}, {r['author_id']}, "
            f"{r['like_count']}, {comments_per_recipe[r['recipe_id']]})"
            for r in recipes) + ";",
        "INSERT INTO recipe_comments (recipe_id) VALUES",
        ",\n".join(f"  ({int(rid)})" for rid in comment_recipes) + ";",
    ]
    files["seed.sql"] = ("\n".join(lines) + "\n").encode()

    for rel, data in files.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    print(f"devdata ok: {N_CATALOG} catalog recipes, {n} mapped, {len(TT_USERS)} Two-Tower users, "
          f"{len(ALS_USERS)} ALS users, {len(DB_USERS)} DB users, {N_COMMENTS} comments -> {out}")
    for rel in sorted(files):
        print(f"{hashlib.sha256(files[rel]).hexdigest()}  {rel}")


if __name__ == "__main__":
    main()
