# Security policy

## What c2goose trusts

c2goose runs libclang, `goose` and, with `--verify`, your C compiler on the headers, include
paths and config you give it. The `wrappers` in a config are C source pasted into the generated
adapter, and the generated package compiles and links the headers and sources it names. Treat
headers and configs from someone else like any other code you build.

The end-to-end tests download zlib, SQLite and raylib from their upstream sites and the Goose
release from GitHub. Each download is checked against a pinned SHA-256 before use.

## Reporting

Please do not open a public issue. Use GitHub's private vulnerability reporting:
**Security → Report a vulnerability** on the repository page. You should get a first reply within
a week.

## Scope

Of particular interest:

- generated code that is wrong in a way the layout checks do not catch: a record, constant or
  adapter that compiles but reads or writes the wrong memory;
- a header or config that makes c2goose write outside its output directory;
- the workflows (anything that lets a pull request run code with write access or secrets).

Bugs in a library you bind belong to that library's project.
