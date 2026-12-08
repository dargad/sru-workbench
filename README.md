# sru-workbench

`sru` automates the repetitive parts of preparing an Ubuntu Stable Release
Update: setting up a per-bug workspace with sources for each release, creating
testing PPAs, and uploading source packages to them.

Current scope: `sru init`, `sru config`, `sru ppa create`, `sru ppa clean`,
`sru ppa upload`. `sru` never comments on bugs, changes bug status, or
sponsors uploads to Ubuntu.

## Prerequisites

| Needed for | Tool | Install |
|---|---|---|
| installation | Python ≥ 3.11, pipx | `sudo apt install python3 pipx` |
| release names | distro-info-data | `sudo apt install distro-info-data` |
| `init --source git` (default) | git, git-ubuntu | `sudo snap install --classic git-ubuntu` |
| `init --source archive` | pull-lp-source | `sudo apt install ubuntu-dev-tools` |
| `ppa create` | ppa-dev-tools (`ppa`) | `sudo snap install ppa-dev-tools` |
| `ppa clean` | ppa-dev-tools (`ppa`) | `sudo snap install ppa-dev-tools` |
| `ppa upload` | dput (dput-ng or classic dput) | `sudo apt install dput-ng` |

Other prerequisites:

* git-ubuntu needs your Launchpad user name:
  `git config --global gitubuntu.lpuser <launchpad-id>`.
* Uploads must be signed with an OpenPGP key registered on your Launchpad
  account (`debsign`, or `debuild -S` with a configured key).

Each command checks for the tools it needs and prints installation hints.
Run `sru doctor` to check everything at once: tools (and the versions of `git`
and `ppa`; sru was verified with ppa-dev-tools 0.8.1 or newer), `/snap/bin` on
`PATH`, `gitubuntu.lpuser`, release data and whether Launchpad credentials can
be stored. It exits with code 5 if something blocking is missing.

## Installation

Install sru as a **host-native command**, with its Python dependencies isolated
by pipx. From a source checkout:

```sh
pipx install .
pipx ensurepath
# Open a new terminal if ensurepath changed your PATH.
sru --help
```

Poetry is only needed for development, not installation. Do not use `sudo pip`
or install into Ubuntu's system Python. Install the external tools in the table
above only for the workflows you need; sru checks them before running them.
Keep `/snap/bin` on your host `PATH` for git-ubuntu and ppa-dev-tools.

The host interpreter must be Python 3.11 or newer (Ubuntu 24.04 and newer meet
this by default). On an older host, install a supported interpreter separately
and select it with `pipx install --python /path/to/python3.11 .`. Targeting an
older Ubuntu release does not require running sru on that release.

Release artifacts are standard Python wheels, built by maintainers with
`poetry build`. Install a downloaded wheel with:

```sh
pipx install ./sru_workbench-0.1.0-py3-none-any.whl
```

To replace an existing pipx installation with a newer checkout or wheel:

```sh
pipx install --force .
# or: pipx install --force ./sru_workbench-<version>-py3-none-any.whl
```

### Why not a snap?

sru orchestrates tools already installed on the developer's host. It must use
their normal configuration, credentials, agents, current release data, and
workspace paths, including paths outside the home directory. A pipx virtual
environment isolates Python packages, not processes or filesystem access:
child commands inherit the host environment and run directly, without a shell
or a privileged helper.

A strictly confined snap cannot reliably execute arbitrary host tools or launch
other snaps. Adding `home` and `network` interfaces does not remove that
boundary. Classic confinement would require store approval and still needs
careful handling of the snap's runtime environment. This project therefore
ships as a Python package, not a snap; git-ubuntu and ppa-dev-tools can remain
installed as snaps, invoked from the host.

If migrating from an earlier local sru-workbench snap, remove that application
before installing with pipx so the `sru` command is unambiguous:

First move any workspaces under `~/snap/sru-workbench` to a normal host directory
so snap removal cannot remove your working files.

```sh
sudo snap remove sru-workbench
pipx install .
pipx ensurepath
```

Keep git-ubuntu and ppa-dev-tools installed. Existing `.sru.toml`, source trees,
and `.sru-state` records in your host workspace need no conversion. If you kept
credentials in the old snap, the host-native launchpadlib client may require a new
authorization; credential caches inside the old snap are not migrated.

## End-to-end example

