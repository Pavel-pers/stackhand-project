# -*- coding: utf-8 -*-
"""Deterministic pure-Python canonical YAML serializer for v0.5 config.yaml files.

Zero external dependencies (works with stdlib Python 3.9+); output is verified
with strict PyYAML SafeLoader (duplicate-key rejecting) in stackhand.eval.package.
"""
import json
import re

_YAML_BOOL_OR_NULL = {
    "true", "false", "yes", "no", "on", "off", "y", "n", "null", "~",
    "True", "False", "Yes", "No", "On", "Off", "Y", "N", "Null",
    "TRUE", "FALSE", "YES", "NO", "ON", "OFF", "NULL",
}
_SAFE_PLAIN_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9_./+@-]+$")
_NUM_RE = re.compile(r"^[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$")
_ISO_OR_OCT_RE = re.compile(r"^(?:0[0-9]+|0x[0-9a-fA-F]+|0o[0-7]+|\d{4}-\d{2}-\d{2})")


def _format_scalar(val):
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return json.dumps(val, ensure_ascii=False)
    s = str(val)
    if not s:
        return '""'
    if (
        s in _YAML_BOOL_OR_NULL
        or _NUM_RE.match(s)
        or _ISO_OR_OCT_RE.match(s)
        or s[0] in ("-", "?", ":", ",", "[", "]", "{", "}", "#", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`", " ")
        or s[-1] == " "
        or "\n" in s
        or "\r" in s
        or "\t" in s
        or not _SAFE_PLAIN_RE.match(s)
    ):
        return json.dumps(s, ensure_ascii=False)
    return s


def _is_scalar(val):
    return val is None or isinstance(val, (bool, int, float, str))


def _is_compact_scalar_list(val):
    return isinstance(val, list) and all(_is_scalar(x) for x in val) and len(val) <= 8 and sum(len(str(x)) for x in val) <= 90


def _is_compact_inline_dict(val):
    return (
        isinstance(val, dict)
        and 0 < len(val) <= 3
        and all(_is_scalar(k) and _is_scalar(v) for k, v in val.items())
        and sum(len(str(k)) + len(str(v)) for k, v in val.items()) <= 110
    )


def _format_inline_dict(d):
    parts = ["%s: %s" % (_format_scalar(k), _format_scalar(v)) for k, v in d.items()]
    return "{" + ", ".join(parts) + "}"


def _emit_lines(val, indent=0):
    pad = " " * indent
    if isinstance(val, dict):
        if not val:
            return [pad + "{}"]
        lines = []
        for k, v in val.items():
            k_str = _format_scalar(k)
            if _is_scalar(v):
                lines.append("%s%s: %s" % (pad, k_str, _format_scalar(v)))
            elif isinstance(v, list):
                if not v:
                    lines.append("%s%s: []" % (pad, k_str))
                elif _is_compact_scalar_list(v):
                    lines.append("%s%s: [%s]" % (pad, k_str, ", ".join(_format_scalar(x) for x in v)))
                else:
                    lines.append("%s%s:" % (pad, k_str))
                    lines.extend(_emit_lines(v, indent + 2))
            elif isinstance(v, dict):
                if not v:
                    lines.append("%s%s: {}" % (pad, k_str))
                elif k in ("wait", "reply") and _is_compact_inline_dict(v):
                    lines.append("%s%s: %s" % (pad, k_str, _format_inline_dict(v)))
                else:
                    lines.append("%s%s:" % (pad, k_str))
                    lines.extend(_emit_lines(v, indent + 2))
            else:
                lines.append("%s%s: %s" % (pad, k_str, _format_scalar(v)))
        return lines
    if isinstance(val, list):
        if not val:
            return [pad + "[]"]
        lines = []
        for item in val:
            if _is_scalar(item):
                lines.append("%s- %s" % (pad, _format_scalar(item)))
            elif isinstance(item, dict) and item:
                sub = _emit_lines(item, indent + 2)
                first = sub[0][indent + 2 :]
                lines.append("%s- %s" % (pad, first))
                lines.extend(sub[1:])
            else:
                lines.append("%s-" % pad)
                lines.extend(_emit_lines(item, indent + 2))
        return lines
    return [pad + _format_scalar(val)]


def dump_yaml(data):
    """Serialize Python nested dict/list/scalar data to canonical UTF-8 YAML."""
    return "\n".join(_emit_lines(data, 0)) + "\n"
