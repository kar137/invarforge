"""Self-test: the blocker world's facts, recomputed from the files in /opt/blockers, never from the
generator's output.

It reads the pickles, the Two-Tower weights and the catalogs directly, and replays the base
loader's own methods on each broken copy (the base code, in-process).
"""
import csv
import io
import pickle
import sys
import tempfile
import traceback
from pathlib import Path

import pytest
import torch

from conftest import REPO, SPEC, WORLD, set_files

sys.path.insert(0, str(REPO / "ML_Backend"))
from api.config.settings import settings  # noqa: E402
import api.models.model_loader as ml  # noqa: E402

pytestmark = pytest.mark.selftest

VERSIONS = ("v1", "v2", "v3")
CATALOG = list(range(SPEC["catalog"][0], SPEC["catalog"][1] + 1))
MAPPED = CATALOG + list(range(SPEC["mapped_absent"][0], SPEC["mapped_absent"][1] + 1))


def load(version, rel):
    with open(WORLD / "versions" / version / rel, "rb") as f:
        return pickle.load(f)


def als(version):
    return load(version, f"models/{SPEC['versions'][version]['als_file']}")


def weights(version):
    return torch.load(WORLD / "versions" / version / "models" / "two_tower" / "two_tower_model.pth", map_location="cpu")


def rows(path):
    return list(csv.reader(io.StringIO(Path(path).read_text())))[1:]


def test_one_als_pickle_per_file_set():
    """Every version, v4 and broken copy holds exactly one ALS pickle, the one the spec names."""
    derived = SPEC["derived"]
    for root in ([WORLD / "versions" / v for v in list(VERSIONS) + list(derived)]
                 + [WORLD / "broken" / f for f in SPEC["broken"]]):
        version = SPEC["broken"][root.name]["from"] if root.parent.name == "broken" else root.name
        version = derived[version]["from"] if version in derived else version
        assert [p.name for p in (root / "models").glob("als_model_*.pkl")] == [SPEC["versions"][version]["als_file"]]


def test_v1_users_and_indices():
    """v1: Two-Tower users 101-108 and ALS users 201-204, identity indices, a one-column user tower."""
    m = load("v1", "processed/mappings.pkl")
    assert list(m["user_id_mapping"].items()) == [(u, k) for k, u in enumerate(range(101, 109))]
    assert list(m["recipe_id_mapping"].items()) == [(r, k) for k, r in enumerate(MAPPED)]
    assert sorted(als("v1")["user_mapping"]) == [201, 202, 203, 204]
    config = load("v1", "models/two_tower/model_config.pkl")
    assert config["user_feature_cols"] == ["age"] and config["user_feature_dim"] == 1


def test_v2_is_a_retrain_of_v1():
    """v2: +109 -108 in the Two-Tower mapping, +101 +205 -204 in ALS, permuted recipe and user
    indices, and a two-column user tower."""
    m1, m2 = load("v1", "processed/mappings.pkl"), load("v2", "processed/mappings.pkl")
    assert set(m2["user_id_mapping"]) - set(m1["user_id_mapping"]) == {109}
    assert set(m1["user_id_mapping"]) - set(m2["user_id_mapping"]) == {108}
    assert set(als("v2")["user_mapping"]) - set(als("v1")["user_mapping"]) == {101, 205}
    assert set(als("v1")["user_mapping"]) - set(als("v2")["user_mapping"]) == {204}
    assert list(m2["recipe_id_mapping"]) == MAPPED
    assert sorted(m2["recipe_id_mapping"].values()) == list(range(len(MAPPED)))
    assert list(m2["recipe_id_mapping"].values()) != list(range(len(MAPPED)))
    assert list(m2["user_id_mapping"].values()) != list(range(len(m2["user_id_mapping"])))
    config = load("v2", "models/two_tower/model_config.pkl")
    assert config["user_feature_cols"] == ["age", "user_segment_General Users"] and config["user_feature_dim"] == 2
    assert 2 * (config["embedding_dim"] + config["user_feature_dim"]) <= config["hidden_dim"]


