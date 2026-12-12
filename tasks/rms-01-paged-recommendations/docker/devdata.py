#!/usr/bin/env python3
"""Generate the synthetic development world for the ML backend.

usage: devdata.py --out DIR [--repo /repo/ML_Backend]

Writes, under DIR:
  models/two_tower/{two_tower_model.pth,model_config.pkl,scalers.pkl}
  models/als_model_20250101_000000.pkl
  processed/mappings.pkl
  data/recipes.csv
  seed.sql   (schema, users 1-10, all recipes, recipe comments)

The world is generic: 20,000 recipes, 20 Two-Tower users (ids 1-20) and 17 ALS users (ids 1-5 and
21-32). The Two-Tower weights use the repo's own TwoTowerModel, wired so that each tower returns
its embedding unchanged; embeddings and ALS factors are non-negative uniform floats, so scores are
non-negative and, with probability 1, tie-free. All randomness comes from
numpy.random.default_rng(15), drawn in a fixed order, so the output is byte-for-byte reproducible.
"""
import argparse
import csv
import pickle
import sys
from pathlib import Path

import numpy as np

CUISINES = ["Italian", "Indian", "Mexican", "Chinese", "Japanese", "Thai", "American"]
DIETARY_TYPES = ["Vegan", "Vegetarian", "Non-Vegetarian"]
DIFFICULTIES = ["Easy", "Medium", "Hard"]
CSV_COLUMNS = ["recipe_id", "title", "cuisine", "dietary_type", "cook_time", "difficulty",
               "calories_per_serving", "avg_rating", "popularity_score"]

N_RECIPES = 20000
TT_USERS = list(range(1, 21))
ALS_USERS = list(range(1, 6)) + list(range(21, 33))
DB_USERS = list(range(1, 11))
N_COMMENTS = 30
EMBEDDING_DIM = 32
HIDDEN_DIM = 64
ALS_FACTORS = 8
USER_FEATURE_COLS = ["age"]
RECIPE_FEATURE_COLS = ["cook_time", "calories_per_serving"]
ALS_FILE = "als_model_20250101_000000.pkl"
PICKLE_PROTOCOL = 4


