"""Check a configuration's shape before generation and what it names after."""

import re

from .mapping import POINTER_MODES

LISTS = ("allow", "block", "opaque", "addresses")
PATTERNS = ("allow", "block")
KEYS = {*LISTS, "rename", "params", "wrappers", "build"}
BUILD_KEY = re.compile(
    r"(c_(?:sources|libs|flags_cc|flags_msvc)|dylibs)(_(?:windows|linux|macos))?"
)


def strings(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def validate(cfg):
    if not isinstance(cfg, dict):
        raise ValueError("config: expected an object")
    unknown = set(cfg) - KEYS
    if unknown:
        raise ValueError("unknown config keys: " + ", ".join(sorted(unknown)))
    for key in LISTS:
        if key in cfg and not strings(cfg[key]):
            raise ValueError(f"config {key}: expected a list of strings")
    for key in PATTERNS:
        for i, p in enumerate(cfg.get(key, [])):
            try:
                re.compile(p)
            except re.error as e:
                raise ValueError(f"config {key}[{i}]: invalid regex {p!r}: {e}") from None
    rename = cfg.get("rename", {})
    if not isinstance(rename, dict) or not all(isinstance(v, str) for v in rename.values()):
        raise ValueError("config rename: expected an object of strings")
    params = cfg.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("config params: expected an object")
    for fn, modes in params.items():
        if not isinstance(modes, dict):
            raise ValueError(f"config params.{fn}: expected an object of parameter modes")
        for p, mode in modes.items():
            if mode not in POINTER_MODES:
                raise ValueError(
                    f"config params.{fn}.{p}: unknown mode {mode!r}; one of "
                    + ", ".join(POINTER_MODES)
                )
    wrappers = cfg.get("wrappers", [])
    if not isinstance(wrappers, list):
        raise ValueError("config wrappers: expected a list")
    for i, w in enumerate(wrappers):
        if (
            not isinstance(w, dict)
            or set(w) != {"signature", "body"}
            or not all(isinstance(v, str) for v in w.values())
        ):
            raise ValueError(f'config wrappers[{i}]: expected {{"signature": ..., "body": ...}}')
    build = cfg.get("build", {})
    if not isinstance(build, dict):
        raise ValueError("config build: expected an object")
    for k, v in build.items():
        if not BUILD_KEY.fullmatch(k) or not strings(v):
            raise ValueError(f"config build.{k}: unknown key or not a list of strings")


def unmatched(cfg, report):
    named = {r["name"] for r in report}
    functions = {r["name"] for r in report if r["kind"] == "FUNCTION_DECL"}
    found = {"rename": named, "opaque": named, "params": functions}
    warnings = []
    for key, known in found.items():
        missing = sorted(set(cfg.get(key, [])) - known)
        if missing:
            warnings.append(f"config {key} names nothing in the headers: " + ", ".join(missing))
    return warnings
