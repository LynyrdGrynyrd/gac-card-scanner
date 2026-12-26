"""The files split out of app/ui.py since 2026-12: they reach every name of ui.py through `U`, also the ones that live in
their own file, because tests put another function or setting under a name on `ui`."""

import ast, dis, importlib, pathlib, types

import app

APP = pathlib.Path(app.__file__).parent
SPLIT = {f.stem: f.read_text(encoding="utf-8") for f in APP.glob("*.py")}
SPLIT = {name: src for name, src in SPLIT.items() if "\nfrom . import ui as U\n" in src}
# split in 2026-10: these call the names of their own file directly
OLDER = {"pages", "privacy", "exporting", "audit_log", "admin_files"}


def test_every_name_taken_from_ui_exists(env):
    """A wrong U.<name> is no error until that line runs, and no linter sees it."""
    assert {"undoing", "back_photo", "ai_check"} <= SPLIT.keys()
    for name, src in SPLIT.items():
        used = {
            n.attr
            for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "U"
        }
        assert not [n for n in sorted(used) if not hasattr(env["ui"], n)], name


def _made(src):
    """The functions and values a file makes itself, by name."""
    for s in ast.parse(src).body:
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield s.name
        elif isinstance(s, (ast.Assign, ast.AnnAssign)):
            targets = s.targets if isinstance(s, ast.Assign) else [s.target]
            yield from (n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name))


def _globals_used(code):
    yield from (i.argval for i in dis.get_instructions(code) if i.opname == "LOAD_GLOBAL")
    for c in code.co_consts:  # the functions and comprehensions inside it
        if isinstance(c, types.CodeType):
            yield from _globals_used(c)


def test_own_names_are_passed_on_and_used_through_ui(env):
    for name in SPLIT.keys() - OLDER:
        part, own = importlib.import_module("app." + name), set(_made(SPLIT[name]))
        assert not [n for n in sorted(own) if getattr(env["ui"], n, None) is not getattr(part, n)], name
        for fn in [v for v in (getattr(part, n) for n in sorted(own)) if isinstance(v, types.FunctionType)]:
            bare = own & set(_globals_used(fn.__code__))
            assert not bare, f"{name}.{fn.__name__}: write U.{', U.'.join(sorted(bare))}"
