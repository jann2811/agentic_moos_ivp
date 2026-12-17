#!/usr/bin/env python3
"""List every keyboard shortcut of pMarineViewer, read from its C++ source.

pMarineViewer's menu bar is built in three steps (see CLAUDE.md, "Marine viewers"):

  MarineGUI      static Fl_Menu_Item menu_[] array + addGeoAttrMenu()
  MarineVehiGUI  augmentMenu()  (vehicle menus)
  PMV_GUI        augmentMenu() + items added later at runtime
                 (reference vehicles, actions, mouse pokes, scope variables)

The script parses both forms - rows of the static array and
`m_menubar->add(label, shortcut, ...)` calls, including calls that span several
lines - and applies FLTK's rule that add() with an existing path replaces that
item. Calls to removeMenuItem("path") are applied too. Items whose label is
added outside the constructors (e.g. when the first vehicle reports) are
marked "runtime".

Besides menu shortcuts it lists keys tested directly in handle() methods
(Fl::event_key() == ...) and mouse-wheel bindings; those are reported
separately and not counted as menu shortcuts.

    shortcuts.py                     # Markdown table to stdout
    shortcuts.py --format tsv        # one line per shortcut, stable order (for diffs)
    shortcuts.py --format json -o shortcuts.json
    shortcuts.py --check baseline.tsv   # exit 1 if the shortcuts differ from a saved TSV dump

Exit status: 0, or 1 with --check when shortcuts were added, removed or changed.
"""

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Order matters: it is the order in which the constructors build the menu.
SOURCES = [
    ("MarineGUI", "ivp/src/lib_marineview/MarineGUI.cpp"),
    ("MarineVehiGUI", "ivp/src/lib_marineview/MarineVehiGUI.cpp"),
    ("PMV_GUI", "ivp/src/pMarineViewer/PMV_GUI.cpp"),
]
HANDLER_SOURCES = SOURCES + [
    ("PMV_Viewer", "ivp/src/pMarineViewer/PMV_Viewer.cpp"),
    ("MarineViewer", "ivp/src/lib_marineview/MarineViewer.cpp"),
]

FL_SUBMENU = 64

# Functions that the constructors call: their items exist from startup. Items
# added from any other function appear only at runtime (first vehicle report,
# config params such as action=, scope=, left_context[...]=).
STARTUP_FUNCTIONS = {"MarineGUI::menu_[]", "MarineGUI::addGeoAttrMenu", "MarineVehiGUI::augmentMenu",
                     "PMV_GUI::augmentMenu", "MarineGUI::MarineGUI", "MarineVehiGUI::MarineVehiGUI",
                     "PMV_GUI::PMV_GUI"}

# Class chains for handle(): a base handle() is only reached if every override
# below it calls Base::handle().
CLASS_CHAINS = [["MarineGUI", "MarineVehiGUI", "PMV_GUI"], ["MarineViewer", "PMV_Viewer"]]

# FLTK key constants (Enumerations.H) that can appear in shortcuts.
FL_KEYS = {
    "FL_Up": "Up", "FL_Down": "Down", "FL_Left": "Left", "FL_Right": "Right",
    "FL_Home": "Home", "FL_End": "End", "FL_Page_Up": "PageUp", "FL_Page_Down": "PageDown",
    "FL_Tab": "Tab", "FL_Enter": "Enter", "FL_Escape": "Escape", "FL_BackSpace": "BackSpace",
    "FL_Delete": "Delete", "FL_Insert": "Insert",
}
KEYCODES = {32: "Space", 9: "Tab", 65289: "Tab", 65307: "Escape", 65293: "Enter"}
MODIFIERS = [("FL_CTRL", "Ctrl"), ("FL_ALT", "Alt"), ("FL_META", "Meta"),
             ("FL_COMMAND", "Cmd/Ctrl"), ("FL_SHIFT", "Shift")]


