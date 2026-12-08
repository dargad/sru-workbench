# Publishing sru-workbench to PyPI

This document describes how to publish sru-workbench to PyPI using GitHub Actions.

## Prerequisites

1. **PyPI Account**: Create an account at https://pypi.org/account/register/
2. **TestPyPI Account** (optional): Create an account at https://test.pypi.org/account/register/
3. **GitHub Repository Settings**: Configure trusted publishing

## GitHub Actions Workflows

Two workflows are configured:

### 1. `tests.yml` - Continuous Integration
Runs on:
- Push to main/master branches
- Pull requests to main/master branches
- Manual trigger (`workflow_call`)

Tests:
- Python 3.11, 3.12, 3.13
- Linting with ruff (check and format)
- Full test suite
- Distribution package build

### 2. `publish-pypi.yml` - PyPI Publishing
Triggers on:
- **GitHub Release** (automatic): Publishes to PyPI when you create a release
- **Manual workflow dispatch**: For publishing to TestPyPI or manual PyPI publishing

## Setting Up Trusted Publishing (Recommended)

Trusted publishing uses OIDC tokens instead of API keys, which is more secure.

### For PyPI (Production)

1. Go to your PyPI account: https://pypi.org/account/
2. Navigate to: **Publishing** → **Configure trusted publishing**
3. Click: **Add a new pending publisher**
4. Fill in:
   - **GitHub repository owner**: Your GitHub username or org
   - **Repository name**: `sru-workbench`
   - **Workflow name**: `publish-pypi.yml`
   - **Environment name**: `pypi`
5. Click: **Add trusted publisher**

### For TestPyPI (Testing)

1. Go to TestPyPI account: https://test.pypi.org/account/
2. Navigate to: **Publishing** → **Configure trusted publishing**
3. Click: **Add a new pending publisher**
4. Fill in:
   - **GitHub repository owner**: Your GitHub username or org
   - **Repository name**: `sru-workbench`
   - **Workflow name**: `publish-pypi.yml`
   - **Environment name**: `testpypi`
5. Click: **Add trusted publisher**

## Publishing Workflows

### Publish to PyPI (Automatic)

1. Update version in `pyproject.toml`:
   ```
   version = "0.2.0"
   ```

2. Create a release on GitHub:
   ```bash
   git tag v0.2.0
   git push origin v0.2.0
   ```
   Or via GitHub UI:
   - Go to: **Releases** → **Draft a new release**
   - Set tag: `v0.2.0`
   - Add release notes
   - Click: **Publish release**

3. GitHub Actions automatically:
   - Runs tests
   - Builds distribution
   - Publishes to PyPI
   - Updates release notes

### Publish to TestPyPI (Manual)

For testing before production release:

1. Go to: **Actions** → **Publish to PyPI**
2. Click: **Run workflow**
3. Select: **testpypi** from dropdown
4. Click: **Run workflow**

The package will be published to test.pypi.org instead of pypi.org.

## Verifying Publication

### After Publishing to PyPI

```bash
# Wait 1-5 minutes for indexing
# Then verify:
pip install sru-workbench

# Or check on PyPI:
# https://pypi.org/project/sru-workbench/
```

### After Publishing to TestPyPI

```bash
# Install from TestPyPI
pip install -i https://test.pypi.org/simple/ sru-workbench

# Or check on TestPyPI:
# https://test.pypi.org/project/sru-workbench/
```

## Troubleshooting

### Permission Denied on PyPI

**Issue**: "403 Forbidden"
- **Cause**: Trusted publishing not configured or GitHub Actions can't access environment
- **Fix**: 
  1. Verify PyPI trusted publisher configuration
  2. Check GitHub environment settings in repo
  3. Ensure workflow has `permissions: id-token: write`

### Version Already Exists

**Issue**: "File already exists"
- **Cause**: Version already published to PyPI
- **Fix**: 
  1. Increment version in `pyproject.toml`
  2. Create new release with new version tag

### Tests Fail on Release

**Issue**: Workflow stops at tests
- **Cause**: Tests failed or linting issues
- **Fix**:
  1. Fix issues locally
  2. Push to main branch
  3. Verify tests pass
  4. Create release only after main branch is green

## Manual Publishing (Without GitHub Actions)

If you need to publish manually without GitHub Actions:

```bash
# Install build tools
pip install build twine

# Build distribution
python -m build

# Upload to TestPyPI (for testing)
python -m twine upload --repository testpypi dist/*

# Upload to PyPI (production)
python -m twine upload dist/*

# You'll be prompted for PyPI credentials or can use:
# - API tokens: Use as username "__token__" and token as password
# - Or configure ~/.pypirc with credentials
```

## CI/CD Security Best Practices

1. **Never commit API tokens** to the repository
2. **Use trusted publishing (OIDC)** instead of API tokens
3. **Keep branch protection enabled** to prevent direct commits to main
4. **Require PR reviews** before merging
5. **Run tests on all PRs** before allowing merge
6. **Use separate TestPyPI environment** for testing before production

## Related Files

- `.github/workflows/tests.yml` - Continuous integration workflow
- `.github/workflows/publish-pypi.yml` - PyPI publishing workflow
- `pyproject.toml` - Project metadata and version
- `LICENSE` - GPL-3.0-or-later license file
