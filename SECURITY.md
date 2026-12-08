# Security Policy

## Overview

This document outlines the security practices for the sru-workbench project, including how secrets are handled and best practices for contributors.

## Secrets Management

### ✅ What We Do

**No Secrets in Repository**
- ✅ No API keys or tokens hardcoded in source
- ✅ No passwords or credentials in configuration files
- ✅ No private keys or certificates in git history
- ✅ No environment-specific secrets in commits

**Security Best Practices**
- ✅ Uses OIDC (OpenID Connect) for PyPI publishing - no tokens needed
- ✅ GitHub workflows use trusted publishing
- ✅ Minimal permissions principle applied
- ✅ Separate environments for staging and production

### 🚫 What We Don't Do

**Never commit:**
- API keys or access tokens
- Password strings or credentials
- Private encryption keys
- SSH keys or certificates
- Cloud provider credentials (AWS, Azure, GCP)
- Database connection strings with passwords
- OAuth tokens or bearer tokens

## .gitignore Protection

The `.gitignore` file protects sensitive files and directories:

```
# Credentials and secrets
.env, .env.*               # Environment variables
.pypirc                    # PyPI configuration
*.key, *.pem, *.pfx       # Key and certificate files
.aws/, .azure/, .gcp/     # Cloud provider configs

# IDE and editor
.vscode/, .idea/          # Editor settings
*.swp, *.swo              # Editor temporary files

# Virtual environments
.venv/, venv/             # Python virtual environments
```

## For Contributors

### Before Committing

1. **Review your changes** for any sensitive data:
   ```bash
   git diff --staged
   ```

2. **Check for accidental secrets**:
   ```bash
   # Look for common patterns
   git diff --staged | grep -i "password\|token\|secret\|key"
   ```

3. **Never add** to source code or config:
   - API keys or tokens
   - Personal credentials
   - Private keys
   - Database passwords
   - OAuth tokens

### Configuration Files

**Local Configuration**
Create a local `.env` file for personal settings (not tracked):
```bash
# .env (not committed, in .gitignore)
LAUNCHPAD_API_KEY=your_key_here
```

**Team Configuration**
Use environment variables or external secret management:
- GitHub Actions use GitHub Secrets (not visible in logs)
- Local development uses .env files (gitignored)
- CI/CD uses trusted publishers (no tokens)

## GitHub Actions Workflow Security

### Publishing Workflow

The `publish-pypi.yml` workflow uses secure practices:

✅ **Trusted Publishing (OIDC)**
- No API tokens stored in GitHub Secrets
- OpenID Connect tokens issued by GitHub
- Tokens are short-lived and scoped
- Tokens expire after single use

✅ **Minimal Permissions**
- `id-token: write` for OIDC (publishing only)
- `contents: read` for checking out code
- No overly broad permissions

✅ **Environment Separation**
- `pypi` environment for production
- `testpypi` environment for testing
- Different configurations per environment

### Best Practices in Workflows

**Don't use:**
```yaml
# ❌ BAD: Hardcoded tokens
env:
  PYPI_TOKEN: ghp_xxxxxxxxxxxxxxxxxxxx

# ❌ BAD: Credentials in script
run: |
  echo ${{ secrets.PYPI_PASSWORD }}
```

**Do use:**
```yaml
# ✅ GOOD: GitHub Secrets (masked in logs)
env:
  GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}

# ✅ GOOD: Trusted publishing (no tokens)
permissions:
  id-token: write

# ✅ GOOD: GitHub context variables
run: echo "Repository: ${{ github.repository }}"
```

## Security Audit Results

**Latest Audit: 2026-12-08**

Scans performed:
- ✅ Git history analysis (20+ commits)
- ✅ Source code analysis (Python files)
- ✅ Configuration file review
- ✅ Workflow file verification
- ✅ Comprehensive pattern matching

Results:
- Hardcoded secrets: 0 found ✅
- API keys: 0 found ✅
- Private keys: 0 found ✅
- Passwords: 0 found ✅
- Tokens: 0 found ✅

**Conclusion**: Repository is clean and secure for public distribution.

## Reporting Security Issues

If you discover a security vulnerability:

1. **Do NOT** create a public issue
2. **Email** the maintainers with details
3. **Include** the affected version and reproduction steps
4. **Allow** time for a fix before public disclosure

Maintainers will:
- Acknowledge receipt within 24 hours
- Assess the severity
- Develop a fix
- Coordinate a security release if needed

## Secure Development Checklist

Before submitting a pull request:

- [ ] No secrets in code or config files
- [ ] No API keys or tokens in commits
- [ ] No private keys or certificates
- [ ] No passwords or credentials
- [ ] Environment-specific settings in .env (gitignored)
- [ ] Sensitive data passed via environment variables
- [ ] Third-party credentials never logged
- [ ] All tests pass locally
- [ ] Code reviewed for security issues

## Third-Party Dependencies

### Dependency Management

The project uses Poetry for dependency management:
- `pyproject.toml` - Lists all dependencies
- Dependencies are version-pinned in `poetry.lock`
- Regular security updates via dependabot

### Reviewing Dependencies

When adding new dependencies:
1. Check if the package is from a trusted source
2. Review the package's security record
3. Keep dependencies up to date
4. Remove unused dependencies

## Credentials Lifecycle

### PyPI Publishing Credentials

**Old Approach (Not Used)**
```
❌ API tokens stored in GitHub Secrets
❌ Tokens visible in logs during publish
❌ Long-lived tokens (security risk)
❌ Manual token rotation needed
```

**Current Approach (OIDC)**
```
✅ No tokens stored in GitHub Secrets
✅ Tokens never visible in logs
✅ Short-lived tokens (automatically rotated)
✅ Automatic token exchange via OIDC
```

### Local Development Credentials

For local Launchpad access:
1. Create `.env` file (gitignored)
2. Store credentials there
3. Use `python-dotenv` to load them
4. Never commit `.env` file

Example `.env`:
```bash
# .env (not committed)
LAUNCHPAD_EMAIL=your_email@example.com
LAUNCHPAD_API_KEY=your_api_key
```

## References

- [GitHub: Securing workflows](https://docs.github.com/en/actions/security-guides/security-hardening-for-github-actions)
- [GitHub: OIDC Token Exchange](https://docs.github.com/en/actions/deployment/security-hardening-your-deployments/using-openid-connect-with-reusable-workflows)
- [PyPI: Trusted Publishing](https://docs.pypi.org/pypi/help/#apitoken)
- [OWASP: Secrets Management](https://owasp.org/www-community/Secrets_Management)
- [git-secrets](https://github.com/awslabs/git-secrets)
- [TruffleHog](https://github.com/trufflesecurity/trufflehog)

## Questions?

If you have questions about security practices, please:
1. Check this document
2. Review the PUBLISHING.md guide
3. Contact the maintainers

---

**Last Updated**: 2026-12-08
**Status**: ✅ All security checks passed
**Version**: 1.0