# ---------------------------------------------------------------------------
# Small C++ helpers
# ---------------------------------------------------------------------------
def strip_comments(text):
    """Remove // and /* */ comments, keeping string/char literals and line numbers."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, j))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def split_args(s):
    """Split a C++ argument list at top-level commas."""
    args, depth, cur, i = [], 0, [], 0
    while i < len(s):
        c = s[i]
        if c in "\"'":
            j = i + 1
            while j < len(s) and s[j] != c:
                j += 2 if s[j] == "\\" else 1
            cur.append(s[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        args.append("".join(cur).strip())
    return args


def matching_paren(text, open_ix):
    depth, i = 0, open_ix
    while i < len(text):
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < len(text) and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced parentheses")


def c_string(expr):
    """Value of a C string literal expression ("a" "b" concatenation), else None."""
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', expr)
    if not parts or re.sub(r'"(?:[^"\\]|\\.)*"', "", expr).strip():
        return None
    return "".join(parts)


def line_of(text, ix):
    return text.count("\n", 0, ix) + 1


def function_at(text, ix):
    """Name of the Class::method whose definition encloses position ix."""
    best = None
    for m in re.finditer(r"^[\w:<>\*&\s]*?\b(\w+::~?\w+)\s*\([^;{]*\)\s*(?:const\s*)?\{", text, re.M):
        if m.start() > ix:
            break
        best = m.group(1)
    return best or "?"


# ---------------------------------------------------------------------------
# Shortcut expressions
# ---------------------------------------------------------------------------
def parse_shortcut(expr):
    """Turn a C++ shortcut expression into (display string, ok).

    Returns ('', True) for no shortcut. Plain upper-case letters are shown as
    Shift+<lower>, because that is the key combination FLTK requires.
    """
    expr = expr.strip()
    if expr in ("0", "", "FL_NO_SHORTCUT"):
        return "", True
    mods, key = [], None
    tokens = re.findall(r"'(?:\\.|[^'])'|[^+\s]+", expr)
    for token in tokens:
        mod = dict(MODIFIERS).get(token)
        if mod:
            mods.append(mod)
        elif token in FL_KEYS:
            key = FL_KEYS[token]
        elif re.fullmatch(r"'(\\.|.)'", token):
            ch = token[1:-1].encode().decode("unicode_escape")
            if ch.isalpha() and ch.isupper():
                mods.append("Shift")
                ch = ch.lower()
            key = "Space" if ch == " " else ch
        elif re.fullmatch(r"FL_F\s*\+?\s*\d+", token) or re.fullmatch(r"FL_F", token):
            key = token.replace(" ", "")
        elif token.isdigit():
            key = KEYCODES.get(int(token), f"keycode {token}")
        else:
            return expr, False
    order = [m for _, m in MODIFIERS]
    mods = sorted(set(mods), key=order.index)
    return "+".join(mods + [key or "?"]), key is not None


# ---------------------------------------------------------------------------
# Collect menu items
# ---------------------------------------------------------------------------
def static_menu_items(text, cls, path):
    """Rows of `Fl_Menu_Item Class::menu_[] = { ... };`."""
    items = []
    m = re.search(r"Fl_Menu_Item\s+\w+::\w+\[\]\s*=\s*\{", text)
    if not m:
        return items
    stack, i = [], m.end()
    end = text.find("};", i)
    for row in re.finditer(r"\{([^{}]*)\}", text[i:end]):
        args = split_args(row.group(1))
        if not args or args[0] == "0":
            if stack:
                stack.pop()
            continue
        label = c_string(args[0])
        shortcut = args[1] if len(args) > 1 else "0"
        flags = args[4] if len(args) > 4 else "0"
        is_sub = flags.strip() == str(FL_SUBMENU) or "FL_SUBMENU" in flags
        full = "/".join(stack + [label.strip()])
        if is_sub:
            stack.append(label.strip())
        items.append(dict(path=full, label_expr=args[0], shortcut_expr=shortcut,
                          dynamic=False, submenu=is_sub, source=f"{path}:{line_of(text, i + row.start())}",
                          function=f"{cls}::menu_[]"))
    return items


def resolve_label(text, call_ix, expr):
    """Best-effort value of a non-literal label: the last `label = "..."` before the call."""
    var = re.match(r"(\w+)(?:\.c_str\(\))?$", expr.strip())
    if not var:
        return None, True
    name = var.group(1)
    body = text[:call_ix]
    fn_start = body.rfind("\n}")  # previous function end
    body = body[fn_start if fn_start >= 0 else 0:]
    value, dynamic = None, True
    for m in re.finditer(rf"\b{name}\s*(\+?=)\s*([^;]*);", body):
        lit = c_string(m.group(2))
        if m.group(1) == "=":
            value, dynamic = (lit, False) if lit is not None else ("<runtime>", True)
        else:
            value = (value or "") + (lit if lit is not None else "<runtime>")
            dynamic = dynamic or lit is None
    return value, dynamic


def add_calls(text, cls, path):
    items = []
    for m in re.finditer(r"m_menubar\s*->\s*add\s*\(", text):
        close = matching_paren(text, m.end() - 1)
        args = split_args(text[m.end():close])
        if len(args) < 2:
            continue
        label = c_string(args[0])
        dynamic = False
        if label is None:
            label, dynamic = resolve_label(text, m.start(), args[0])
            label = label or f"<runtime: {args[0]}>"
        items.append(dict(path="/".join(p.strip() for p in label.split("/")), label_expr=args[0],
                          shortcut_expr=args[1], dynamic=dynamic, submenu=False,
                          source=f"{path}:{line_of(text, m.start())}",
                          function=function_at(text, m.start())))
    return items


def removals(text):
    return [c_string(m.group(1)) for m in re.finditer(r"\bremoveMenuItem\s*\(\s*(\"[^\"]*\")\s*\)", text)]


def collect_menu():
    final = {}      # path -> item (FLTK add() replaces an item with the same path)
    replaced = []
    removed = []
    for cls, rel in SOURCES:
        text = strip_comments((REPO / rel).read_text(errors="replace"))
        for item in static_menu_items(text, cls, rel) + add_calls(text, cls, rel):
            if item["submenu"]:
                continue
            key = item["path"] if not item["dynamic"] else f'{item["path"]}@{item["source"]}'
            if key in final:
                replaced.append((final[key], item))
            final[key] = item
        for p in removals(text):
            if p and p in final:
                removed.append(final.pop(p))
    items = list(final.values())
    for it in items:
        it["shortcut"], it["parsed"] = parse_shortcut(it["shortcut_expr"])
        it["runtime"] = it["dynamic"] or it["function"] not in STARTUP_FUNCTIONS
    return items, replaced, removed


def handle_reached(texts):
    """{Class: bool} - is Class::handle() reached in pMarineViewer's event flow?"""
    reached = {}
    for chain in CLASS_CHAINS:
        for i, cls in enumerate(chain):
            ok = True
            for sub in chain[i + 1:]:
                body = texts.get(sub, "")
                if re.search(rf"\b{sub}::handle\s*\(", body) and \
                   not re.search(rf"\b{chain[chain.index(sub) - 1]}::handle\s*\(", body):
                    ok = False   # the override skips its direct parent
                    break
            reached[cls] = ok
    return reached


