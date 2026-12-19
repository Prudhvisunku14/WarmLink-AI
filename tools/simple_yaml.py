"""A small YAML reader for the infrastructure templates in infra/aws/, so they can be checked without installing PyYAML.

It reads ONLY the subset those templates are written in, and refuses everything else with a line number, so a template can never be half-understood:

  * block mappings and block sequences (spaces only, consistent indentation), `- key: value` sequence items that open a mapping
  * scalars: plain, 'single quoted', "double quoted", integers, true/false, null/~
  * flow collections that are empty ([] or {}) or one-line lists/maps of scalars ([a, b], {k: v})
  * block scalars: literal (`|`, `|-`) for embedded JSON (the dashboard body), folded (`>`, `>-`) for descriptions
  * `#` comments on their own line or after a space
  * NO anchors, aliases, tags (the `!Ref` short forms are not used: the templates use the long forms `Ref:` and `Fn::Sub:`), multi-document files or merge keys

It is a checking aid, not a general parser, and it is NOT cfn-lint: it cannot tell you a property name is wrong for a resource type.
"""

import re

_INT = re.compile(r"^-?\d+$")


class YamlError(ValueError):
    pass


def _scalar(text, n):
    text = text.strip()
    if text == "":
        return None
    if text[0] in "'\"":
        q = text[0]
        end = text.rfind(q)
        if end == 0 or text[end + 1:].strip() not in ("", ) and not text[end + 1:].strip().startswith("#"):
            raise YamlError(f"line {n}: bad quoted string")
        body = text[1:end]
        if q == "'":
            return body.replace("''", "'")
        return body.replace('\\"', '"').replace("\\\\", "\\").replace("\\n", "\n").replace("\\t", "\t")
    text = re.sub(r"\s+#.*$", "", text)
    if text[0] in "!&*":
        raise YamlError(f"line {n}: tags, anchors and aliases are not supported")
    if (text[0] == "[" and text[-1] != "]") or (text[0] == "{" and text[-1] != "}"):
        raise YamlError(f"line {n}: unbalanced flow collection (multi-line flow collections are not supported)")
    if text in ("[]", "{}"):
        return [] if text == "[]" else {}
    if text[0] == "[" and text[-1] == "]":
        return [_scalar(x, n) for x in _split_flow(text[1:-1], n)] if text[1:-1].strip() else []
    if text[0] == "{" and text[-1] == "}":
        out = {}
        for part in _split_flow(text[1:-1], n):
            m = re.match(r"^\s*((?:'[^']*')|(?:\"[^\"]*\")|.*?)\s*:(?:\s+(.*))?$", part, re.S)
            if not m:
                raise YamlError(f"line {n}: bad flow mapping")
            out[str(_scalar(m.group(1), n))] = _scalar(m.group(2) or "", n)
        return out
    if text in ("true", "True"):
        return True
    if text in ("false", "False"):
        return False
    if text in ("null", "~"):
        return None
    if _INT.match(text):
        return int(text)
    return text


def _split_flow(text, n):
    parts, depth, cur, quote = [], 0, "", ""
    for ch in text:
        if quote:
            cur += ch
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote, cur = ch, cur + ch
        elif ch in "[{":
            depth, cur = depth + 1, cur + ch
        elif ch in "]}":
            depth, cur = depth - 1, cur + ch
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if depth or quote:
        raise YamlError(f"line {n}: unbalanced flow collection")
    parts.append(cur)
    return [p for p in parts if p.strip()]


def _lines(text):
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise YamlError(f"line {n}: tabs are not allowed for indentation")
        stripped = raw.strip()
        if stripped.startswith("#") or stripped == "":
            out.append((n, None, raw))
            continue
        out.append((n, len(raw) - len(raw.lstrip(" ")), raw))
    return out


def loads(text):
    lines = _lines(text)
    pos = [0]

    def skip():
        while pos[0] < len(lines) and lines[pos[0]][1] is None:
            pos[0] += 1

    def block_scalar(indent, n, style):
        parts, base = [], None
        while pos[0] < len(lines):
            ln, ind, raw = lines[pos[0]]
            if ind is None:
                parts.append("")
                pos[0] += 1
                continue
            if ind <= indent:
                break
            base = ind if base is None else base
            parts.append(raw[base:] if ind >= base else raw.strip())
            pos[0] += 1
        while parts and parts[-1] == "":
            parts.pop()
        return "\n".join(parts) + ("" if style.endswith("-") else "\n")

    def value_after(key_indent, rest, n):
        """The value of `key: rest` at `key_indent`."""
        rest = rest.strip()
        if rest.startswith("|") or rest.startswith(">"):
            text = block_scalar(key_indent, n, rest)
            if rest.startswith(">"):        # folded: single line breaks become spaces, blank lines stay breaks
                text = re.sub(r"(?<!\n)\n(?!\n)", " ", text.rstrip("\n")) + ("" if rest.endswith("-") else "\n")
            return text
        if rest == "" or rest.startswith("#"):
            skip()
            if pos[0] < len(lines) and lines[pos[0]][1] is not None:
                ind = lines[pos[0]][1]
                is_seq = lines[pos[0]][2].lstrip().startswith("- ") or lines[pos[0]][2].strip() == "-"
                if ind > key_indent or (is_seq and ind == key_indent):
                    return node(ind)
            return None
        return _scalar(rest, n)

    def node(indent):
        skip()
        n, ind, raw = lines[pos[0]]
        if raw.lstrip().startswith("- ") or raw.strip() == "-":
            return sequence(ind)
        return mapping(ind)

    def sequence(indent):
        out = []
        while True:
            skip()
            if pos[0] >= len(lines):
                break
            n, ind, raw = lines[pos[0]]
            if ind != indent or not (raw.lstrip().startswith("- ") or raw.strip() == "-"):
                if ind > indent:
                    raise YamlError(f"line {n}: unexpected indentation")
                break
            body = raw.lstrip()[1:]
            inner = indent + 1 + (len(body) - len(body.lstrip(" ")))
            body = body.strip()
            if body == "":
                pos[0] += 1
                out.append(value_after(indent, "", n))
            elif re.match(r"^[^\s'\"\[{][^\n]*?:(\s|$)", body) or re.match(r"^(['\"]).*\1\s*:(\s|$)", body):
                # a mapping that starts on the dash line: re-read this line as a mapping line at column `inner`
                lines[pos[0]] = (n, inner, " " * inner + body)
                out.append(mapping(inner))
            else:
                pos[0] += 1
                out.append(_scalar(body, n))
        return out

    def mapping(indent):
        out = {}
        while True:
            skip()
            if pos[0] >= len(lines):
                break
            n, ind, raw = lines[pos[0]]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(f"line {n}: unexpected indentation")
            body = raw.strip()
            if body.startswith("- "):
                break
            m = re.match(r"^((?:'[^']*')|(?:\"[^\"]*\")|[^\s:'\"#][^\n]*?)\s*:(?:\s+(.*))?$", body)
            if not m:
                raise YamlError(f"line {n}: expected 'key: value'")
            key = _scalar(m.group(1), n)
            key = str(key) if not isinstance(key, str) else key
            if key in out:
                raise YamlError(f"line {n}: duplicate key {key}")
            pos[0] += 1
            out[key] = value_after(indent, m.group(2) or "", n)
        return out

    skip()
    if pos[0] >= len(lines):
        return None
    result = node(lines[pos[0]][1])
    skip()
    if pos[0] < len(lines):
        raise YamlError(f"line {lines[pos[0]][0]}: unexpected content")
    return result


def load(path):
    with open(path, encoding="utf-8") as fh:
        return loads(fh.read())
