# Contributing

Bug reports with a small header that reproduces the problem are the most useful contribution.
Use the issue templates; they ask for the command line, the config and the versions.

## Setup

You need Python 3.10 or newer, [Goose v2026.4](https://github.com/aardappel/goose/releases/tag/v2026.4)
on `PATH`, and a C toolchain: an x64 Visual Studio Developer Command Prompt on Windows, Clang
with its resource headers on Linux, Xcode command-line tools on macOS.

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install -r .github/requirements-ci.txt   # the ruff version CI uses
python -m pip install -e .
```

To change a CI tool version, edit `.github/requirements-ci.in` and regenerate the pinned file with
the `uv pip compile` command written at its top.

## Checks

```sh
python -m unittest discover -s tests -v            # mapping unit tests, about 10 s
python tests/e2e.py --cache .cache/c2goose         # zlib, SQLite, raylib, time.h
ruff check . && ruff format --check .
```

`tests/e2e.py` downloads pinned sources once into the cache directory. Pass case names
(`z sql ray rayapi calendar libclang`) to run some of them, and `--dest DIR` to keep the generated
packages for inspection. CI runs all of it on Linux, macOS and Windows.

## Changing the mapping

- A new C construct gets a declaration in the `HEADER` fixture of `tests/test_mapping.py`, an
  assertion on the generated Goose, and, if it has run-time behaviour, a line in
  `test_runs_under_goose`.
- Anything that cannot be mapped is reported with a reason and a source location. Never drop a
  declaration silently.
- Output must stay deterministic: `test_reproducible` regenerates the fixture and compares bytes.
- Update the mapping table in `README.md`, and `docs/design.md` if the decision is not obvious.
- Rough edges found in Goose itself go in `docs/goose-notes.md`, so they can be reported upstream.

## Pull requests

Keep them focused, add a `CHANGELOG.md` line under "Unreleased", and describe what the
change does to generated packages. By contributing you agree that your work is licensed under
the Apache License 2.0, like the rest of the project.
