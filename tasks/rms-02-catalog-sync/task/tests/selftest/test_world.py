"""Self-test: the blocker world's facts, recomputed from the files in /opt/blockers and the
database rms_blockers, never from the generator's output.

It loads the artifacts with pandas, pickle and the repo's TwoTowerModel directly, without the
service's settings or singletons.
"""
import io
import json
import pickle
import sys

import numpy as np
import pandas as pd
import pytest
import torch

from conftest import FIXTURES, REPO, WORLD, query

sys.path.insert(0, str(REPO / "ML_Backend"))
from api.models.model_loader import TwoTowerModel  # noqa: E402

pytestmark = pytest.mark.selftest

SPEC = json.loads((FIXTURES / "world_spec.json").read_text())
CATALOG = list(range(SPEC["catalog"][0], SPEC["catalog"][1] + 1))
MAPPED_ABSENT = list(range(SPEC["mapped_absent"][0], SPEC["mapped_absent"][1] + 1))
UNMAPPED = list(range(SPEC["unmapped"][0], SPEC["unmapped"][1] + 1))
DEV_CONFIG = "/opt/rms/devdata/models/two_tower/model_config.pkl"


def load(rel):
    with open(WORLD / rel, "rb") as f:
        return pickle.load(f)


@pytest.fixture(scope="module")
def catalog():
    return pd.read_csv(WORLD / "data" / "recipes.csv")


@pytest.fixture(scope="module")
def model():
    config = load("models/two_tower/model_config.pkl")
    m = TwoTowerModel(n_users=config["n_users"], n_recipes=config["n_recipes"],
                      user_feature_dim=config["user_feature_dim"], recipe_feature_dim=config["recipe_feature_dim"],
                      embedding_dim=config["embedding_dim"], hidden_dim=config["hidden_dim"])
    m.load_state_dict(torch.load(WORLD / "models" / "two_tower" / "two_tower_model.pth", map_location="cpu"))
    m.eval()
    return m


def test_catalog(catalog):
    """300 recipes, ids 1001-1300 in shuffled row order, the spec's columns read as their kinds."""
    assert list(catalog.columns) == SPEC["columns"]
    assert sorted(catalog["recipe_id"]) == CATALOG
    assert list(catalog["recipe_id"]) != CATALOG
    for col, kind in SPEC["kinds"].items():
        check = {"int": pd.api.types.is_integer_dtype, "float": pd.api.types.is_float_dtype,
                 "text": pd.api.types.is_object_dtype}[kind]
        assert check(catalog[col]), f"{col} is read as {catalog[col].dtype}, not {kind}"


def test_popularity(catalog):
    """Popularity values are distinct, never NaN, have at most 4 decimals, and read_csv parses
    each one exactly as float() parses its text."""
    pop = catalog["popularity_score"]
    assert pop.notna().all() and pop.is_unique
    assert all(round(v, 4) == v for v in pop)
    texts = [line.rsplit(",", 1)[1] for line in (WORLD / "data" / "recipes.csv").read_text().splitlines()[1:]]
    assert [float(t) for t in texts] == list(pop)


def test_mappings_and_config():
    """The Two-Tower mapping covers 1001-1312, catalog ids first; the model config equals the
    dev world's except its user and recipe counts."""
    m = load("processed/mappings.pkl")
    assert list(m["recipe_id_mapping"]) == CATALOG + MAPPED_ABSENT
    assert sorted(m["recipe_id_mapping"].values()) == list(range(len(CATALOG) + len(MAPPED_ABSENT)))
    users = m["user_id_mapping"]
    assert {101, 102} <= set(users) and not {202, 303} & set(users)
    config = load("models/two_tower/model_config.pkl")
    with open(DEV_CONFIG, "rb") as f:
        dev = pickle.load(f)
    assert config["n_recipes"] == 312 and config["n_users"] == len(users)
    assert {k: v for k, v in config.items() if k not in ("n_users", "n_recipes")} == \
        {k: v for k, v in dev.items() if k not in ("n_users", "n_recipes")}
    assert load("models/two_tower/scalers.pkl") == {}


def test_als():
    """Exactly one ALS pickle; its items are the catalog, 1301-1305 and 1401-1404; 202 is an ALS
    user and 303 is in neither model."""
    pickles = sorted(p.name for p in (WORLD / "models").glob("als_model_*.pkl"))
    assert len(pickles) == 1
    als = load(f"models/{pickles[0]}")
    absent = [i for a, b in SPEC["als_absent_items"] for i in range(a, b + 1)]
    assert absent == [1301, 1302, 1303, 1304, 1305, 1401, 1402, 1403, 1404]
    assert set(als["item_mapping"]) == set(CATALOG) | set(absent)
    assert als["item_factors"].shape[0] == len(als["item_mapping"])
    assert 202 in als["user_mapping"] and 303 not in als["user_mapping"]


def test_database():
    """Every pool recipe has a database row except 1499."""
    ids = {int(r[0]) for r in query("SELECT id FROM recipes")}
    assert ids == set(CATALOG) | set(MAPPED_ABSENT) | set(UNMAPPED)
    assert SPEC["no_db_row"] == 1499 and 1499 not in ids


def test_similarities(catalog, model):
    """Every recipe-recipe and user-user cosine is in (0, 1), so similarity scores fit [0, 1]."""
    idx = torch.tensor(catalog["recipe_id"].to_numpy() - CATALOG[0])
    x = torch.tensor(np.column_stack([catalog["cook_time"], np.zeros(len(catalog)), catalog["popularity_score"]]),
                     dtype=torch.float32)
    users = load("processed/mappings.pkl")["user_id_mapping"]
    with torch.no_grad():
        recipes = model.get_recipe_embedding(idx, x).double()
        people = model.get_user_embedding(torch.arange(len(users)), torch.zeros(len(users), 1)).double()
    for emb in (recipes, people):
        cos = emb @ emb.T
        off = cos[~torch.eye(len(emb), dtype=torch.bool)]
        assert bool((off > 0).all() and (off < 1).all())


def test_seed_matches_catalog(catalog):
    """The database agrees with the catalog on every catalog recipe's title."""
    db = dict(query("SELECT id, title FROM recipes"))
    assert all(db[str(r)] == t for r, t in zip(catalog["recipe_id"], catalog["title"]))
    assert io.StringIO((WORLD / "seed.sql").read_text()).readline().startswith("CREATE TABLE users")