```sh
mkdir lp1234567-systemd && cd lp1234567-systemd
sru init --releases noble,jammy --package systemd --lp 1234567

cd n/systemd
# ...make the fix, update debian/changelog (distribution: noble)...
debuild -S                      # writes ../systemd_<version>_source.changes, signed

sru ppa create                  # two PPAs per configured release
sru ppa upload ../systemd_257.9-0ubuntu1_source.changes
```

More variants:

```sh
sru init --releases j,n --package systemd --lp 1234567 --source archive
sru ppa create --release n
sru ppa create --package systemd --release n --lp 1234567    # works outside a workspace too
sru ppa upload n/systemd_257.9-0ubuntu1_source.changes --baseline proposed
sru config set workspace.lp_bug 1234568
```

Use `--dry-run` with `init`, `ppa create` or `ppa upload` to see the plan and
the exact commands without changing anything.

## Releases and aliases

Releases can be given as full codenames (`noble`) or single-letter aliases
(`n`). Release data comes from `/usr/share/distro-info/ubuntu.csv` (set
`SRU_DISTRO_INFO_CSV` to use another file).

* Aliases are matched only against releases that can receive SRUs today, meaning
  released and still in standard support. `j` therefore means `jammy`, not `jaunty`.
* The development release, ESM-only releases and EOL releases are rejected
  with an explanation. For example, `k` is rejected because kinetic is EOL.
* An alias that matches two current releases is rejected as ambiguous; use the
  codename.
* Two releases that would share a directory (same initial) are rejected before
  anything is written.

## Workspace layout

Each release gets a directory named after the first letter of its codename.

`--source git` (default):

```
lp1234567-systemd/
├── .sru.toml
├── j/
│   └── systemd/          git ubuntu clone, on ubuntu/jammy-devel
└── n/
    ├── systemd/          git ubuntu clone, on ubuntu/noble-devel
    └── systemd_257.9-0ubuntu1_source.changes   (what debuild -S writes later)
```

`git ubuntu clone` only creates a local `ubuntu/devel` branch, plus remotes
`pkg` (the official import) and one named after your Launchpad user. sru
creates `ubuntu/<codename>-devel` with
`git checkout -b ubuntu/<codename>-devel --track pkg/ubuntu/<codename>-devel`.
The explicit `pkg/` avoids ambiguity with branches of the same name on your
personal remote.

`--source archive`:

```
n/
├── systemd_257.9-0ubuntu1.dsc
├── systemd_257.9.orig.tar.gz
├── systemd_257.9-0ubuntu1.debian.tar.xz
└── systemd-257.9/        extracted source tree
```

`pull-lp-source <package> <codename>` fetches the newest *Pending or
Published* source in any pocket of the series, which may be a `-proposed`
version.

Re-running `sru init` resumes: completed releases are reported as already
present, a release missing its local branch gets one, and new `--releases`
values are added. sru does not switch an existing checkout to another branch,
modify a directory that isn't a git-ubuntu clone, or delete anything. A
partial clone or partial source tree is reported as *blocked* for you to move
aside.

## Configuration

`.sru.toml` lives at the workspace root. Commands search the current
directory and its parents and use the nearest one, so they work from inside
`n/` or `n/systemd/debian/`.

```toml
schema_version = 1

[workspace]
package = "systemd"
releases = ["j", "n"]       # release directories (full codenames also accepted)
lp_bug = 1234567
source = "git"              # or "archive"

[releases]                  # written by `sru init`: directory -> codename
j = "jammy"
n = "noble"

[launchpad]
owner = "my-team"           # optional: who owns the PPAs

[ppas.noble]                # written by `sru ppa create`
updates = "ppa:my-team/sru-1234567-systemd-noble-updates"
proposed = "ppa:my-team/sru-1234567-systemd-noble-proposed"
```

Only `schema_version` and `[workspace]` are required. The `[releases]` table
pins what each alias meant when the workspace was created, so a later Ubuntu
release with the same initial does not change it. Unknown keys and other
schema versions are rejected.

Precedence: an explicit CLI option wins for that invocation only, then the
configuration. sru never saves CLI overrides. To change a stored value, run:

```sh
sru config set workspace.lp_bug 1234568
sru config set workspace.releases noble,jammy
sru config set launchpad.owner my-team      # empty value unsets
sru config show
```

`config set` validates the value and writes the file atomically (temporary
file plus rename). Rewriting the file drops hand-written comments.

## Testing PPAs

`sru ppa create` makes two PPAs per selected release:

| Baseline | Name | Build dependencies from |
|---|---|---|
| updates | `sru-<bug>-<package>-<codename>-updates` | release, security, updates (Launchpad default) |
| proposed | `sru-<bug>-<package>-<codename>-proposed` | the above plus `-proposed` |

