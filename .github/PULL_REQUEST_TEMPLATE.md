## What this changes

## Checklist
- [ ] `python tests/test_smoke.py` passes
- [ ] Changed scanning or linking? I added a case to `tests/test_smoke.py`, including one that must NOT link
- [ ] I added a line under `## [Unreleased]` in `CHANGELOG.md` (and did not bump the version)
- [ ] Scans still never create assets, and the server still refuses a network address without a password
- [ ] No real addresses, device names, serial numbers or passwords in the diff
