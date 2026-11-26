## What and why

<!-- What does this change, and which issue does it address? -->

## Checklist

- [ ] `python -m unittest discover -s tests` passes
- [ ] `python tests/e2e.py --cache .cache/c2goose` passes, or the change cannot affect generated packages
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] A new C construct or config key has a unit test and a row in the README mapping table
- [ ] `CHANGELOG.md` has an entry under "Unreleased"