The proposed baseline uses a main-archive dependency on the `Proposed` pocket
(what `ppa create --pocket proposed` sets). It only changes where build
dependencies come from. Uploads to both PPAs still target the plain series,
e.g. `noble`.

**Architectures.** sru asks Launchpad which architectures the series offers on
PPA (virtualized) builders and enables all of them, including restricted ones
(e.g. amd64v3). It does not use ppa-dev-tools' hard-coded `--all-arches` list.
If a restricted processor has not been granted to the PPA by Launchpad admins,
it is listed as unavailable and configuration is reported as a failure, since
only Launchpad admins can enable restricted processors. All explicitly listed
architectures in the PPA command will be attempted on creation.

**Repeatable.** Existing PPAs are reused and reconciled: missing architectures
are added (enabled ones are never removed), and a wrong main-archive
dependency is replaced. ppa-dev-tools can only *add* a dependency, so removal
is done through launchpadlib. PPAs are never deleted automatically.

**Cleaning PPAs.** When testing PPAs are no longer needed, use `sru ppa clean`
to remove them:

```sh
sru ppa clean                   # remove all PPAs for configured releases
sru ppa clean --release n       # remove PPAs only for noble
sru ppa clean --dry-run         # show what would be deleted
```

This permanently deletes the PPAs from Launchpad. Use `--dry-run` to preview
the deletion before confirming. All options (package, lp bug, owner, release)
work the same way as with `sru ppa create`.

**Ownership.** The owner comes from `--owner`, then `launchpad.owner`, then
the owner of PPAs already recorded in `.sru.toml`, then your authenticated
Launchpad login. An owner inferred from your login is saved as
`launchpad.owner`, so later commands target the same PPAs. Successfully
configured PPAs are recorded under `[ppas.<codename>]`, unless CLI options
overrode the package, bug or owner.

## Uploads

```sh
sru ppa upload FILE_source.changes [--baseline both|updates|proposed]
                                   [--lp N] [--release R] [--owner O]
                                   [--force] [--dry-run]
```

* The package comes from `Source`, the release from `Distribution`, and the
  bug from the workspace or `--lp`. The file's name and directory are
  ignored, and bug numbers mentioned in the changelog are not used.
* sru checks that the file is a signed, source-only upload (`Architecture:
  source`, no `.deb`/`.udeb`/`.ddeb`), that every referenced file exists with
  the right size and SHA-256, that the package and release belong to the
  workspace, and that the target PPAs exist with the right pocket
  configuration. It also checks that the PPAs match those recorded in
  `.sru.toml`.
* `Distribution` must be a workspace series in the release pocket. dput-ng's
  `ppa` profile and Launchpad accept only release-pocket uploads to PPAs, so
  `noble-proposed` is rejected, as are `UNRELEASED` and multiple series.
  `--release` confirms the target and is rejected if it contradicts
  `Distribution`. sru never rewrites the signed file, and Launchpad routes
  uploads by that field, so `--release` cannot redirect an upload.
* Each target is uploaded with `dput -f ppa:OWNER/NAME FILE`. dput keeps a
  single `<changes>.ppa.upload` log for *all* `ppa:` targets and would refuse
  the second PPA, so sru passes `-f` and keeps its own per-PPA record in
  `.sru-state/uploads.json`. Targets already uploaded with the same file are
  skipped unless you pass `--force`.
* If one PPA succeeds and the other fails, sru reports partial success (exit
  code 7) and prints a targeted retry, e.g. `--baseline proposed`.

A successful upload only means Launchpad received the files. Launchpad accepts
or rejects them by e-mail, and builds come later.

## Authentication

sru stores no credentials and prints no secrets. One Launchpad authorization
serves both sru and ppa-dev-tools, so you are asked to authorize only once.

* **sru's launchpadlib access** is anonymous for reads. For writes it uses the
  credentials in `LP_CREDENTIALS` if that variable is set (the same variable
  ppa-dev-tools reads). Otherwise it logs in through
  `Launchpad.login_with("sru-workbench")`, which uses your keyring and asks
  for the access level ppa-dev-tools needs. Set `launchpad.owner` to avoid a
  login just to infer the PPA owner.
* **ppa-dev-tools** receives those same credentials in its `LP_CREDENTIALS`
  environment variable, set only for `ppa` commands. They never appear on a
  command line, in output or in `.sru.toml`. Dry runs never authenticate.
