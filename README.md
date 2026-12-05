# Mindspark Bot for Windows

Windows bot source, reproducible update builder, and regression tests.

Download update packages and source bundles from [GitHub Releases](https://github.com/Noodlee-4767/Windows-MAACC-Updates/releases). Executables, when supplied, also belong there. This checkout contains no installer or executable build recipe; an `.msupdate` updates an existing installation.

## Repository layout

| Path | Purpose |
| --- | --- |
| `src/` | Proxy routing, tab grouping, certificate policy, recovery, and settings modules |
| `baseline/` | Original v1.2.6 source and manifest used by the asserted patch builder |
| `tools/` | Build, packaging, publishing, and diagnostic scripts |
| `tests/` | Regression tests and local browser fixtures |
| `docs/` | Installation guide, change notes, and recorded test evidence |
| `Windows-latest.json` | Small updater feed pointing to a versioned Release asset |
| `release/` | Ignored local build output; uploaded as Release assets |

## Build and verify

Use Python 3.12 on Windows and Microsoft Edge for browser integration tests.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python tools/build_release.py
.venv\Scripts\python -m unittest discover -s tests -v
.venv\Scripts\python tests/browser_integration.py
.venv\Scripts\python tests/proxy_groups_integration.py
.venv\Scripts\python tests/certificate_integration.py
.venv\Scripts\python tools/finalize_artifacts.py
```

The builder preserves answering handlers and the original update verifier. Tests compare answering-handler syntax trees against the supplied baseline. Browser tests use loopback fixtures and synthetic location responses, not student accounts. The checked-in TLS key is public localhost test material and is never included in the application update.

## Publishing

See [release workflow](docs/RELEASING.md). Binary files are ignored by Git. Historical packages remain available as Release assets; moving them out of the branch does not rewrite Git history.

The branch's updater feed changes to the Release URL only after its matching asset is uploaded and verified. Merge this branch to make that feed available at the existing `main/Windows-latest.json` address.

## Runtime behavior

Groups contain up to three tabs. P1–P15 identify proxy slots; P0 uses the direct connection. Distinct proxies use separate browser contexts/windows, and recovery retains the original proxy. Public proxy availability is checked at runtime and is not guaranteed by old test reports.

Version 1.2.9 enables the requested certificate exception for exactly `https://learn.mindspark.in:443`. Other origins and the IP verification service keep certificate validation. The exception can be disabled in Proxy settings. See the [installation guide](docs/INSTALL_AND_PROXY_GUIDE.txt) for details.
