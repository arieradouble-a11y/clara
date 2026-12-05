# Releasing & Distributing Clara

Clara ships through four open-source channels. Each one is automated via GitHub
Actions so cutting a release is a single tag push once the one-time setup is done.

## 1. PyPI (`clara-plain`) + GitHub Release

Workflow: [`.github/workflows/release.yml`](../.github/workflows/release.yml)

One-time setup (no long-lived secret token needed):
1. Create a pending Trusted Publisher at
   `https://pypi.org/manage/account/publishing/`:
   - **PyPI Project Name**: `clara-plain`
   - **Owner**: `arieradouble-a11y`
   - **Repository name**: `clara`
   - **Workflow name**: `release.yml`
   - **Environment name**: `pypi`
2. Create a GitHub environment named `pypi` in **Settings → Environments**.

Cut a release:
```bash
# Bump version in pyproject.toml and clara/__init__.py, update CHANGELOG.md, then:
git tag v0.1.0
git push origin v0.1.0
```
GitHub Actions builds the wheel + sdist, validates with `twine check`, publishes
to PyPI via OIDC Trusted Publishing, and creates a GitHub Release with attached
artifacts.

## 2. npm (`@clara-a11y/core` and `@clara-a11y/react`)

Workflow: [`.github/workflows/release-npm.yml`](../.github/workflows/release-npm.yml)

One-time setup:
1. Create the `@clara-a11y` scope/org on npmjs.com (or update the scope in both
   `packages/*/package.json` files).
2. Add an npm Automation token as repository secret `NPM_TOKEN` in
   **Settings → Secrets and variables → Actions**.

Test safely first with **Actions → Release npm → Run workflow (`dry_run: true`)**,
then cut a release:
```bash
git tag npm-v0.1.0
git push origin npm-v0.1.0
```
The workflow builds and tests both packages, rewrites `@clara-a11y/react`'s local
`file:../clara-a11y` dependency to `^<version>`, and publishes with `--provenance`.

## 3. GitHub Pages (zero-backend interactive demo)

Workflow: [`.github/workflows/pages.yml`](../.github/workflows/pages.yml)

One-time setup:
1. Open **Settings → Pages** → **Build and deployment → Source** → select
   **GitHub Actions**.
2. Trigger **Actions → Deploy Demo to GitHub Pages → Run workflow** (after that,
   any push touching `docs/demo/**` deploys automatically).

## 4. Reusable GitHub Action (`action.yml`)

Available immediately to any repository with no extra setup:
```yaml
- uses: arieradouble-a11y/clara@main
  with:
    source-file: docs/original.txt
    output-file: docs/plain.txt
    lang: ru
    strict: true
```
