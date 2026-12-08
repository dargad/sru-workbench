from pathlib import Path

import pytest

from sru_workbench.errors import DependencyError, ValidationError
from sru_workbench.releases import (
    DEFAULT_DISTRO_INFO_CSV,
    ReleaseCatalog,
    Support,
    resolve_release_tokens,
    split_release_tokens,
)

from .conftest import TODAY, make_catalog


def test_full_codenames_and_aliases(catalog):
    assert catalog.resolve("noble").codename == "noble"
    assert catalog.resolve("Noble").codename == "noble"
    assert catalog.resolve("n").codename == "noble"
    assert catalog.resolve("s").codename == "stonking"


def test_alias_only_considers_releases_accepting_srus(catalog):
    # jaunty (EOL) shares the initial with jammy
    assert catalog.resolve("j").codename == "jammy"


def test_eol_alias_is_rejected_with_explanation(catalog):
    with pytest.raises(ValidationError) as e:
        catalog.resolve("k")
    assert "kinetic" in e.value.message and "end of life" in e.value.message
    assert "jammy (j)" in e.value.hint


@pytest.mark.parametrize(
    ("token", "reason"),
    [("kinetic", "end of life"), ("focal", "ESM"), ("tenacious", "development")],
)
def test_unsupported_codenames_are_rejected(catalog, token, reason):
    with pytest.raises(ValidationError, match=reason):
        catalog.resolve(token)


def test_unknown_tokens(catalog):
    with pytest.raises(ValidationError, match="Unknown Ubuntu release 'nobel'"):
        catalog.resolve("nobel")
    with pytest.raises(ValidationError, match="Unknown release alias 'x'"):
        catalog.resolve("x")


def test_ambiguous_alias():
    catalog = make_catalog("26.04 LTS,Nimble Newt,nimble,2025-10-09,2026-04-23,2031-05-29\n")
    with pytest.raises(ValidationError, match="ambiguous: noble, nimble|ambiguous: nimble, noble"):
        catalog.resolve("n")
    assert catalog.resolve("nimble").codename == "nimble"


def test_directory_collisions_and_duplicates_are_rejected():
    catalog = make_catalog("26.04 LTS,Nimble Newt,nimble,2025-10-09,2026-04-23,2031-05-29\n")
    with pytest.raises(ValidationError, match="both use directory 'n/'"):
        resolve_release_tokens(["noble", "nimble"], catalog)
    with pytest.raises(ValidationError, match="more than once"):
        resolve_release_tokens(["n", "noble"], make_catalog())


def test_split_release_tokens():
    assert split_release_tokens("j, n,,k") == ["j", "n", "k"]
    assert split_release_tokens(["j", "n,noble"]) == ["j", "n", "noble"]


def test_support_dates(catalog):
    assert catalog.get("stonking").support(TODAY) is Support.SUPPORTED
    assert catalog.get("focal").support(TODAY) is Support.ESM


def test_missing_metadata_file_gives_install_hint(tmp_path):
    with pytest.raises(DependencyError) as e:
        ReleaseCatalog.load(tmp_path / "nope.csv")
    assert "distro-info-data" in e.value.hint


@pytest.mark.skipif(not DEFAULT_DISTRO_INFO_CSV.exists(), reason="distro-info-data not installed")
def test_system_metadata_parses():
    catalog = ReleaseCatalog.load(Path(DEFAULT_DISTRO_INFO_CSV))
    assert catalog.get("noble") is not None
    assert all(r.initial.isalpha() for r in catalog.sru_targets())