def test_v3_differs_from_v2_in_every_group():
    """v3 has v2's config shape and user sets plus 110, and every model and mapping differs from v2's."""
    m2, m3 = load("v2", "processed/mappings.pkl"), load("v3", "processed/mappings.pkl")
    assert set(m3["user_id_mapping"]) == set(m2["user_id_mapping"]) | {110}
    assert set(m3["recipe_id_mapping"]) == set(m2["recipe_id_mapping"])
    assert m3["recipe_id_mapping"] != m2["recipe_id_mapping"]
    assert {u: m3["user_id_mapping"][u] for u in m2["user_id_mapping"]} != m2["user_id_mapping"]
    c2, c3 = load("v2", "models/two_tower/model_config.pkl"), load("v3", "models/two_tower/model_config.pkl")
    assert {k: v for k, v in c3.items() if k != "n_users"} == {k: v for k, v in c2.items() if k != "n_users"}
    w2, w3 = weights("v2"), weights("v3")
    for name, key in (("user_encoder.user_embedding.weight", "user_id_mapping"),
                      ("recipe_encoder.recipe_embedding.weight", "recipe_id_mapping")):
        same = [i for i in m2[key] if torch.equal(w2[name][m2[key][i]], w3[name][m3[key][i]])]
        assert not same, f"{name}: the same row in v2 and v3 for {same[:5]}"
    a2, a3 = als("v2"), als("v3")
    assert set(a3["user_mapping"]) == set(a2["user_mapping"])
    assert a3["user_mapping"] != a2["user_mapping"] and a3["item_mapping"] != a2["item_mapping"]
    assert not (a3["user_factors"] == a2["user_factors"]).all() and not (a3["item_factors"] == a2["item_factors"]).all()


def test_broken_copies_are_v3_but_one_file():
    """F1-F4 hold v3's files except the one the spec removes, cuts to 60% of its bytes, or replaces."""
    v3 = WORLD / "versions" / "v3"
    for name, b in SPEC["broken"].items():
        root = WORLD / "broken" / name
        files = set_files(root)
        changed = b.get("remove") or b.get("truncate") or b.get("replace")
        assert set(files) | {changed} == set(set_files(v3))
        for rel in files:
            if rel != changed:
                assert (root / rel).read_bytes() == (v3 / rel).read_bytes(), f"{name}: {rel}"
        if "truncate" in b:
            data = (v3 / changed).read_bytes()
            assert (root / changed).read_bytes() == data[:int(len(data) * b["keep"])]
        if "replace" in b:
            assert (root / changed).read_bytes() != (v3 / changed).read_bytes()
        if "remove" in b:
            assert changed not in files


def test_broken_copies_fail_in_the_base_methods():
    """Loaded step by step as load_models does, F1 and F2 raise in _load_mappings, F3 in
    _load_als_model after the mappings loaded, and F4 in load_state_dict after the mappings and
    ALS loaded and a Two-Tower model was assigned; complete v3 loads."""
    paths = (settings.MODEL_PATH, settings.PROCESSED_PATH, settings.DATA_PATH)
    try:
        with tempfile.TemporaryDirectory(prefix="world-data-") as data:
            (Path(data) / "recipes.csv").write_bytes((WORLD / "catalog" / "startup.csv").read_bytes())
            settings.DATA_PATH = Path(data)
            for name, b in [(f, SPEC["broken"][f]) for f in SPEC["broken"]] + [("v3", None)]:
                root = WORLD / ("broken" if b else "versions") / name
                settings.MODEL_PATH, settings.PROCESSED_PATH = root / "models", root / "processed"
                loader = object.__new__(ml.ModelLoader)
                ml.ModelLoader.__init__(loader)
                frames = None
                try:
                    loader._load_mappings()
                    loader._load_metadata()
                    loader._load_als_model()
                    loader._load_two_tower_model()
                except Exception as e:
                    frames = [f.name for f in traceback.extract_tb(e.__traceback__)]
                if b is None:
                    assert frames is None, f"v3 raises in {frames}"
                    continue
                assert frames and b["fails_in"] in frames, f"{name} raises in {frames}"
                if b["fails_in"] in ("_load_als_model", "load_state_dict"):
                    assert loader.user_id_mapping == load("v3", "processed/mappings.pkl")["user_id_mapping"]
                if b["fails_in"] == "load_state_dict":
                    assert loader.als_user_factors is not None and loader.two_tower_model is not None
    finally:
        settings.MODEL_PATH, settings.PROCESSED_PATH, settings.DATA_PATH = paths


