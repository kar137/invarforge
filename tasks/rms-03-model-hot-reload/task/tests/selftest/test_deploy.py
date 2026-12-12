"""Self-test: Deploy, which owns the live server's model, processed-data and data directories."""
import pytest

from conftest import (ALS_FILE, CATALOG_B, FIXED_MTIME, KEYS, STARTUP_CATALOG, WORLD, Deploy, changed_files, deploy_key,
                      set_files, sha256)

pytestmark = pytest.mark.selftest
SOURCES = [WORLD / "versions" / v for v in ("v1", "v2", "v3")] + [WORLD / "broken" / f for f in ("F1", "F2", "F3", "F4")]


def test_apply_leaves_exactly_the_target_set(tmp_path):
    """Each deployment, in any order, leaves exactly its file set and one ALS pickle, byte for byte."""
    deploy = Deploy(tmp_path)
    for source in SOURCES + SOURCES[::-1]:
        deploy.apply(source)
        assert deploy.files() == set_files(source), source.name
        assert len(list(deploy.models.glob("als_model_*.pkl"))) == 1, source.name
        assert all(sha256(deploy.root / rel) == sha256(source / rel) for rel in deploy.files()), source.name


def test_fixed_mtime(tmp_path):
    """Every deployed file and the catalog carry FIXED_MTIME."""
    deploy = Deploy(tmp_path)
    deploy.apply(WORLD / "versions" / "v2")
    paths = [deploy.root / rel for rel in deploy.files()] + [deploy.data / "recipes.csv"]
    assert {p.stat().st_mtime for p in paths} == {FIXED_MTIME}


def test_remove_and_reapply(tmp_path):
    """remove() takes away two_tower/ or the ALS pickle; deploying v2 again brings them back."""
    deploy = Deploy(tmp_path)
    deploy.apply(WORLD / "versions" / "v2")
    deploy.remove("models/two_tower")
    assert not (deploy.models / "two_tower").exists()
    deploy.remove(ALS_FILE["v2"])
    assert set(deploy.files()) == {"processed/mappings.pkl"}
    deploy.apply(WORLD / "versions" / "v2")
    assert deploy.files() == set_files(WORLD / "versions" / "v2")


def test_checksums(tmp_path):
    """checksums() covers the model, processed-data and data files, is stable, and matches the sources."""
    deploy = Deploy(tmp_path)
    deploy.apply(WORLD / "versions" / "v1")
    first = deploy.checksums()
    assert first == deploy.checksums()
    assert set(first) == set(deploy.files()) | {"data/recipes.csv"}
    assert first["data/recipes.csv"] == sha256(STARTUP_CATALOG)
    assert all(first[rel] == sha256(WORLD / "versions" / "v1" / rel) for rel in deploy.files())


def test_reference_keys(tmp_path):
    """deploy_key builds each reference key's files: a version, or v2 without one model."""
    for key, (version, removed) in KEYS.items():
        files = deploy_key(tmp_path / key, key).files()
        want = [rel for rel in set_files(WORLD / "versions" / version) if not removed or not rel.startswith(removed)]
        assert files == want, key


def test_r5_redeploys_are_byte_identical(tmp_path):
    """R5's premises: deploying v2 again after F3, or after its ALS pickle was removed, gives back
    the same model and processed-data files byte for byte; rewriting the catalog changes only it."""
    deploy = Deploy(tmp_path)
    deploy.apply(WORLD / "versions" / "v2")
    first = deploy.checksums()
    deploy.apply(WORLD / "broken" / "F3")
    assert changed_files(first, deploy.checksums())
    deploy.apply(WORLD / "versions" / "v2")
    assert changed_files(first, deploy.checksums()) == []
    deploy.write_catalog(CATALOG_B)
    assert changed_files(first, deploy.checksums()) == ["data/recipes.csv"]
    deploy.write_catalog(STARTUP_CATALOG)
    deploy.remove(ALS_FILE["v2"])
    assert changed_files(first, deploy.checksums()) == [ALS_FILE["v2"]]
    deploy.apply(WORLD / "versions" / "v2")
    assert changed_files(first, deploy.checksums()) == []

