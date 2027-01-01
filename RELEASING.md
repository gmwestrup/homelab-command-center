# Releasing

Releases are automatic. Bump the version, push to `main`, and GitHub
Actions builds and publishes the release (and creates the `vX.Y.Z` tag
itself). No manual tagging.

Each release has these files attached:

- `HomelabCommandCenter-vX.Y.Z.exe` - Windows, nothing to install
- `homelab-command-center-windows-vX.Y.Z.zip` - Windows with Python
- `homelab-command-center-docker-vX.Y.Z.zip` - Docker / NAS
- `homelab-command-center-vX.Y.Z.zip` - the whole project
- the `.whl` and `.tar.gz` Python builds

It also publishes the Docker image
`ghcr.io/gmwestrup/homelab-command-center:X.Y.Z` and updates `:latest`.

## One-time setup on github.com

1. Before the first release: open the repo > **Settings > Actions > General >
   Workflow permissions**, choose **Read and write permissions**, **Save**.
2. After the first Docker run: your **Profile > Packages >
   homelab-command-center > Package settings > Change visibility > Public**,
   so a NAS can pull the image without logging in.

## Steps (GitHub Desktop)

1. Add your notes under `## [Unreleased]` in `CHANGELOG.md`.
2. In GitHub Desktop, choose **Repository > Open in Command Prompt** and run
   `python tools/bump_version.py X.Y.Z`.

   Patch (`0.1.1`) for fixes, minor (`0.2.0`) for new features, major
   (`1.0.0`) for breaking changes. It updates `pyproject.toml`,
   `command_center/__init__.py` and the README badge, moves the Unreleased
   notes into a new dated section, and fixes the links at the bottom.
3. **Commit to main**, then **Push origin**. The release, zips, exe and
   Docker image are then built automatically.
4. Open the **Actions** tab on GitHub. When *Release* and *Publish Docker
   image* are green, the release is under **Releases**.

## What the workflow checks

- every version location has the same `X.Y.Z` version
- `CHANGELOG.md` has a section for that version (no notes, no release)
- `tests/test_smoke.py` passes on Linux and Windows
- the Docker image builds, asks for the password, and can save
- the Windows exe starts and serves the page

If release `vX.Y.Z` already exists the workflow does nothing, so ordinary
pushes are safe. You can also run it by hand from
**Actions > Release > Run workflow**.

## If a run fails

Before the *Create the release* step, nothing was published: fix the
problem, commit, push, then use **Actions > Release > Run workflow**. If
only the Docker image failed, use **Actions > Publish Docker image > Run
workflow** and pick the `vX.Y.Z` tag.
