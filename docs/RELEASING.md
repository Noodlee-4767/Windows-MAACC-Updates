# Release workflow

1. Build and test using the commands in the root README.
2. Run `python tools/finalize_artifacts.py` to assemble the current source bundle and asset checksums.
3. Authenticate GitHub with `git credential-manager github login --device --no-ui`. Credentials stay in Git Credential Manager; never commit a token.
4. Run `python tools/publish_releases.py --plan` to inspect the release inventory, then `python tools/publish_releases.py --publish` to upload it. This script uses the existing Git credential helper, creates missing releases as drafts, verifies asset hashes, and publishes only after every planned asset is present.
5. Push the source branch and merge it when ready. `Windows-latest.json` points to the versioned GitHub Release asset. Existing `main` update URLs remain untouched until merge.

The publisher never replaces an existing asset with different bytes. It stops for review on a filename/hash conflict. Historical `.msupdate` files in the repository root are grouped by version and retained in Releases. Existing tags/releases are reused. The newest version is marked latest; archived versions are not.

Installer `.exe` files must come from the actual installer build. None was supplied in this workspace or found in the remote repository. Do not rename an update archive to `.exe` or claim a source bundle is an installer. A supplied executable can be attached to the matching release separately.

Generated output stays in the ignored `release/` folder. Keep source, tests, documentation, and the small update feed in Git. Keep local proxy research and runtime configuration out of source commits.