def dump(obj, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(obj, f, protocol=PICKLE_PROTOCOL)


def sql_str(s):
    return "'" + s.replace("'", "''") + "'"


def tower_state(prefix, emb_name, emb, feature_dim, torch):
    """Weights that make an encoder return its embedding: fc.0 = [[I,0],[-I,0]], ReLU,
    fc.3 = I, ReLU, fc.6 = [I,-I], so relu(x) - relu(-x) = x; feature weights and biases are 0."""
    d, h = EMBEDDING_DIM, HIDDEN_DIM
    eye = torch.eye(d)
    fc0 = torch.zeros(h, d + feature_dim)
    fc0[:d, :d] = eye
    fc0[d:, :d] = -eye
    return {
        f"{prefix}.{emb_name}.weight": torch.from_numpy(emb),
        f"{prefix}.fc.0.weight": fc0,
        f"{prefix}.fc.0.bias": torch.zeros(h),
        f"{prefix}.fc.3.weight": torch.eye(h),
        f"{prefix}.fc.3.bias": torch.zeros(h),
        f"{prefix}.fc.6.weight": torch.cat([eye, -eye], dim=1),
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

    rng = np.random.default_rng(15)
    n = N_RECIPES
    cuisine = rng.integers(0, len(CUISINES), n)
    dietary = rng.integers(0, len(DIETARY_TYPES), n)
    difficulty = rng.integers(0, len(DIFFICULTIES), n)
    cook_time = rng.integers(10, 121, n)
    calories = rng.integers(150, 901, n)
    avg_rating = np.round(rng.uniform(3.0, 5.0, n), 1)
    popularity = rng.uniform(0.0, 1.0, n)
    author = rng.integers(DB_USERS[0], DB_USERS[-1] + 1, n)
    likes = rng.integers(0, 500, n)
    row_order = rng.permutation(n)
    user_emb = rng.uniform(0.0, 1.0, (len(TT_USERS), EMBEDDING_DIM)).astype(np.float32)
    recipe_emb = rng.uniform(0.0, 1.0, (n, EMBEDDING_DIM)).astype(np.float32)
    als_user = rng.uniform(0.0, 1.0, (len(ALS_USERS), ALS_FACTORS))
    als_item = rng.uniform(0.0, 1.0, (n, ALS_FACTORS))
    comment_recipes = rng.integers(1, n + 1, N_COMMENTS)
    assert (popularity > 0).all()

    recipe_ids = list(range(1, n + 1))  # recipe id r is row r-1 of every per-recipe array
    recipes = []
    for i in row_order:
        rid = int(recipe_ids[i])
        recipes.append({
            "recipe_id": rid,
            "title": f"{CUISINES[cuisine[i]]} dish {rid}",
            "cuisine": CUISINES[cuisine[i]],
            "dietary_type": DIETARY_TYPES[dietary[i]],
            "cook_time": int(cook_time[i]),
            "difficulty": DIFFICULTIES[difficulty[i]],
            "calories_per_serving": int(calories[i]),
            "avg_rating": float(avg_rating[i]),
            "popularity_score": float(popularity[i]),
            "author_id": int(author[i]),
            "like_count": int(likes[i]),
        })
    comments_per_recipe = {rid: 0 for rid in recipe_ids}
    for rid in comment_recipes:
        comments_per_recipe[int(rid)] += 1

    # Recipes CSV (rows in random order)
    csv_path = out / "data" / "recipes.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(CSV_COLUMNS)
        for r in recipes:
            w.writerow([repr(r[c]) if isinstance(r[c], float) else r[c] for c in CSV_COLUMNS])

    # ID mappings (Python ints)
    recipe_id_mapping = {rid: rid - 1 for rid in recipe_ids}
    dump({
        "user_id_mapping": {uid: k for k, uid in enumerate(TT_USERS)},
        "recipe_id_mapping": recipe_id_mapping,
    }, out / "processed" / "mappings.pkl")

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
    model = TwoTowerModel(
        n_users=config["n_users"], n_recipes=config["n_recipes"],
        user_feature_dim=config["user_feature_dim"], recipe_feature_dim=config["recipe_feature_dim"],
        embedding_dim=EMBEDDING_DIM, hidden_dim=HIDDEN_DIM,
    )
    state = {}
    state.update(tower_state("user_encoder", "user_embedding", user_emb, config["user_feature_dim"], torch))
    state.update(tower_state("recipe_encoder", "recipe_embedding", recipe_emb, config["recipe_feature_dim"], torch))
    expected = model.state_dict()
    assert set(state) == set(expected), sorted(set(state) ^ set(expected))
    for k, v in expected.items():
        assert state[k].shape == v.shape and state[k].dtype == v.dtype, k
    model.load_state_dict(state, strict=True)
    model.eval()

    # Each tower must return its (normalised) embedding unchanged.
    by_id = {r["recipe_id"]: r for r in recipes}
    feats = torch.tensor([[float(by_id[rid][c]) for c in RECIPE_FEATURE_COLS] for rid in recipe_ids])
    got = model.get_recipe_embedding(torch.arange(n), feats)
    want = torch.nn.functional.normalize(torch.from_numpy(recipe_emb), p=2, dim=-1)
    assert torch.allclose(got, want, atol=1e-6)
    got_u = model.get_user_embedding(torch.arange(len(TT_USERS)), torch.zeros(len(TT_USERS), 1))
    want_u = torch.nn.functional.normalize(torch.from_numpy(user_emb), p=2, dim=-1)
    assert torch.allclose(got_u, want_u, atol=1e-6)

    tt_dir = out / "models" / "two_tower"
    tt_dir.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), tt_dir / "two_tower_model.pth")
    dump(config, tt_dir / "model_config.pkl")
    dump({}, tt_dir / "scalers.pkl")

    # ALS model (the only ALS pickle in this world)
    dump({
        "user_factors": als_user,
        "item_factors": als_item,
        "user_mapping": {uid: k for k, uid in enumerate(ALS_USERS)},
        "item_mapping": {rid: rid - 1 for rid in recipe_ids},
    }, out / "models" / ALS_FILE)

    # Database seed: schema, users, recipes (agreeing with the CSV), comments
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
    (out / "seed.sql").write_text("\n".join(lines) + "\n")

    print(f"devdata: {n} recipes, {len(TT_USERS)} Two-Tower users, {len(ALS_USERS)} ALS users, "
          f"{len(DB_USERS)} DB users, {N_COMMENTS} comments -> {out}")


if __name__ == "__main__":
    main()