def collect_handler_keys():
    """Keys and mouse bindings handled directly in handle() methods."""
    found = []
    texts = {cls: strip_comments((REPO / rel).read_text(errors="replace")) for cls, rel in HANDLER_SOURCES}
    reached = handle_reached(texts)
    for cls, rel in HANDLER_SOURCES:
        text = texts[cls]
        for m in re.finditer(r"Fl::event_key\(\)\s*==\s*([\w']+)", text):
            fn = function_at(text, m.start())
            key = m.group(1)
            shown, _ = parse_shortcut(key)
            found.append(dict(kind="key", binding=shown, expr=key, function=fn,
                              reached=reached.get(fn.split("::")[0], True),
                              source=f"{rel}:{line_of(text, m.start())}"))
        for m in re.finditer(r"event\s*==\s*FL_MOUSEWHEEL\)\s*&&\s*\(Fl::event_state\(\)\s*==\s*(\w+)\)"
                             r"|event\s*==\s*FL_MOUSEWHEEL\)\s*\{", text):
            mod = dict(MODIFIERS).get(m.group(1) or "", "")
            found.append(dict(kind="mouse", binding=(mod + "+" if mod else "") + "Wheel",
                              expr=m.group(0), function=function_at(text, m.start()),
                              reached=reached.get(function_at(text, m.start()).split("::")[0], True),
                              source=f"{rel}:{line_of(text, m.start())}"))
    return found


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def build_report():
    items, replaced, removed = collect_menu()
    with_sc = sorted([i for i in items if i["shortcut"]], key=lambda i: i["path"].lower())
    static = [i for i in with_sc if not i["runtime"]]
    dynamic = [i for i in with_sc if i["runtime"]]
    by_key = {}
    for it in with_sc:
        by_key.setdefault(it["shortcut"], []).append(it["path"])
    conflicts = {k: v for k, v in sorted(by_key.items()) if len(v) > 1}
    return dict(
        summary=dict(
            menu_items=len(items),
            shortcuts_total=len(with_sc),
            shortcuts_static=len(static),
            shortcuts_runtime=len(dynamic),
            distinct_key_combos=len(by_key),
            # keys that act without Ctrl/Alt/Meta (Shift+letter is just a capital)
            plain_key_shortcuts=sum(1 for i in with_sc
                                    if not ({"Ctrl", "Alt", "Meta", "Cmd/Ctrl"} & set(i["shortcut"].split("+")[:-1]))),
            conflicting_key_combos=len(conflicts),
            unparsed=[i["shortcut_expr"] for i in with_sc if not i["parsed"]],
        ),
        shortcuts=[dict(shortcut=i["shortcut"], menu_path=i["path"], runtime=i["runtime"],
                        defined_in=i["function"], source=i["source"]) for i in with_sc],
        conflicts=conflicts,
        handler_bindings=collect_handler_keys(),
        replaced_by_later_add=[dict(path=a["path"], first=a["source"], then=b["source"]) for a, b in replaced],
        removed=[i["path"] for i in removed],
    )


