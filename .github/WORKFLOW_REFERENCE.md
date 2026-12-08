# GitHub Actions Workflow Reference

Quick reference for sru-workbench CI/CD workflows.

## Workflows

### tests.yml - Continuous Integration
Runs on every push and pull request to main/master branches.

```yaml
Triggers: 
  - push to main/master
  - pull requests
  - workflow_call

Jobs:
  - test: Python 3.11, 3.12, 3.13 with ruff linting
  - build: Distribution package generation
```

**Status Badge**:
```markdown
![Tests](https://github.com/username/sru-workbench/actions/workflows/tests.yml/badge.svg)
```

### publish-pypi.yml - PyPI Publishing
Publishes package to PyPI when you create a GitHub release.

```yaml
Triggers:
  - release published (automatic)
  - workflow_dispatch (manual for TestPyPI)

Jobs:
  - build: Creates wheel and source distributions
  - publish-to-pypi: Publishes to PyPI (on release)
  - publish-to-testpypi: Publishes to TestPyPI (manual)
  - github-release-notes: Posts release notification
```

**Security**: Uses trusted publishing (OIDC) - no API tokens needed.

## Publishing to PyPI

### Automatic (Recommended)

1. **Update version** in `pyproject.toml`:
   ```toml
   version = "0.2.0"
   ```

2. **Create release** on GitHub:
   - Via Git: `git tag v0.2.0 && git push origin v0.2.0`
   - Via UI: Releases → Draft a new release → Publish

3. **Monitor** at: Actions → Publish to PyPI

4. **Verify** at: https://pypi.org/project/sru-workbench/

### Manual (TestPyPI)

1. Go to: **Actions** → **Publish to PyPI**
2. Click: **Run workflow**
3. Select: **testpypi**
4. Click: **Run workflow**
5. Monitor at: Actions → Publish to PyPI
6. Verify at: https://test.pypi.org/project/sru-workbench/

## Setup

See [PUBLISHING.md](../PUBLISHING.md) for complete setup instructions.

**TL;DR**:
1. Add trusted publishers on PyPI and TestPyPI
2. Create a release to publish
3. That's it! Workflows handle the rest.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "403 Forbidden" | Configure trusted publishers (see PUBLISHING.md) |
| "File already exists" | Increment version and create new release |
| Tests fail on PR | Fix issues locally, push to main first |
| Workflow doesn't run | Verify branch protection and trigger conditions |

## Files

- `.github/workflows/tests.yml` - Testing workflow
- `.github/workflows/publish-pypi.yml` - Publishing workflow
- `PUBLISHING.md` - Complete setup guide
- `pyproject.toml` - Project metadata

## Environment Variables

None required - uses trusted publishing (OIDC).

## Artifact Retention

- Workflow artifacts: 90 days (GitHub default)
- PyPI packages: Permanent
- TestPyPI packages: Can be deleted manually

## Status Checks

Required checks for PR merge:
- ✓ tests (Python 3.11)
- ✓ tests (Python 3.12)
- ✓ tests (Python 3.13)
- ✓ build (artifact generation)
