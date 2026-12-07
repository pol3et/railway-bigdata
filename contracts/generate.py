"""Deterministic bindings from the canonical JSON schemas; no service implementation.

Run with Python 3.12. --check is read-only and fails on any missing/stale output.
JSON Schema remains authoritative for constraints not expressible as static types.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://railway.invalid/contracts/"


def pascal(value):
    return "".join(word[:1].upper() + word[1:] for word in re.split(r"[^A-Za-z0-9]+", value) if word)


def canonical_inputs():
    paths = list((ROOT / "contracts").rglob("*.json"))
    paths.append(ROOT / "config/catalogue/geographies.json")
    paths += list((ROOT / "config/rules").glob("*.yaml"))
    paths += list((ROOT / "config/rules").glob("*.json"))
    paths.extend(ROOT / 'config/catalogue' / name for name in ('territories.json', 'geo-sets.json'))
    paths += list((ROOT / "tests/fixtures/contracts").rglob("*"))
    return sorted(
        p for p in paths if p.is_file()
        and p.name != "digest.json" and "generated" not in p.parts
        and "__pycache__" not in p.parts
    )


def digest_manifest(overrides=None):
    files = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in canonical_inputs()}
    files.update({p: hashlib.sha256(content.encode()).hexdigest() for p, content in (overrides or {}).items()})
    files = dict(sorted(files.items()))
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"algorithm": "sha256", "contract_digest": digest, "files": files}


class Generator:
    def __init__(self, overrides=None):
        self.schemas = {}
        self.names = {}
        self.nodes = {}
        overrides = overrides or {}
        paths = set((ROOT / "contracts").rglob("*.schema.json")) | {ROOT / p for p in overrides}
        for path in sorted(paths):
            relative = path.relative_to(ROOT).as_posix()
            schema = json.loads(overrides[relative] if relative in overrides else path.read_text(encoding="utf-8"))
            self.schemas[schema["$id"]] = schema
            self.register(schema["title"], schema, schema["$id"])
            prefix = pascal(path.name.removesuffix(".schema.json"))
            for key, value in schema.get("$defs", {}).items():
                self.register(prefix + pascal(key), value, schema["$id"] + "#/$defs/" + key)

    def register(self, name, node, uri=None):
        def shape(value):
            return {k: v for k, v in value.items() if k not in {"$id", "$schema", "$defs", "title", "description"}}
        if name in self.nodes and shape(self.nodes[name]) != shape(node):
            raise ValueError(f"Generated name collision: {name}")
        self.nodes[name] = node
        if uri:
            self.names[uri] = name
        return name

    def type_expr(self, node, name, language, nested=True):
        if "$ref" in node:
            target = self.names[node["$ref"]]
            return repr(target) if language == "python" else target
        if "const" in node or "enum" in node:
            values = [node["const"]] if "const" in node else node["enum"]
            if language == "python":
                return "Literal[" + ", ".join(repr(v) for v in values) + "]"
            return " | ".join(json.dumps(v) for v in values)
        variants = node.get("oneOf") or node.get("anyOf")
        if isinstance(node.get('type'), list):
            variants = [{**node, 'type': kind} for kind in node['type']]
        # An object with oneOf constraints is still its declared object type.
        if variants and "properties" not in node:
            rendered = [self.type_expr(v, name + f"Variant{i + 1}", language) for i, v in enumerate(variants)]
            return ("Union[" + ", ".join(rendered) + "]") if language == "python" else "(" + " | ".join(rendered) + ")"
        kind = node.get("type")
        if kind == "object":
            if node.get("x-map"):
                value = self.type_expr(node["additionalProperties"], name + "Value", language)
                return f"dict[str, {value}]" if language == "python" else f"{{ [key: string]: {value} }}"
            if nested:
                self.register(name, node)
                return repr(name) if language == "python" else name
            if language == "web" and not node.get("properties"):
                # TypeScript's {} accepts every non-null value, including
                # arbitrary objects. A closed empty schema permits no keys.
                return f"export type {name} = {{ [key: string]: never }};"
            fields = []
            for key, value in node.get("properties", {}).items():
                typ = self.type_expr(value, name + pascal(key), language)
                optional = key not in node.get("required", [])
                if language == "python":
                    fields.append(f"    {key!r}: " + (f"NotRequired[{typ}]" if optional else typ) + ",")
                else:
                    fields.append(f"  {json.dumps(key)}{'?' if optional else ''}: {typ};")
            if language == "python":
                return f'{name} = TypedDict("{name}", {{\n' + "\n".join(fields) + "\n})"
            return f"export type {name} = {{\n" + "\n".join(fields) + "\n};"
        if kind == "array":
            item = self.type_expr(node["items"], name + "Item", language)
            return f"list[{item}]" if language == "python" else f"Array<{item}>"
        scalars = {"string": ("str", "string"), "integer": ("int", "number"), "number": ("float", "number"), "boolean": ("bool", "boolean"), "null": ("type(None)", "null")}
        if kind in scalars:
            return scalars[kind][language == "web"]
        raise ValueError(f"Unsupported schema node at {name}: {node}")

    def render(self, language, digest):
        emitted = {}
        while remaining := sorted(self.nodes.keys() - emitted.keys()):
            for name in remaining:
                node = self.nodes[name]
                expression = self.type_expr(node, name, language, nested=False)
                if (node.get("type") == "object" and not node.get("x-map") and "$ref" not in node
                        and ("properties" in node or not (node.get("oneOf") or node.get("anyOf")))):
                    emitted[name] = expression
                elif language == "python":
                    # Union supports forward references, including a single named alias.
                    if expression.startswith(("'", '"')):
                        expression = f"Union[{expression}]"
                    emitted[name] = f"{name}: TypeAlias = {expression}"
                else:
                    emitted[name] = f"export type {name} = {expression};"
        header = f"Generated by contracts/generate.py; DO NOT EDIT. Contract SHA256 {digest}"
        if language == "python":
            preamble = f'"""{header}"""\nfrom typing import Literal, NotRequired, TypeAlias, TypedDict, Union\n\n'
        else:
            preamble = f"// {header}\n\n"
        return preamble + "\n\n".join(emitted[name] for name in sorted(emitted)) + "\n"


def python_ports(generator, digest):
    lines = [f'"""Generated port declarations. Contract SHA256 {digest}; DO NOT EDIT."""',
             "from typing import BinaryIO, Protocol", "from . import generated as wire", ""]
    metadata = json.loads((ROOT / "contracts/ports.json").read_text(encoding="utf-8"))
    types = generator.names
    for port in metadata["ports"]:
        request = types[BASE + "schema/internal-ports.schema.json#/$defs/" + port["request"]]
        response = port["response"]
        if response and response not in {"StoredArtifact", "DocModel", "DocModelParseResult"}:
            response = types[BASE + "schema/internal-ports.schema.json#/$defs/" + response]
        if port["stream_output"]:
            result = "BinaryIO"
        else:
            result = "wire." + response
        stream = "stream: BinaryIO, " if port["stream_input"] else ""
        lines.extend([f'class {pascal(port["name"])}Port(Protocol):',
                      f'    def __call__(self, {stream}request: wire.{request}) -> {result}: ...', ""])
    return "\n".join(lines)


def web_module(digest):
    return f'''// Generated by contracts/generate.py; DO NOT EDIT. Contract SHA256 {digest}
import type {{ ViewIR, ViewRenderTables, CellView, ViewPixelSize, ViewGridSize,
  ViewThemeTokens, SelectionMarkKey, Selection, SelectionKind,
  ViewAccessibleTable, ViewModuleMetadata }} from "./contracts";

export type ViewRendererProps = {{
  ir: ViewIR;
  tables: ViewRenderTables;
  cells: CellView[];
  size: ViewPixelSize;
  tokens: ViewThemeTokens;
  highlight: SelectionMarkKey[];
  onSelect: (selection: Selection) => void;
  onOpenMark: (mark: SelectionMarkKey) => void;
}};

// Component result is generic so the contract has no React runtime dependency.
// React consumers instantiate ViewModule<React.ReactNode>.
export type ViewModule<ComponentResult = unknown> = ViewModuleMetadata & {{
  Renderer: (props: ViewRendererProps) => ComponentResult;
  Skeleton: (props: {{ size: ViewGridSize }}) => ComponentResult;
  describe: (tables: ViewRenderTables) => {{ summary: string; table: ViewAccessibleTable }};
  emits: SelectionKind[];
}};
'''


def display_labels(language):
    """One reviewed source per vocabulary; ship static tables with both runtimes."""
    units = json.loads((ROOT / "contracts/display-labels.json").read_text(encoding="utf-8"))["units"]
    geographies = json.loads((ROOT / "config/catalogue/geographies.json").read_text(encoding="utf-8"))["geographies"]
    places = {geo["code"]: geo["names"]["en"][0] for geo in geographies}
    tables = {"UNIT_LABELS": units, "GEO_LABELS": places}
    header = "Generated by contracts/generate.py; DO NOT EDIT."
    if language == "python":
        return f'"""{header}"""\n\n' + "\n\n".join(
            f"{name} = " + json.dumps(table, ensure_ascii=False, indent=4, sort_keys=True)
            for name, table in tables.items()) + "\n"
    return f"// {header}\n\n" + "\n\n".join(
        f"export const {name}: Readonly<Record<string, string>> = "
        + json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True) + ";"
        for name, table in tables.items()) + "\n"


def outputs(target="all"):
    sys.path.insert(0, str(ROOT / 'src'))
    from railway_engine.ask.wire import generated_tools
    projected = generated_tools(ROOT)
    # New answer capabilities are optional for saved-event compatibility.
    # Derive their client projection here, so the canonical shared schemas and
    # the camel-case chip-action transport cannot drift independently.
    answer = json.loads((ROOT / 'contracts/schema/answer.schema.json').read_text(encoding="utf-8"))
    client_path = 'contracts/schema/stream-client.schema.json'
    client = json.loads((ROOT / client_path).read_text(encoding="utf-8"))
    def camel(key):
        return re.sub(r'_([a-z])', lambda match: match[1].upper(), key)
    def projection(node):
        if isinstance(node, list): return [projection(x) for x in node]
        if not isinstance(node, dict): return node
        if node.get('$ref') == BASE+'schema/statistics-gap-offer.schema.json':
            shared = json.loads((ROOT / 'contracts/schema/statistics-gap-offer.schema.json').read_text(encoding="utf-8"))
            return projection({k:v for k,v in shared.items() if k not in ('$id','$schema','$defs','title')})
        result = {k:projection(v) for k,v in node.items()}
        if 'properties' in node: result['properties'] = {camel(k):projection(v) for k,v in node['properties'].items()}
        for key in ('required', 'x-optional'):
            if key in node: result[key] = [camel(k) for k in node[key]]
        if node.get('$ref', '').startswith(BASE+'schema/stream.schema.json#'):
            result['$ref'] = node['$ref'].replace('stream.schema.json#', 'stream-client.schema.json#')
        return result
    stream = json.loads((ROOT / 'contracts/schema/stream.schema.json').read_text(encoding="utf-8"))
    client['$defs']['Run'] = projection(stream['$defs']['Run'])
    client['$defs']['AskQuestion'] = projection(stream['$defs']['AskQuestion'])
    for key in ('summary','gap_offers','linked_view','unheld_measure'):
        if key in answer['properties']:
            client['$defs']['Answer']['properties'][camel(key)] = projection(answer['properties'][key])
            optional = client['$defs']['Answer'].setdefault('x-optional', [])
            if camel(key) not in optional: optional.append(camel(key))
    projected[client_path] = json.dumps(client, indent=2, ensure_ascii=False)+'\n'
    manifest = digest_manifest(projected)
    digest = manifest["contract_digest"]
    generator = Generator(projected)
    result = dict(projected)
    if target in {"python", "all"}:
        result["src/railway_engine/contracts/display_labels.py"] = display_labels("python")
        result["src/railway_engine/contracts/generated.py"] = generator.render("python", digest)
        result["src/railway_engine/contracts/ports.py"] = python_ports(generator, digest)
        result["src/railway_engine/contracts/__init__.py"] = '"""Generated contract imports; run contracts/generate.py to refresh."""\nfrom .generated import *  # noqa: F401,F403\n'
    if target in {"web", "all"}:
        result["web/src/generated/display-labels.ts"] = display_labels("web")
        result["web/src/generated/contracts.ts"] = generator.render("web", digest)
        result["web/src/generated/view-module.ts"] = web_module(digest)
    result["contracts/digest.json"] = json.dumps(manifest, indent=2) + "\n"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--target", choices=["all", "python", "web"], default="all")
    args = parser.parse_args()
    stale = []
    for relative, content in outputs(args.target).items():
        path = ROOT / relative
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                stale.append(relative)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    if stale:
        print("Stale generated contracts: " + ", ".join(stale), file=sys.stderr)
        return 1
    print(f"bindings {args.target}: {'checked' if args.check else 'generated'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