def tsv_lines(report):
    return [f'{s["shortcut"]}\t{s["menu_path"]}' for s in report["shortcuts"]]


def to_markdown(report):
    s = report["summary"]
    out = ["# pMarineViewer keyboard shortcuts (from source)", "",
           f'- Menu items: {s["menu_items"]}',
           f'- **Shortcuts: {s["shortcuts_total"]}** ({s["shortcuts_static"]} always present, '
           f'{s["shortcuts_runtime"]} added at runtime)',
           f'- Distinct key combinations: {s["distinct_key_combos"]}',
           f'- Plain-key shortcuts (no Ctrl/Alt/Meta; Shift+key counts as plain): {s["plain_key_shortcuts"]}',
           f'- Key combinations bound to more than one item: {s["conflicting_key_combos"]}', ""]
    if s["unparsed"]:
        out += [f'- Unparsed shortcut expressions: {", ".join(s["unparsed"])}', ""]
    out += ["| # | Shortcut | Menu item | Defined in |", "|---|---|---|---|"]
    for n, it in enumerate(report["shortcuts"], 1):
        dyn = " *(runtime)*" if it["runtime"] else ""
        out.append(f'| {n} | `{it["shortcut"]}` | {it["menu_path"]}{dyn} | {it["defined_in"]} |')
    if report["conflicts"]:
        out += ["", "## Same key on several items", ""]
        for k, paths in report["conflicts"].items():
            out.append(f'- `{k}`: ' + "; ".join(paths))
    if report["handler_bindings"]:
        out += ["", "## Bindings outside the menu (handle() methods)", "",
                "| Binding | Function | Reached in pMarineViewer | Source |", "|---|---|---|---|"]
        for b in report["handler_bindings"]:
            r = "yes" if b["reached"] else "no (override skips it)"
            out.append(f'| `{b["binding"]}` | {b["function"]} | {r} | {b["source"]} |')
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--format", choices=["md", "json", "tsv"], default="md")
    ap.add_argument("-o", "--output", help="write to this file instead of stdout")
    ap.add_argument("--check", metavar="TSV", help="compare against a saved --format tsv dump")
    args = ap.parse_args()

    report = build_report()

    if args.check:
        old = [l for l in Path(args.check).read_text().splitlines() if l.strip()]
        new = tsv_lines(report)
        gone, added = sorted(set(old) - set(new)), sorted(set(new) - set(old))
        for l in gone:
            print(f"- {l}")
        for l in added:
            print(f"+ {l}")
        print(f"{len(gone)} removed, {len(added)} added ({len(new)} shortcuts now, {len(old)} in baseline)")
        return 1 if gone or added else 0

    if args.format == "json":
        text = json.dumps(report, indent=2) + "\n"
    elif args.format == "tsv":
        text = "\n".join(tsv_lines(report)) + "\n"
    else:
        text = to_markdown(report)
    if args.output:
        Path(args.output).write_text(text)
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
