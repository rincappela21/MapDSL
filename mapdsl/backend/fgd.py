#!/usr/bin/env python3
"""FGD (Forge Game Data) parsing — ROADMAP.md Phase 4.1.

Hammer describes every entity class in `.fgd` files: its keyvalues, its
spawnflag names and bit values, and its I/O signatures.  Until now the compiler
carried a hardcoded spawnflag table (`Parser.SPAWNFLAG_BITS`) and validated
nothing about entity classes, so `spawnflags = Sta rtsOpen` resolved to 0 with a
warning and a typo in `targetname` was indistinguishable from a custom keyvalue.

This module parses the subset of the FGD grammar that carries that information:

    @BaseClass = Targetname [ targetname(target_source) : "Name" ]
    @PointClass base(Targetname) size(-8 -8 -8, 8 8 8)
        = info_target : "Generic entity" [
        spawnflags(flags) =
        [
            1 : "Flag one" : 0
        ]
        customkey(string) : "Custom" : "" : "Description"
        input Kill(void) : "Remove me"
        output OnDeath(void) : "Fired on death"
        ]

Design rules
------------
* **Tolerant by default.** Real `base.fgd` files contain helpers this parser
  does not model (`iconsprite`, `studio`, `choice`, `tag`, `radius`, ...).
  Unknown constructs are skipped, never fatal: a partial FGD is still far more
  useful than the hardcoded table it replaces.  A malformed file raises
  `FGDParseError` with a line number, because silently accepting a broken FGD
  would mean the validation quietly stops working.
* **Inheritance is resolved lazily** (`FGD.resolve(name)` merges base classes),
  so declaration order in the file does not matter.
* **Bit values come from the list position**: the n-th spawnflag entry is bit
  `1 << (n-1)`.  That is how Hammer interprets `spawnflags(flags) = [ ... ]`,
  and it is why the list's ORDER is significant (unlike the key list).

Usage::

    from mapdsl.backend.fgd import load_fgd
    fgd = load_fgd("base.fgd")
    fgd.spawnflag_bits("func_door")      # {"startsopen": 1, ...}
    fgd.is_known("func_door")            # True
    fgd.keyvalues("func_door")           # {"spawnflags", "speed", ...}
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class FGDParseError(ValueError):
    """Raised when an FGD file cannot be parsed at all."""


# Declarations that introduce a class.  `@BaseClass` is abstract (usable as a
# base, never spawned); the rest are concrete entity classes.
CLASS_KEYWORDS = {
    "@PointClass", "@SolidClass", "@NPCClass", "@KeyFrameClass",
    "@MoveClass", "@FilterClass", "@BaseClass", "@PathClass",
}
ABSTRACT_KEYWORDS = {"@BaseClass"}


@dataclass
class FGDFlag:
    """One entry of a `spawnflags(flags) = [ ... ]` list."""

    name: str
    description: str = ""
    default: bool = False
    bit: int = 0

    def __post_init__(self) -> None:
        # Hammer's display convention: "Starts Open" is referenced in MapDSL as
        # StartsOpen / starts_open / "Starts Open" (spaces and case ignored).
        self.key = normalize_flag_name(self.name)


@dataclass
class FGDClass:
    name: str
    keyword: str = "@PointClass"
    description: str = ""
    bases: list[str] = field(default_factory=list)
    # keyvalue name -> type (e.g. "string", "integer", "target_destination")
    keys: dict[str, str] = field(default_factory=dict)
    spawnflags: list[FGDFlag] = field(default_factory=list)
    inputs: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)

    @property
    def is_abstract(self) -> bool:
        return self.keyword in ABSTRACT_KEYWORDS


@dataclass
class FGD:
    """A parsed FGD file: class definitions plus inheritance resolution."""

    classes: dict[str, FGDClass] = field(default_factory=dict)
    path: str = ""

    # ── lookups ────────────────────────────────────────────────────────────

    def is_known(self, classname: str) -> bool:
        cls = self.classes.get(classname)
        if cls is not None:
            return not cls.is_abstract
        # Case-insensitive match: Hammer classnames are conventionally
        # lowercase, but hand-written FGDs are not always careful.
        low = classname.lower()
        for name, c in self.classes.items():
            if name.lower() == low:
                return not c.is_abstract
        return False

    def resolve(self, classname: str, _seen: frozenset[str] = frozenset()) -> FGDClass | None:
        """Return `classname` with all base-class keys/flags merged in."""
        cls = self.classes.get(classname)
        if cls is None:
            low = classname.lower()
            cls = next((c for n, c in self.classes.items() if n.lower() == low), None)
        if cls is None or cls.name in _seen:
            return cls
        seen = _seen | {cls.name}
        merged = FGDClass(name=cls.name, keyword=cls.keyword,
                          description=cls.description, bases=list(cls.bases))
        for base_name in cls.bases:
            base = self.resolve(base_name, seen)
            if base is None:
                continue
            merged.keys.update(base.keys)
            for flag in base.spawnflags:
                _merge_flag(merged.spawnflags, flag)
            merged.inputs.update(base.inputs)
            merged.outputs.update(base.outputs)
        merged.keys.update(cls.keys)
        for flag in cls.spawnflags:
            _merge_flag(merged.spawnflags, flag)
        merged.inputs.update(cls.inputs)
        merged.outputs.update(cls.outputs)
        # Bit values are NOT renumbered here: stock Source FGDs spell them out
        # (`1 : "Starts Open"`, `4 : "Non-solid to Player"`, ...) and skipping
        # a bit is deliberate, so a positional rewrite would silently change
        # which flag `spawnflags = StartsOpen` sets.  `_parse_spawnflags` fills
        # in a positional bit only for entries that carry none.
        return merged

    def spawnflag_bits(self, classname: str) -> dict[str, int]:
        """Normalized flag name -> bit value for one entity class."""
        cls = self.resolve(classname)
        if cls is None:
            return {}
        return {f.key: f.bit for f in cls.spawnflags}

    def spawnflag_names(self, classname: str) -> dict[int, str]:
        """Bit value -> display name, for emitting named spawnflags."""
        cls = self.resolve(classname)
        if cls is None:
            return {}
        return {f.bit: f.name for f in cls.spawnflags}

    def keyvalues(self, classname: str) -> set[str]:
        cls = self.resolve(classname)
        return set(cls.keys) if cls else set()

    def keyvalue_names(self, classname: str) -> set[str]:
        """Normalized (lowercase, no underscores) keyvalue names."""
        return {normalize_key_name(k) for k in self.keyvalues(classname)}

    def inputs(self, classname: str) -> set[str]:
        cls = self.resolve(classname)
        return set(cls.inputs) if cls else set()

    def outputs(self, classname: str) -> set[str]:
        cls = self.resolve(classname)
        return set(cls.outputs) if cls else set()

    def __len__(self) -> int:
        return len(self.classes)


def _merge_flag(flags: list[FGDFlag], flag: FGDFlag) -> None:
    """Append `flag`, replacing an existing entry with the same name in place."""
    for i, existing in enumerate(flags):
        if existing.key == flag.key:
            flags[i] = flag
            return
    flags.append(flag)


def normalize_flag_name(name: str) -> str:
    """`"Starts Open"` / `starts_open` / `StartsOpen` -> `startsopen`."""
    return re.sub(r"[\s_\-]", "", name).lower()


def normalize_key_name(name: str) -> str:
    """`"spawnflags"` / `SpawnFlags` -> `spawnflags` (underscores allowed)."""
    return name.strip().lower().replace("_", "")


# ── tokenizer ─────────────────────────────────────────────────────────────

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<comment>//[^\n]*)
    | (?P<string>"(?:\\.|[^"\\])*")
    | (?P<number>-?\d+(?:\.\d+)?)
    | (?P<ident>@?[A-Za-z_][A-Za-z0-9_]*)
    | (?P<punct>[():,\[\]{}=\-+*./<>|&])
    """,
    re.VERBOSE,
)


