import pytest

from sru_workbench.changes import (
    parse_changes,
    split_distribution,
    validate_source_upload,
    verify_artifacts,
)
from sru_workbench.errors import ValidationError

from .conftest import write_changes


def test_parse_signed_source_changes(tmp_path):
    changes = parse_changes(write_changes(tmp_path))
    assert changes.source == "systemd"
    assert changes.version == "257.9-0ubuntu1"
    assert changes.distribution == "noble"
    assert changes.signed and changes.is_source_only
    assert [f.name for f in changes.files][0] == "systemd_257.9-0ubuntu1.dsc"
    validate_source_upload(changes)
    assert verify_artifacts(changes) == []


def test_source_field_with_version(tmp_path):
    path = write_changes(tmp_path)
    path.write_text(path.read_text().replace("Source: systemd", "Source: systemd (257.9-0ubuntu1)"))
    assert parse_changes(path).source == "systemd"


def test_binary_uploads_are_rejected(tmp_path):
    changes = parse_changes(write_changes(tmp_path, architecture="source amd64"))
    with pytest.raises(ValidationError, match="not a source-only upload"):
        validate_source_upload(changes)
    sneaky = parse_changes(write_changes(tmp_path / "b", extra_files=("systemd_257.9_amd64.deb",)))
    with pytest.raises(ValidationError, match="source-only"):
        validate_source_upload(sneaky)


def test_unsigned_changes_rejected(tmp_path):
    with pytest.raises(ValidationError, match="not signed") as e:
        validate_source_upload(parse_changes(write_changes(tmp_path, signed=False)))
    assert "debsign" in e.value.hint


def test_missing_and_corrupt_artifacts(tmp_path):
    changes = parse_changes(write_changes(tmp_path))
    (tmp_path / "systemd_257.9-0ubuntu1.debian.tar.xz").unlink()
    (tmp_path / "systemd_257.9-0ubuntu1.dsc").write_text("contents of systemd_257.9-0ubuntu1.dsX\n")
    problems = verify_artifacts(changes)
    assert any("missing" in p and "debian.tar.xz" in p for p in problems)
    assert any("SHA-256 mismatch" in p for p in problems)


def test_missing_fields(tmp_path):
    path = tmp_path / "x_source.changes"
    path.write_text("Format: 1.8\nSource: x\n")
    with pytest.raises(ValidationError, match="missing required field"):
        parse_changes(path)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("noble", ("noble", "release")),
        ("noble-proposed", ("noble", "proposed")),
        ("jammy-security", ("jammy", "security")),
        ("UNRELEASED", ("unreleased", "release")),
    ],
)
def test_split_distribution(value, expected):
    assert split_distribution(value) == expected


def test_multiple_distributions_rejected():
    with pytest.raises(ValidationError, match="more than one"):
        split_distribution("noble jammy")
