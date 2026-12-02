"""Formatting-preserving Terraform edits by splicing text.

The parser is only used to locate byte spans (blocks, attributes, values).
Edits replace or insert raw text at those spans, so everything else in the
file - comments, spacing, odd indentation - stays byte-identical.
Every edit re-parses the result and is refused if the file would break.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

import hcl2
from lark import Token, Tree

BlockPath = tuple[str, ...]


class PatchError(Exception):
    pass


class BlockNotFound(PatchError):
    pass


def _parse(text: str) -> Tree:
    try:
        return hcl2.parses_to_tree(text)
    except Exception as e:
        raise PatchError(f"result would not parse: {str(e).splitlines()[0] if str(e) else e}") from None


@dataclass(frozen=True)
class _Block:
    node: Tree
    key: tuple[str, ...]  # identifier + labels

    @property
    def body(self) -> Tree:
        return next(c for c in self.node.children if isinstance(c, Tree) and c.data == "body")


class HclDocument:
    def __init__(self, text: str) -> None:
        self.text = text
        self._tree = _parse(text) if text.strip() else None

    # ---- reading -------------------------------------------------------

    def _label(self, node: Tree) -> str:
        raw = self.text[node.meta.start_pos : node.meta.end_pos]
        return raw[1:-1] if node.data == "string" else raw

    def _blocks_in(self, body: Tree) -> list[_Block]:
        out = []
        for child in body.children:
            if isinstance(child, Tree) and child.data == "block":
                key = tuple(
                    self._label(c) for c in child.children if isinstance(c, Tree) and c.data in ("identifier", "string")
                )
                out.append(_Block(child, key))
        return out

    def _root_body(self) -> Tree | None:
        if self._tree is None:
            return None
        return next(c for c in self._tree.children if isinstance(c, Tree) and c.data == "body")

    def _walk(self, path: BlockPath) -> tuple[list[_Block], BlockPath]:
        """Follow `path` as deep as it exists. Returns the chain found and the missing rest."""
        chain: list[_Block] = []
        body = self._root_body()
        rest = path
        while rest and body is not None:
            match = next((b for b in self._blocks_in(body) if rest[: len(b.key)] == b.key), None)
            if match is None:
                break
            chain.append(match)
            rest = rest[len(match.key) :]
            body = match.body
        return chain, rest

    def has_block(self, path: BlockPath) -> bool:
        _, rest = self._walk(path)
        return not rest

    # ---- text helpers --------------------------------------------------

    def _line_start(self, pos: int) -> int:
        return self.text.rfind("\n", 0, pos) + 1

    def _indent_at(self, pos: int) -> str:
        start = self._line_start(pos)
        return re.match(r"[ \t]*", self.text[start:]).group(0)

    def _child_indent(self, block: _Block) -> str:
        inner = [c for c in block.body.children if isinstance(c, Tree) and c.data in ("attribute", "block")]
        if inner:
            return self._indent_at(inner[0].meta.start_pos)
        return self._indent_at(block.node.meta.start_pos) + "  "

    def _closing_line_start(self, block: _Block) -> int:
        return self._line_start(block.node.meta.end_pos - 1)

    def _attributes(self, block: _Block) -> list[Tree]:
        return [c for c in block.body.children if isinstance(c, Tree) and c.data == "attribute"]

    def _last_group(self, block: _Block) -> list[Tree]:
        """The run of attributes ending at the last one (blank lines/blocks end a run)."""
        group: list[Tree] = []
        for child in block.body.children:
            if not isinstance(child, Tree):
                continue
            if child.data == "attribute":
                group.append(child)
            elif child.data == "block":
                group = [] if child.meta.start_pos < self._attributes(block)[-1].meta.start_pos else group
            elif child.data == "new_line_or_comment":
                gap = self.text[child.meta.start_pos : child.meta.end_pos]
                last = self._attributes(block)[-1]
                if gap.count("\n") > 1 and child.meta.start_pos < last.meta.start_pos:
                    group = []
        return group

    def _eq_padding(self, block: _Block, name: str) -> str:
        """Align `=` with the attribute group just above, if that group is aligned."""
        if not self._attributes(block):
            return " "
        cols = set()
        for attr in self._last_group(block):
            eq = next(c for c in attr.children if isinstance(c, Token) and c.type == "EQ")
            ident = attr.children[0]
            cols.add(eq.start_pos + len(eq) - len(eq.lstrip()) - ident.meta.start_pos)
        if len(cols) != 1:
            return " "
        width = cols.pop()
        return " " * (width - len(name)) if len(name) < width else " "

    def _insert_point(self, block: _Block) -> int:
        """After the last attribute's line (attributes come before nested blocks)."""
        attrs = self._attributes(block)
        if not attrs:
            return self._closing_line_start(block)
        return self.text.index("\n", attrs[-1].meta.end_pos) + 1

    def _splice(self, start: int, end: int, new: str) -> HclDocument:
        return HclDocument(self.text[:start] + new + self.text[end:])

    # ---- edits ---------------------------------------------------------

    def set_attribute(self, path: BlockPath, name: str, value: str) -> HclDocument:
        chain, rest = self._walk(path)
        if not chain:
            raise BlockNotFound(" ".join(path))
        block = chain[-1]

        if not rest:
            for child in block.body.children:
                if isinstance(child, Tree) and child.data == "attribute" and self._label(child.children[0]) == name:
                    value_node = child.children[-1]
                    return self._splice(value_node.meta.start_pos, value_node.meta.end_pos, value)
            indent = self._child_indent(block)
            line = f"{indent}{name}{self._eq_padding(block, name)}= {value}\n"
            at = self._insert_point(block)
            return self._splice(at, at, line)

        # create the missing nested blocks, innermost holding the attribute
        indent = self._child_indent(block)
        opening, closing = [], []
        for depth, ident in enumerate(rest):
            pad = indent + "  " * depth
            opening.append(f"{pad}{ident} {{\n")
            closing.insert(0, f"{pad}}}\n")
        attr = f"{indent}{'  ' * len(rest)}{name} = {value}\n"
        at = self._closing_line_start(block)
        return self._splice(at, at, "".join(opening) + attr + "".join(closing))

    # ---- object attributes (e.g. locals { x_env = { KEY = value } }) ------

    def _find_attr(self, path: BlockPath, attr: str) -> Tree:
        """The attribute node; for a one-word path (e.g. locals) every such block is searched."""
        candidates: list[_Block] = []
        if len(path) == 1 and self._root_body() is not None:
            candidates = [b for b in self._blocks_in(self._root_body()) if b.key == path]
        else:
            chain, rest = self._walk(path)
            if chain and not rest:
                candidates = [chain[-1]]
        for b in candidates:
            for child in b.body.children:
                if isinstance(child, Tree) and child.data == "attribute" and self._label(child.children[0]) == attr:
                    return child
        raise BlockNotFound(f"{' '.join(path)} {attr}")

    def replace_in_attribute(self, path: BlockPath, attr: str, pattern: str, repl: str) -> HclDocument:
        """Regex-replace the first match inside one attribute's value (e.g. a key inside jsonencode)."""
        value = self._find_attr(path, attr).children[-1]
        text = self.text[value.meta.start_pos : value.meta.end_pos]
        new, n = re.subn(pattern, repl, text, count=1)
        if n == 0:
            raise PatchError(f"{' '.join(path)} {attr}: nothing matches {pattern!r}")
        return self._splice(value.meta.start_pos, value.meta.end_pos, new)

    def _object(self, path: BlockPath, attr: str) -> Tree:
        value = self._find_attr(path, attr).children[-1]
        objects = [c for c in value.children if isinstance(c, Tree) and c.data == "object"]
        if not objects:
            raise PatchError(f"{attr} is not an object")
        return objects[0]

    def remove_attribute(self, path: BlockPath, attr: str) -> HclDocument:
        node = self._find_attr(path, attr)
        start = self._line_start(node.meta.start_pos)
        end = self.text.index("\n", node.meta.end_pos) + 1
        return self._splice(start, end, "")

    def _elems(self, obj: Tree) -> list[tuple[str, Tree]]:
        out = []
        for elem in obj.children:
            if isinstance(elem, Tree) and elem.data == "object_elem":
                key = elem.children[0]
                raw = self.text[key.meta.start_pos : key.meta.end_pos]
                out.append((raw.strip('"'), elem))
        return out

    def _object_aligned(self, path: BlockPath, attr: str) -> bool:
        cols = set()
        for _, elem in self._elems(self._object(path, attr)):
            k, v = elem.children[0], elem.children[-1]
            cols.add(k.meta.start_pos - self._line_start(k.meta.start_pos)
                     + (k.meta.end_pos - k.meta.start_pos) + self.text[k.meta.end_pos : v.meta.start_pos].index("="))
        return len(cols) <= 1

    def _align_object(self, path: BlockPath, attr: str) -> HclDocument:
        elems = self._elems(self._object(path, attr))
        if not elems:
            return self
        width = max(len(name) for name, _ in elems)
        text = self.text
        for name, elem in reversed(elems):
            k, v = elem.children[0], elem.children[-1]
            text = text[: k.meta.end_pos] + " " * (width - len(name) + 1) + "= " + text[v.meta.start_pos :]
        return HclDocument(text)

    def set_object_key(self, path: BlockPath, attr: str, key: str, value: str) -> HclDocument:
        """Add or replace a key. An aligned object stays aligned (as terraform fmt would)."""
        if self._object_aligned(path, attr):
            return self._set_object_key(path, attr, key, value)._align_object(path, attr)
        return self._set_object_key(path, attr, key, value)

    def _set_object_key(self, path: BlockPath, attr: str, key: str, value: str) -> HclDocument:
        obj = self._object(path, attr)
        elems = self._elems(obj)
        for name, elem in elems:
            if name == key:
                v = elem.children[-1]
                return self._splice(v.meta.start_pos, v.meta.end_pos, value)
        if not elems:  # `x = {}`: open it, one level deeper than the attribute
            indent = self._indent_at(obj.meta.start_pos)
            return self._splice(obj.meta.start_pos, obj.meta.end_pos,
                                f"{{\n{indent}  {key} = {value}\n{indent}}}")
        widths = set()
        for _, elem in elems:
            k, v = elem.children[0], elem.children[-1]
            gap = self.text[k.meta.end_pos : v.meta.start_pos]
            widths.add(k.meta.end_pos - k.meta.start_pos + gap.index("="))
        pad = " "
        if len(widths) == 1 and len(key) < (w := widths.pop()):
            pad = " " * (w - len(key))
        last = elems[-1][1]
        indent = self._indent_at(last.meta.start_pos)
        at = self.text.index("\n", last.meta.end_pos) + 1
        return self._splice(at, at, f"{indent}{key}{pad}= {value}\n")

    def remove_object_keys(self, path: BlockPath, attr: str, match: Callable[[str, str], bool]) -> HclDocument:
        """Remove the keys for which match(key, value_text) is true."""
        aligned = self._object_aligned(path, attr)
        out = self._remove_object_keys(path, attr, match)
        return out._align_object(path, attr) if aligned else out

    def remove_empty_blocks(self, key: tuple[str, ...]) -> HclDocument:
        """Remove top-level blocks with this key that have nothing inside."""
        root = self._root_body()
        if root is None:
            return self
        doc: HclDocument = self
        empty = [
            b.node for b in self._blocks_in(root)
            if b.key == key and not any(isinstance(c, Tree) and c.data in ("attribute", "block") for c in b.body.children)
        ]
        for node in sorted(empty, key=lambda n: n.meta.start_pos, reverse=True):
            doc = doc._remove_node(node)
        return doc

    def _remove_object_keys(self, path: BlockPath, attr: str, match: Callable[[str, str], bool]) -> HclDocument:
        obj = self._object(path, attr)
        text = self.text
        for name, elem in reversed(self._elems(obj)):
            v = elem.children[-1]
            if match(name, self.text[v.meta.start_pos : v.meta.end_pos]):
                start = self._line_start(elem.meta.start_pos)
                end = text.index("\n", elem.meta.end_pos) + 1
                text = text[:start] + text[end:]
        out = HclDocument(text)
        obj = out._object(path, attr)
        if not out._elems(obj):  # nothing left: `x = {}`, as Common Ground writes it
            out = out._splice(obj.meta.start_pos, obj.meta.end_pos, "{}")
        return out

    def append_block(self, block_text: str) -> HclDocument:
        if not self.text.strip():
            return HclDocument(block_text)
        base = self.text if self.text.endswith("\n") else self.text + "\n"
        sep = "" if base.endswith("\n\n") else "\n"
        return HclDocument(base + sep + block_text)

    def append_child_block(self, path: BlockPath, block_text: str) -> HclDocument:
        """Add a (possibly repeated) nested block as the last child of `path`."""
        chain, rest = self._walk(path)
        if not chain:
            raise BlockNotFound(" ".join(path))
        parent = chain[-1]
        indent = self._child_indent(parent)
        opening, closing = [], []
        for depth, ident in enumerate(rest):
            pad = indent + "  " * depth
            opening.append(f"{pad}{ident} {{\n")
            closing.insert(0, f"{pad}}}\n")
        inner = indent + "  " * len(rest)
        body = "".join(f"{inner}{line}\n" if line else "\n" for line in block_text.rstrip("\n").split("\n"))
        at = self._closing_line_start(parent)
        return self._splice(at, at, "".join(opening) + body + "".join(closing))

    def remove_child_blocks(self, path: BlockPath, ident: str, match: Callable[[str], bool]) -> HclDocument:
        """Remove the nested `ident` blocks of `path` whose text matches."""
        chain, rest = self._walk(path)
        if not chain or rest:
            raise BlockNotFound(" ".join(path))
        doc: HclDocument = self
        targets = [
            b.node for b in self._blocks_in(chain[-1].body)
            if b.key == (ident,) and match(self.text[b.node.meta.start_pos : b.node.meta.end_pos])
        ]
        for node in sorted(targets, key=lambda n: n.meta.start_pos, reverse=True):
            doc = doc._remove_node(node)
        return doc

    def remove_block(self, path: BlockPath) -> HclDocument:
        chain, rest = self._walk(path)
        if not chain or rest:
            raise BlockNotFound(" ".join(path))
        return self._remove_node(chain[-1].node)

    def _remove_node(self, node: Tree) -> HclDocument:
        start = self._line_start(node.meta.start_pos)
        # take comment lines directly attached above (no blank line between)
        while start > 0:
            prev_start = self._line_start(start - 1)
            prev = self.text[prev_start : start - 1].strip()
            if prev.startswith(("#", "//")):
                start = prev_start
            else:
                break
        end = node.meta.end_pos
        if self.text[end : end + 1] == "\n":
            end += 1
        before, after = self.text[:start], self.text[end:]
        if after.startswith("\n") and (before.endswith("\n\n") or before == ""):
            after = after[1:]
        elif after == "" and before.endswith("\n\n"):
            before = before[:-1]
        return HclDocument(before + after)