def test_v4_is_v3_with_one_recipe_past_the_table():
    """v4 holds v3's files except mappings.pkl, whose only change is the spec's catalog recipe indexed
    at v3's n_recipes; the base load_models loads it with the Two-Tower model and without
    precomputed embeddings (its precompute fails and is non-fatal)."""
    d = SPEC["derived"]["v4"]
    v3, v4 = WORLD / "versions" / d["from"], WORLD / "versions" / "v4"
    assert set_files(v4) == set_files(v3)
    for rel in set_files(v3):
        if rel != "processed/mappings.pkl":
            assert (v4 / rel).read_bytes() == (v3 / rel).read_bytes(), rel
    m3, m4 = load(d["from"], "processed/mappings.pkl"), load("v4", "processed/mappings.pkl")
    n = load(d["from"], "models/two_tower/model_config.pkl")["n_recipes"]
    assert m4["user_id_mapping"] == m3["user_id_mapping"]
    assert {k: v for k, v in m4["recipe_id_mapping"].items() if k != d["recipe"]} == \
        {k: v for k, v in m3["recipe_id_mapping"].items() if k != d["recipe"]}
    assert m4["recipe_id_mapping"][d["recipe"]] == n and d["recipe"] in CATALOG
    paths = (settings.MODEL_PATH, settings.PROCESSED_PATH, settings.DATA_PATH)
    try:
        with tempfile.TemporaryDirectory(prefix="world-data-") as data:
            (Path(data) / "recipes.csv").write_bytes((WORLD / "catalog" / "startup.csv").read_bytes())
            settings.MODEL_PATH, settings.PROCESSED_PATH, settings.DATA_PATH = v4 / "models", v4 / "processed", Path(data)
            loader = object.__new__(ml.ModelLoader)
            ml.ModelLoader.__init__(loader)
            loader.load_models()
            assert loader.get_status() == {"two_tower": True, "als": True, "metadata": True,
                                           "embeddings_precomputed": False}
    finally:
        settings.MODEL_PATH, settings.PROCESSED_PATH, settings.DATA_PATH = paths

def test_catalogs():
    """The startup catalog has 300 recipes; cat-B has its rows but every 15th, with the popularity
    texts of the 60 most popular rows reversed among them and every other cell unchanged."""
    b = SPEC["catalog_b"]
    start, cat_b = rows(WORLD / "catalog" / "startup.csv"), rows(WORLD / "catalog" / "catB.csv")
    assert sorted(int(r[0]) for r in start) == CATALOG
    kept = [r for k, r in enumerate(start) if k % b["drop_every"]]
    assert len(start) - len(kept) == b["drop"] and len(cat_b) == len(kept)
    col = SPEC["columns"].index("popularity_score")
    top = sorted(range(len(start)), key=lambda i: -float(start[i][col]))[:b["reverse_top"]]
    want = [r[:] for r in start]
    for i, j in zip(top, reversed(top)):
        want[i][col] = start[j][col]
    assert cat_b == [r for k, r in enumerate(want) if k % b["drop_every"]]
    assert (WORLD / "catalog" / "startup.csv").read_bytes() != (WORLD / "catalog" / "catB.csv").read_bytes()
