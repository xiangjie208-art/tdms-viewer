# Release Guide

## Before publishing

1. Confirm the repository links in `pyproject.toml` and `CITATION.cff` point to the intended GitHub account.
2. Confirm the copyright holder in `LICENSE`.
3. Run `pytest` and `ruff check .`.
4. Confirm `git status` does not include `user_data`, TDMS files, or experimental exports.
5. Update `src/tdms_fingerprint_viewer/__init__.py` and `CHANGELOG.md` with the same version.

## Local Windows build

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_windows.ps1
```

Outputs are written under `release/`. If Inno Setup 6 is installed, the script also builds an installer. The installer offers a desktop shortcut task and always creates a Start Menu entry.

## GitHub release

Push a semantic-version tag:

```powershell
git tag v2.3.1
git push origin v2.3.1
```

The release workflow builds on a clean Windows runner, uploads artifacts, and creates the GitHub Release for version tags.

## Code signing

Unsigned executables may trigger Windows SmartScreen or antivirus warnings. `scripts/build_windows.ps1` and `.github/workflows/release-windows.yml` include built-in optional Authenticode signing for both `TDMS-Viewer.exe` and `TDMS-Viewer-Setup-x64.exe` (signed before computing `SHA256SUMS.txt`).

To enable signing in GitHub Actions:

1. Obtain an Authenticode certificate (for open-source projects, [SignPath Foundation](https://signpath.org/) provides free code signing, or use an OV/EV certificate from a CA).
2. Encode the `.pfx` certificate as base64 and add these repository secrets in GitHub Settings → Secrets and variables → Actions:
   - `WINDOWS_CERT_PFX_BASE64`: base64-encoded `.pfx` file contents
   - `WINDOWS_CERT_PASSWORD`: certificate password (if protected)
   - `WINDOWS_TIMESTAMP_URL` (optional): RFC 3161 timestamp server URL (defaults to `http://timestamp.digicert.com`)
3. When these secrets are absent, the release workflow still succeeds and produces unsigned builds.
