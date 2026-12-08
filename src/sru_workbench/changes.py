"""Parsing and validating Debian ``.changes`` files.

All upload metadata comes from the file's contents, never its name or
location.  The file is only read; it is never rewritten.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from debian.deb822 import Changes

from .errors import ValidationError

POCKETS = ("release", "security", "updates", "proposed", "backports")
BINARY_SUFFIXES = (".deb", ".udeb", ".ddeb")


@dataclass(frozen=True)
class ChangesEntry:
    name: str
    size: int
    sha256: str | None


@dataclass(frozen=True)
class ChangesFile:
    path: Path
    source: str
    version: str
    distribution: str
    architectures: tuple[str, ...]
    files: tuple[ChangesEntry, ...]
    signed: bool

    @property
    def is_source_only(self) -> bool:
        return self.architectures == ("source",) and not any(
            f.name.endswith(BINARY_SUFFIXES) for f in self.files
        )


def parse_changes(path: Path) -> ChangesFile:
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise ValidationError(f"Cannot read {path}: {e.strerror}") from None
    signed = raw.lstrip().startswith(b"-----BEGIN PGP SIGNED MESSAGE-----")
    try:
        changes = Changes(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ValidationError(f"{path} is not a valid .changes file: {e}") from None

    missing = [
        f for f in ("Source", "Version", "Distribution", "Architecture") if not changes.get(f)
    ]
    if missing:
        raise ValidationError(f"{path} is missing required field(s): {', '.join(missing)}")

    sha256 = {e["name"]: e["sha256"] for e in changes.get("Checksums-Sha256", [])}
    entries = []
    for e in changes.get("Files", []):
        try:
            size = int(e["size"])
        except (KeyError, ValueError):
            raise ValidationError(f"{path}: malformed Files entry {e!r}") from None
        entries.append(ChangesEntry(e["name"], size, sha256.get(e["name"])))
    if not entries:
        raise ValidationError(f"{path} lists no files")

    return ChangesFile(
        path=path,
        # "Source: name (version)" is used when the source and binary versions differ.
        source=changes["Source"].split()[0],
        version=changes["Version"].strip(),
        distribution=changes["Distribution"].strip(),
        architectures=tuple(changes["Architecture"].split()),
        files=tuple(entries),
        signed=signed,
    )


def split_distribution(distribution: str) -> tuple[str, str]:
    """``noble`` -> (noble, release); ``noble-proposed`` -> (noble, proposed)."""
    tokens = distribution.split()
    if len(tokens) != 1:
        raise ValidationError(
            f"Distribution '{distribution}' names more than one target",
            hint="Launchpad accepts uploads for exactly one series.",
        )
    series, sep, pocket = tokens[0].lower().rpartition("-")
    if sep and pocket in POCKETS:
        return series, pocket
    return tokens[0].lower(), "release"


def validate_source_upload(changes: ChangesFile) -> None:
    if not changes.is_source_only:
        raise ValidationError(
            f"{changes.path} is not a source-only upload (Architecture: "
            f"{' '.join(changes.architectures)})",
            hint="Build it with 'debuild -S' or 'dpkg-buildpackage -S'.",
        )
    if not any(f.name.endswith(".dsc") for f in changes.files):
        raise ValidationError(f"{changes.path} does not reference a .dsc file")
    if not changes.signed:
        raise ValidationError(
            f"{changes.path} is not signed; Launchpad rejects unsigned uploads",
            hint="Sign it with: debsign <file>_source.changes",
        )


def verify_artifacts(changes: ChangesFile) -> list[str]:
    """Problems with files referenced by the .changes (missing, wrong size or hash)."""
    problems = []
    base = changes.path.parent
    for entry in changes.files:
        path = base / entry.name
        if not path.is_file():
            problems.append(f"missing {path}")
            continue
        if path.stat().st_size != entry.size:
            problems.append(f"size mismatch for {path}")
            continue
        if entry.sha256:
            digest = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    digest.update(chunk)
            if digest.hexdigest() != entry.sha256:
                problems.append(f"SHA-256 mismatch for {path}")
    return problems