* **No keyring** (SSH or headless host)? `sru doctor` reports it. On a desktop
  session run `ppa credentials` (it writes `credentials.oauth`), `chmod 600`
  that file, and on the headless host
  `export LP_CREDENTIALS="$(cat credentials.oauth)"`. Treat the file like a
  password.
* **Uploads** go over anonymous FTP to `ppa.launchpad.net`. Launchpad
  authenticates them by the OpenPGP signature.

## Concurrency

`init`, `config set`, `ppa create` and `ppa upload` hold an exclusive lock
(`.sru-state/lock`) on the workspace, so two runs cannot overwrite each
other's `.sru.toml` changes or upload the same file twice. A second command
exits with code 8. The lock is released when the command ends, even if it
crashes. Read-only commands (`config show`, `doctor`) and `--dry-run` do not
need it.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 2 | invalid command line |
| 3 | configuration missing, invalid or unsupported |
| 4 | validation failed (input, release, .changes, PPA state) |
| 5 | required tool or data missing |
| 6 | external command or service failed |
| 7 | partial success (some releases/PPAs/uploads failed) |
| 8 | another sru command is using the workspace |
| 130 | interrupted (completed steps are kept; rerun to resume) |

## Development

```sh
poetry install
poetry run pytest
poetry run ruff check src tests && poetry run ruff format --check src tests
```

Tests replace git-ubuntu, pull-lp-source, ppa-dev-tools, dput and Launchpad
with fakes (see `tests/conftest.py`). They never contact Launchpad or upload
anything.

Live tests (`tests/test_live.py`, marker `live`) use the real tools and
Launchpad to catch drift in them. They are skipped unless you opt in:

```sh
SRU_LIVE=1 poetry run pytest -m live
# also creates real PPAs, which sru never deletes:
SRU_LIVE=1 SRU_LIVE_CREATE_PPAS=1 SRU_LIVE_OWNER=my-team poetry run pytest -m live
```

Module layout (`src/sru_workbench/`):

| Module | Responsibility |
|---|---|
| `cli.py` | Click commands only: parse, call, print |
| `config.py` | `.sru.toml` schema, discovery, atomic writes, `config set` |
| `releases.py` | distro-info parsing, alias resolution, collision checks |
| `workspace.py` | workspace root and release directories |
| `resolve.py` | CLI-over-config precedence for package, bug, owner, releases |
| `initialize.py`, `sources.py` | `init` planning; git-ubuntu and pull-lp-source fetchers |
| `ppa_targets.py` | PPA names and identities per release/baseline |
| `ppadevtools.py` | `ppa` CLI adapter; passes shared credentials by environment |
| `launchpad.py` | launchpadlib reads (architectures, PPA state), the few writes, and the shared login |
| `locking.py` | per-workspace exclusive lock for mutating commands |
| `doctor.py` | `sru doctor` host checks |
| `ppa_setup.py` | create/reconcile planning and execution |
| `changes.py`, `upload.py` | `.changes` validation, target selection, dput, upload record |

Future commands (`build`, `status`, `test`, `verify`, `sponsor`) can be added
as new commands on `cli`, reusing `Workspace`, `resolve_*`, `build_targets`
(both baselines per release) and the `LaunchpadClient` protocol.

## Manual integration test (optional)

This creates real PPAs under your account and uploads to them. Use a
throwaway bug number and a small package, and delete the PPAs afterwards on
Launchpad yourself; sru never deletes them.

1. `mkdir /tmp/sru-it && cd /tmp/sru-it`
2. `sru init --releases noble --package hello --lp 1 --dry-run`, then run it
   without `--dry-run`. Check `git -C n/hello branch -vv` shows
   `ubuntu/noble-devel` tracking `pkg/ubuntu/noble-devel`.
3. Run `sru init` again: everything should be reported as already present.
4. `sru ppa create --dry-run`, then `sru ppa create`. On Launchpad, check
   that both PPAs exist with all architectures, and that the proposed one
   lists *Primary Archive for Ubuntu - PROPOSED* under dependencies. Run it
   again and check that nothing changes.
5. In `n/hello`, add a changelog entry with `dch -i` (distribution `noble`),
   then `debuild -S -d`.
6. `sru ppa upload ../hello_*_source.changes --dry-run`, then without
   `--dry-run`. Expect two acceptance e-mails. Running it again should skip
   both targets.
7. Partial failure: upload a new version with `--baseline updates`, then run
   with the default `both`. The updates target is skipped and only the
   proposed one is uploaded.
8. Delete the test PPAs from their Launchpad pages.
