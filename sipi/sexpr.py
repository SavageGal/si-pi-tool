"""Reader for the S-expression text format that KiCad files use."""

import re

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
_ESCAPE = re.compile(r"\\(.)", re.S)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


class ParseError(ValueError):
    pass


def parse(text):
    """Return the single top-level expression as nested lists of strings."""
    stack = [[]]
    pos = 0
    end = len(text.rstrip())
    while pos < end:
        match = _TOKEN.match(text, pos)
        if match is None:
            raise ParseError(f"unreadable text at character {pos}")
        pos = match.end()
        kind = match.lastindex
        if kind == 1:
            stack.append([])
        elif kind == 2:
            if len(stack) == 1:
                raise ParseError(f"unexpected ')' at character {pos}")
            done = stack.pop()
            stack[-1].append(done)
        elif kind == 3:
            value = match.group(3)
            if "\\" in value:
                value = _ESCAPE.sub(lambda m: _ESCAPES.get(m[1], m[1]), value)
            stack[-1].append(value)
        else:
            stack[-1].append(match.group(4))
    if len(stack) != 1:
        raise ParseError("the file ends before every '(' is closed")
    if len(stack[0]) != 1 or not isinstance(stack[0][0], list):
        raise ParseError("expected exactly one top-level expression")
    return stack[0][0]


def children(node, name):
    """All child lists of node whose first item is name."""
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def child(node, name):
    """The first child list called name, or None."""
    for c in node:
        if isinstance(c, list) and c and c[0] == name:
            return c
    return None


def value(node, name, default=None):
    """The first value of the child called name, or default."""
    found = child(node, name)
    if found is None or len(found) < 2:
        return default
    return found[1]