@dataclass
class _Tok:
    kind: str
    value: str
    line: int


def _tokenize(text: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    pos = 0
    line = 1
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if m is None:
            # Unknown character (a stray `?`, a non-ASCII symbol, a $macro in
            # an unmodelled keyword): skip it rather than failing the whole
            # file.  The grammar is whitespace-insensitive, so one stray
            # character cannot change what a declaration means.
            pos += 1
            continue
        kind = m.lastgroup
        value = m.group()
        if kind == "ws":
            line += value.count("\n")
        elif kind == "comment":
            pass
        else:
            tokens.append(_Tok(kind, value, line))
        pos = m.end()
    tokens.append(_Tok("eof", "", line))
    return tokens


# ── parser ────────────────────────────────────────────────────────────────

class _FGDParser:
    def __init__(self, text: str):
        self.tokens = _tokenize(text)
        self.pos = 0

    # -- token helpers ----------------------------------------------------
    def peek(self, offset: int = 0) -> _Tok:
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else self.tokens[-1]

    def next(self) -> _Tok:
        t = self.peek()
        self.pos += 1
        return t

    def at(self, value: str) -> bool:
        t = self.peek()
        return t.value == value

    def accept(self, value: str) -> bool:
        if self.at(value):
            self.pos += 1
            return True
        return False

    def expect(self, value: str) -> _Tok:
        t = self.peek()
        if t.value != value:
            raise FGDParseError(
                f"line {t.line}: expected {value!r}, got {t.value!r}")
        return self.next()

    def read_string(self) -> str:
        t = self.peek()
        if t.kind != "string":
            return ""
        self.next()
        return _unquote(t.value)

    def skip_group(self, open_ch: str = "(", close_ch: str = ")") -> str:
        """Consume a balanced group and return its raw contents."""
        self.expect(open_ch)
        depth = 1
        parts: list[str] = []
        while self.peek().kind != "eof" and depth:
            t = self.next()
            if t.value == open_ch:
                depth += 1
            elif t.value == close_ch:
                depth -= 1
                if depth == 0:
                    break
            parts.append(t.value)
        return " ".join(parts)

    # -- declarations -----------------------------------------------------
    def parse(self) -> FGD:
        fgd = FGD()
        while self.peek().kind != "eof":
            t = self.peek()
            if t.value in CLASS_KEYWORDS:
                cls = self.parse_class()
                if cls is not None:
                    fgd.classes[cls.name] = cls
                continue
            if t.value.startswith("@"):
                # @include, @mapsize, or a class keyword we do not model:
                # skip the whole line/statement rather than aborting.
                self._skip_statement()
                continue
            self.next()
        return fgd

    def _skip_statement(self) -> None:
        """Skip one declaration without descending into unbalanced groups."""
        while self.peek().kind != "eof":
            t = self.next()
            if t.value == "[":
                self._skip_block()
                return
            if t.kind == "ident" and t.value.startswith("@") and self.pos > 1:
                # Next declaration — step back so the caller sees it.
                self.pos -= 1
                return

    def _skip_block(self, open_ch: str = "[", close_ch: str = "]") -> None:
        depth = 1
        while self.peek().kind != "eof" and depth:
            t = self.next()
            if t.value == open_ch:
                depth += 1
            elif t.value == close_ch:
                depth -= 1

    def parse_class(self) -> FGDClass | None:
        kw = self.next().value
        cls = FGDClass(name="", keyword=kw)

        # Modifiers before `=`: base(...), size(...), color(...), studio(...),
        # iconsprite(...), sphere(...), line(...), etc.
        while not self.at("=") and self.peek().kind != "eof":
            t = self.peek()
            if t.kind == "ident" and self.peek(1).value == "(":
                name = self.next().value
                inner = self.skip_group()
                if name == "base":
                    cls.bases = [b.strip() for b in inner.replace(",", " ").split()
                                 if b.strip()]
                continue
            if t.value in CLASS_KEYWORDS:
                return None          # malformed: next declaration started
            self.next()

        if not self.accept("="):
            return None

        name_tok = self.peek()
        if name_tok.kind == "eof":
            return None
        cls.name = self.next().value
        if cls.name == "[":
            return None
        if self.accept(":"):
            cls.description = self.read_string() or self.peek().value

        if not self.at("["):
            # Base classes may be declared without a property block.
            return cls if cls.name else None
        self.next()   # consume '['

        while self.peek().kind != "eof" and not self.at("]"):
            self.parse_property(cls)
        self.accept("]")
        return cls if cls.name else None

    # -- properties -------------------------------------------------------
    def parse_property(self, cls: FGDClass) -> None:
        t = self.peek()

        # Stray punctuation inside the block — nothing to record.
        if t.kind == "punct" and t.value not in ("(",):
            self.next()
            return

        if t.kind != "ident":
            self.next()
            return

        name = self.next().value

        # input/output declarations carry only a signature and description.
        if name in ("input", "output"):
            target = self.peek()
            if target.kind == "ident":
                self.next()
                sig = self.skip_group() if self.at("(") else ""
                self._skip_property_tail()
                if name == "input":
                    cls.inputs[target.value] = sig
                else:
                    cls.outputs[target.value] = sig
            return

        prop_type = ""
        if self.at("("):
            prop_type = self.skip_group()

        if name == "spawnflags" and self.accept("="):
            self._parse_spawnflags(cls)
            return

        if name in ("choices", "flags", "tag"):
            # `choices { ... }` style helper — skip its block.
            if self.at("{"):
                self._skip_block("{", "}")
            self._skip_property_tail()
            return

        # Plain key: name(type) : "Display" : "default" : "desc"
        saved = self.pos
        if not self.accept(":"):
            # Not a keyvalue declaration (e.g. a macro) — restore and skip.
            self.pos = saved
            self._skip_property_tail()
            return
        self.read_string()
        self._skip_property_tail()
        if name and not name.startswith("@"):
            cls.keys[name] = prop_type or "string"

    def _skip_property_tail(self) -> None:
        """Consume `: "..."`, `readonly : 1`, `report : 1`, ... up to the next
        property or the end of the block."""
        while self.peek().kind != "eof":
            t = self.peek()
            if t.value in ("]", "@PointClass", "@SolidClass", "@BaseClass"):
                return
            if t.value in (":", ",", "=") or t.kind == "string":
                self.next()
                continue
            if t.kind == "ident" and t.value in ("readonly", "report", "help"):
                self.next()
                continue
            if t.kind == "number":
                self.next()
                continue
            if t.kind == "ident" and t.value in ("choices", "flags", "tag") \
                    and self.peek(1).value == "{":
                self.next()
                self._skip_block("{", "}")
                continue
            return

    def _parse_spawnflags(self, cls: FGDClass) -> None:
        cls.spawnflags = []
        if not self.at("["):
            self._skip_property_tail()
            return
        self.next()
        while self.peek().kind != "eof" and not self.at("]"):
            t = self.next()
            if t.kind == "number":
                # `1 : "Name" : 0` — the NUMBER is the bit value; trust it over
                # the position (some FGDs skip bits deliberately).
                bit = int(float(t.value))
                if self.accept(":"):
                    name = self.read_string()
                    default = False
                    if self.accept(":"):
                        d = self.peek()
                        if d.kind in ("number", "ident"):
                            self.next()
                            default = d.value not in ("0", "")
                        if self.accept(":"):
                            self.read_string()
                    cls.spawnflags.append(
                        FGDFlag(name=name or f"flag{bit}", default=default, bit=bit))
                continue
            if t.kind == "string":
                # `"Name" : "desc" : 0` — bit comes from list position.
                name = _unquote(t.value)
                default = False
                if self.accept(":"):
                    self.read_string()
                    if self.accept(":"):
                        d = self.peek()
                        if d.kind in ("number", "ident"):
                            self.next()
                            default = d.value not in ("0", "")
                cls.spawnflags.append(
                    FGDFlag(name=name, default=default,
                            bit=1 << len(cls.spawnflags)))
                continue
            # Anything else: ignore.
        self.accept("]")
        # Fill in positional bits for entries that did not carry one.
        for i, flag in enumerate(cls.spawnflags):
            if flag.bit == 0:
                flag.bit = 1 << i
        self._skip_property_tail()


def _unquote(raw: str) -> str:
    body = raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw
    return body.replace('\\"', '"').replace("\\\\", "\\")


def parse_fgd(text: str) -> FGD:
    """Parse FGD source text into an `FGD`."""
    return _FGDParser(text).parse()


def load_fgd(path: str | Path) -> FGD:
    """Parse an FGD file.  Raises `FGDParseError` on unreadable/malformed input."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise FGDParseError(f"cannot read FGD {p}: {e}") from e
    fgd = parse_fgd(text)
    fgd.path = str(p)
    return fgd


def find_fgd(*names: str) -> FGD | None:
    """Load the first FGD found among `names` relative to the current directory.

    Convenience for CLI defaults; returns None when none of them exist.
    """
    for name in names:
        p = Path(name)
        if p.is_file():
            return load_fgd(p)
    return None
