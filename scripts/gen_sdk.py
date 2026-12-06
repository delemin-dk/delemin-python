"""Generate src/delemin/_models.py and src/delemin/_operations.py from deleminAPI's OpenAPI document.

_models.py   – a TypedDict for every response (and the objects inside it), total=False: the API may leave out fields.
_operations.py – the operation table (method, path, path/query parameters, body) and one typed method per operation
                 for the sync and the async client.

Usage: python scripts/gen_sdk.py [url-or-file]   (default: https://delemin.com/api/v1/openapi.json)
"""

from __future__ import annotations

import json
import keyword
import pprint
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "delemin"
METHODS = ("get", "post", "put", "patch", "delete")


def load(src: str) -> dict:
    if re.match(r"https?://", src):
        req = urllib.request.Request(src, headers={"User-Agent": "delemin-python-generator"})
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 – fixed https URL
            return json.load(r)
    return json.loads(Path(src).read_text("utf-8"))


def camel(name: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", name)
    out = "".join(p[:1].upper() + p[1:] for p in parts if p)
    return out if out and not out[0].isdigit() else f"T{out}"


def py_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return f"{n}_" if keyword.iskeyword(n) or n[:1].isdigit() else n


class Models:
    def __init__(self, doc: dict):
        self.schemas = doc.get("components", {}).get("schemas", {})
        self.defs: dict[str, str] = {}
        self.order: list[str] = []
        self.done: set[str] = set()

    def type_of(self, s: dict | bool | None, hint: str) -> str:
        if not isinstance(s, dict):
            return "Any"
        if "$ref" in s:
            ref = s["$ref"].rsplit("/", 1)[-1]
            return self.named(ref)
        for key in ("oneOf", "anyOf"):
            if key in s:
                opts = {self.type_of(x, hint) for x in s[key]}
                return opts.pop() if len(opts) == 1 else "Any"
        t = s.get("type")
        nullable = False
        if isinstance(t, list):
            nullable = "null" in t
            rest = [x for x in t if x != "null"]
            t = rest[0] if len(rest) == 1 else None
        if t == "string":
            out = "str"
        elif t == "integer":
            out = "int"
        elif t == "number":
            out = "float"
        elif t == "boolean":
            out = "bool"
        elif t == "array":
            out = f"List[{self.type_of(s.get('items'), hint + 'Item')}]"
        elif t == "object" or "properties" in s:
            out = self.obj(s, hint) if s.get("properties") else "Dict[str, Any]"
        else:
            out = "Any"
        return f"Optional[{out}]" if nullable and out != "Any" else out

    def named(self, ref: str) -> str:
        name = camel(ref)
        if name not in self.done:
            self.done.add(name)
            s = self.schemas.get(ref, {})
            if s.get("properties"):
                self.obj(s, name, fixed=True)
            else:
                self.defs[name] = f"{name} = {self.type_of(s, name + 'Value')}"
                self.order.append(name)
        return name

    def obj(self, s: dict, name: str, fixed: bool = False) -> str:
        if not fixed:
            base, i = name, 2
            while name in self.defs or (name in self.done and not fixed):
                name, i = f"{base}{i}", i + 1
            self.done.add(name)
        fields = []
        for key, sub in s["properties"].items():
            desc = ((sub.get("description") or "").strip().splitlines() or [""])[0][:110] if isinstance(sub, dict) else ""
            fields.append((key, self.type_of(sub, name + camel(key)), desc))
        body = "\n".join(f"        {json.dumps(k)}: {t},{('  # ' + d) if d else ''}" for k, t, d in fields)
        self.defs[name] = f'{name} = TypedDict(\n    "{name}",\n    {{\n{body}\n    }},\n    total=False,\n)'
        self.order.append(name)
        return name

    def render(self) -> str:
        return "\n\n".join(self.defs[n] for n in self.order)


def response_schema(op: dict) -> dict | None:
    for code in ("200", "201", "202"):
        c = op.get("responses", {}).get(code, {}).get("content", {}).get("application/json")
        if c and c.get("schema"):
            return c["schema"]
    return None


def main() -> None:
    doc = load(sys.argv[1] if len(sys.argv) > 1 else "https://delemin.com/api/v1/openapi.json")
    models = Models(doc)
    table: dict[str, dict] = {}
    methods: list[tuple[str, str, list, list, str, str]] = []
    for path, item in doc["paths"].items():
        for m in METHODS:
            op = item.get(m)
            if not isinstance(op, dict) or "operationId" not in op:
                continue
            oid = op["operationId"]
            params = [*item.get("parameters", []), *op.get("parameters", [])]
            path_p = [p for p in params if p["in"] == "path"]
            query_p = [p for p in params if p["in"] == "query"]
            body_s = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            body_req = set(body_s.get("required", [])) if body_s else set()
            body_p = [{"name": k, "schema": v, "required": k in body_req} for k, v in (body_s or {}).get("properties", {}).items()]
            rs = response_schema(op)
            rtype = models.type_of(rs, camel(oid) + "Response") if rs else "Any"
            table[oid] = {
                "method": m.upper(), "path": path,
                "path_params": [p["name"] for p in path_p],
                "query_params": [p["name"] for p in query_p],
                "body": body_s is not None,
            }
            summary = (op.get("summary") or oid).strip()
            methods.append((oid, summary, path_p, [*query_p, *body_p], rtype, f"{m.upper()} {path}"))

    version = doc.get("info", {}).get("version", "")
    header = f"# Generated by scripts/gen_sdk.py from deleminAPI {version} – do not edit by hand.\n"
    (PKG / "_models.py").write_text(
        header + '"""Response types of deleminAPI (TypedDict, total=False)."""\n\n'
        "from __future__ import annotations\n\nfrom typing import Any, Dict, List, Optional\n\n"
        "from typing_extensions import TypedDict\n\n\n" + models.render() + "\n", "utf-8")

    names_used = sorted({n for _, _, _, _, r, _ in methods for n in re.findall(r"[A-Z][A-Za-z0-9]+", r)} - {"Any", "List", "Dict", "Optional"})
    lines = [header, '"""The operation table and one typed method per operation."""\n', "from __future__ import annotations\n",
             "from typing import TYPE_CHECKING, Any, Dict, List, Optional\n",
             "if TYPE_CHECKING:", f"    from ._models import {', '.join(names_used)}\n",
             f"API_VERSION = {json.dumps(version)}\n",
             f"OPERATIONS: Dict[str, Dict[str, Any]] = {pprint.pformat(dict(sorted(table.items())), sort_dicts=False, width=120)}\n",
             "# Python keywords used as parameter names: the method takes `from_`, the API gets `from`.",
             "RENAMED = {\"from_\": \"from\"}\n"]

    def sig(path_p: list, rest: list) -> tuple[str, str]:
        args, call = [], []
        for p in path_p:
            n = py_name(p["name"])
            args.append(f"{n}: str")
            call.append(f"{json.dumps(p['name'])}: {n}")
        kw = []
        for p in rest:
            n = py_name(p["name"])
            t = models.type_of(p.get("schema"), "Param")
            if t.startswith("Optional[") or set(re.findall(r"[A-Z][A-Za-z0-9]+", t)) - {"List", "Dict", "Any"}:
                t = "Any"
            if p.get("required"):
                args.append(f"{n}: {t}")
            else:
                kw.append(f"{n}: Optional[{t}] = None" if t != "Any" else f"{n}: Any = None")
            call.append(f"{json.dumps(p['name'])}: {n}")
        a = ", ".join(["self", *args, *(["*", *kw] if kw else [])])
        return a, "{" + ", ".join(call) + "}"

    for cls, prefix, aw in (("_SyncOperations", "def", ""), ("_AsyncOperations", "async def", "await ")):
        lines.append(f"\nclass {cls}:")
        lines.append(f"    {prefix} _call_op(self, operation: str, params: Dict[str, Any]) -> Any:  # pragma: no cover - the client's\n"
                     f"        raise NotImplementedError\n")
        for oid, summary, path_p, rest, rtype, route in sorted(methods):
            a, call = sig(path_p, rest)
            rt = rtype
            lines.append(f"    {prefix} {py_name(oid)}({a}) -> {rt}:")
            lines.append(f'        """{summary.replace(chr(34) * 3, "")} – {route}."""')
            lines.append(f"        return {aw}self._call_op({json.dumps(oid)}, {call})\n")
    (PKG / "_operations.py").write_text("\n".join(lines), "utf-8")
    print(f"{len(table)} operations, {len(models.order)} types")


if __name__ == "__main__":
    main()
