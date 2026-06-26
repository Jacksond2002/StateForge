"""
state_parser.py

Parses and writes Hearts of Iron IV state history files.

HOI4 state files use Paradox's "Clausewitz" script format, which looks like:

state={
    id=64
    name="STATE_64_NAME"
    manpower=1234567
    state_category=city

    history={
        owner = GER
        victory_points = {
            8228 5
        }
        buildings = {
            infrastructure = 5
            arms_factory = 2
        }
        add_core_of = GER
    }

    provinces={
        8228 8229 8230
    }

    resources={
        steel=10
        tungsten=2
    }
}

This is NOT JSON and NOT plain key=value. It's a recursive block structure
with '=' assignment, '{ }' blocks, bare words, numbers, and quoted strings.

This module implements a small recursive-descent tokenizer/parser that turns
a state file into a nested Python structure (StateNode tree) that preserves
enough information to:
    1. Read out the fields StateForge cares about (owner, manpower, victory
       points, resources, buildings, cores, claims, state category, name, id)
    2. Write the file back out in valid Clausewitz syntax after edits,
       WITHOUT needing to fully understand every possible HOI4 directive.

Design choice: rather than building a rigid schema (which would break on any
field we didn't anticipate), we parse into a generic tree of:
    - Block:  ordered list of (key, value) pairs, where value can be a
              Block, a scalar, or a List
    - Scalar: int, float, str (bare or quoted), or bool-ish token
    - List:   space separated bare values inside a brace block with no '='

This means unknown directives round-trip untouched, and we only need
targeted getter/setter helpers for the fields StateForge actually edits.
"""

from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Any, Union

from mod_guard import guard_path
from start_date_manager import date_lte, normalize_history_date


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(r"""
    \s*(?:
        (?P<comment>\#[^\n]*)              |
        (?P<string>"(?:[^"\\]|\\.)*")      |
        (?P<lbrace>\{)                     |
        (?P<rbrace>\})                     |
        (?P<eq><=|>=|==|=)                 |
        (?P<bareword>[^\s={}"#]+)
    )
""", re.VERBOSE)


@dataclass
class Token:
    kind: str
    value: str


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos = 0
    length = len(text)
    while pos < length:
        match = TOKEN_RE.match(text, pos)
        if not match:
            # Skip a single stray character rather than crashing the whole
            # parse -- HOI4 files occasionally have odd encoding artifacts.
            pos += 1
            continue
        pos = match.end()
        if match.lastgroup == "comment":
            continue
        if match.lastgroup is None:
            continue
        tokens.append(Token(match.lastgroup, match.group(match.lastgroup)))
    return tokens


# ---------------------------------------------------------------------------
# Tree structures
# ---------------------------------------------------------------------------

class ListValue(list):
    """A brace block containing bare/space separated values, no '=' pairs.
    e.g. provinces={ 8228 8229 8230 }  ->  ListValue(['8228','8229','8230'])
    """
    pass


class Block:
    """An ordered key/value block. Supports duplicate keys (HOI4 sometimes
    repeats directives like add_core_of multiple times), so storage is a
    list of (key, value) tuples rather than a dict. Convenience accessors
    are provided for the common "treat as dict" case.
    """

    def __init__(self):
        self.pairs: list[tuple[str, Any]] = []

    # -- dict-like convenience -------------------------------------------------
    def get(self, key: str, default=None):
        for k, v in self.pairs:
            if k == key:
                return v
        return default

    def get_all(self, key: str) -> list[Any]:
        return [v for k, v in self.pairs if k == key]

    def set(self, key: str, value: Any):
        """Set first occurrence of key, or append if not present."""
        for i, (k, _v) in enumerate(self.pairs):
            if k == key:
                self.pairs[i] = (k, value)
                return
        self.pairs.append((key, value))

    def remove(self, key: str):
        self.pairs = [(k, v) for k, v in self.pairs if k != key]

    def append(self, key: str, value: Any):
        self.pairs.append((key, value))

    def keys(self):
        return [k for k, _ in self.pairs]

    def __contains__(self, key):
        return any(k == key for k, _ in self.pairs)

    def __repr__(self):
        return f"Block({self.pairs!r})"


# ---------------------------------------------------------------------------
# Parser (recursive descent)
# ---------------------------------------------------------------------------

class ParseError(Exception):
    pass


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> Token | None:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return None

    def advance(self) -> Token | None:
        tok = self.peek()
        self.pos += 1
        return tok

    def parse_root(self) -> Block:
        block = Block()
        while self.peek() is not None:
            self._parse_pair_into(block)
        return block

    def _parse_pair_into(self, block: Block):
        key_tok = self.advance()
        if key_tok is None:
            return
        if key_tok.kind not in ("bareword", "string"):
            # Stray brace or operator at top level; skip defensively.
            return

        key = _unquote(key_tok.value)

        nxt = self.peek()
        if nxt is not None and nxt.kind == "eq":
            self.advance()  # consume '='
            value = self._parse_value()
            block.append(key, value)
        elif nxt is not None and nxt.kind == "lbrace":
            # bareword immediately followed by a block with no '=' is rare
            # but defensively treat as nested block value.
            value = self._parse_value()
            block.append(key, value)
        else:
            # A lone bareword/string with no '=' --- treat as a flag-like
            # standalone value stored under itself for round-tripping.
            block.append(key, _coerce_scalar(key))

    def _parse_value(self) -> Any:
        tok = self.peek()
        if tok is None:
            return None

        if tok.kind == "lbrace":
            return self._parse_brace()

        if tok.kind == "bareword":
            # Look ahead one more token: a bareword immediately followed
            # by '{' is the "color = rgb { ... }" / "trigger = NOT { ... }"
            # idiom -- a single value, not a standalone scalar followed by
            # an unrelated brace. Wrap it as a one-pair Block so callers
            # (e.g. country_colors.py) see {"rgb": ListValue([...])}
            # exactly as if it had been written "rgb={...}".
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt is not None and nxt.kind == "lbrace":
                self.advance()  # consume the bareword (e.g. "rgb")
                inner_value = self._parse_value()  # consumes the brace block
                wrapper = Block()
                wrapper.append(_unquote(tok.value), inner_value)
                return wrapper

        # plain scalar
        self.advance()
        return _coerce_scalar(_unquote(tok.value))

    def _parse_brace(self) -> Union[Block, ListValue]:
        self.advance()  # consume '{'

        # Decide if this brace is a Block (has key=value pairs) or a
        # ListValue (bare space-separated tokens) by lookahead: peek the
        # first couple tokens.
        save_pos = self.pos
        looks_like_block = False
        scan_pos = self.pos
        while scan_pos < len(self.tokens):
            t = self.tokens[scan_pos]
            if t.kind == "rbrace":
                break
            if t.kind == "eq":
                looks_like_block = True
                break
            if t.kind == "lbrace":
                # nested brace before any '=' -> still ambiguous, keep scanning
                # but for our purposes treat as block (rare nested-list-of-blocks)
                looks_like_block = True
                break
            scan_pos += 1
        self.pos = save_pos

        if looks_like_block:
            block = Block()
            while True:
                tok = self.peek()
                if tok is None:
                    raise ParseError("Unexpected EOF inside block")
                if tok.kind == "rbrace":
                    self.advance()
                    break
                self._parse_pair_into(block)
            return block
        else:
            items = ListValue()
            while True:
                tok = self.peek()
                if tok is None:
                    raise ParseError("Unexpected EOF inside list")
                if tok.kind == "rbrace":
                    self.advance()
                    break
                self.advance()
                items.append(_coerce_scalar(_unquote(tok.value)))
            return items


def _unquote(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return raw


def _coerce_scalar(raw: str):
    """Keep scalars as strings for round-tripping safety, but the writer
    needs to know whether to re-quote them. We wrap quoted-original strings
    using the Quoted marker class; plain barewords (numbers, tags, yes/no)
    stay as plain str/int/float for easy editing.
    """
    if raw == "yes":
        return True
    if raw == "no":
        return False
    # integer
    if re.fullmatch(r"-?\d+", raw):
        try:
            return int(raw)
        except ValueError:
            pass
    # float
    if re.fullmatch(r"-?\d+\.\d+", raw):
        try:
            return float(raw)
        except ValueError:
            pass
    return raw


def parse_state_text(text: str) -> Block:
    """Parse full file text (expects a top-level `state={ ... }`)."""
    tokens = tokenize(text)
    parser = _Parser(tokens)
    return parser.parse_root()


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------

# Keys whose string values should always be written WITHOUT quotes
# (country tags, ideology tags, building names, etc.)
_BAREWORD_KEYS = {
    "owner", "controller", "add_core_of", "remove_core_of",
    "add_claim_by", "remove_claim_by", "state_category",
}

# Keys whose string values should always be written WITH quotes
_QUOTED_KEYS = {"name"}


def _format_scalar(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # HOI4 floats are typically written with limited precision
        if value == int(value):
            return f"{value:.3f}"
        return repr(value)
    if isinstance(value, str):
        if key in _QUOTED_KEYS:
            return f'"{value}"'
        if key in _BAREWORD_KEYS:
            return value
        # Heuristic: country tags are 3 uppercase letters/digits
        if re.fullmatch(r"[A-Z0-9]{2,4}", value):
            return value
        if value in ("yes", "no"):
            return value
        # default: quote unknown strings to be safe, unless it already
        # looks like a bare identifier (snake_case/lowercase word)
        if re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.]*", value):
            return value
        return f'"{value}"'
    return str(value)


def _write_block(block: Block, indent: int = 0) -> str:
    pad = "\t" * indent
    lines = []
    for key, value in block.pairs:
        if isinstance(value, Block):
            lines.append(f"{pad}{key}={{")
            lines.append(_write_block(value, indent + 1))
            lines.append(f"{pad}}}")
        elif isinstance(value, ListValue):
            joined = " ".join(_format_scalar(key, v) for v in value)
            lines.append(f"{pad}{key}={{ {joined} }}")
        else:
            lines.append(f"{pad}{key}={_format_scalar(key, value)}")
    return "\n".join(lines)


def write_state_text(root: Block) -> str:
    """Serialize the parsed tree back into Clausewitz script text."""
    return _write_block(root, indent=0) + "\n"


# ---------------------------------------------------------------------------
# High level State object -- the thing StateForge's UI actually touches
# ---------------------------------------------------------------------------

@dataclass
class ParsedState:
    """Friendly wrapper around the raw Block tree, exposing the fields
    StateForge's editor panel needs, while keeping `.raw` available so
    unmodified directives survive a save untouched.
    """

    raw: Block
    state_block: Block
    source_path: str = ""
    is_override: bool = False  # True if this came from the MOD folder already
    active_history_date: str | None = None

    @property
    def state_id(self) -> int | None:
        return self.state_block.get("id")

    @property
    def name(self) -> str:
        return str(self.state_block.get("name", "UNKNOWN_STATE"))

    @property
    def manpower(self) -> int:
        return self.state_block.get("manpower", 0) or 0

    @manpower.setter
    def manpower(self, value: int):
        self.state_block.set("manpower", int(value))

    @property
    def state_category(self) -> str:
        return str(self.state_block.get("state_category", "unknown"))

    @state_category.setter
    def state_category(self, value: str):
        self.state_block.set("state_category", value)

    @property
    def history_block(self) -> Block:
        hist = self.state_block.get("history")
        if not isinstance(hist, Block):
            hist = Block()
            self.state_block.set("history", hist)
        return hist

    def set_active_history_date(self, date: str | None) -> None:
        self.active_history_date = normalize_history_date(date) if date else None

    def _is_date_key(self, key: str) -> bool:
        parts = str(key).split(".")
        return len(parts) >= 3 and all(part.isdigit() for part in parts[:3])

    def _dated_history_blocks(self) -> list[tuple[str, Block]]:
        blocks: list[tuple[str, Block]] = []
        for key, value in self.history_block.pairs:
            if self._is_date_key(key) and isinstance(value, Block):
                blocks.append((normalize_history_date(key), value))
        blocks.sort(key=lambda item: tuple(int(part) for part in item[0].split(".")))
        return blocks

    def _active_blocks(self) -> list[Block]:
        if not self.active_history_date:
            return []
        active = normalize_history_date(self.active_history_date)
        return [block for date, block in self._dated_history_blocks() if date_lte(date, active)]

    def _edit_history_block(self) -> Block:
        if not self.active_history_date:
            return self.history_block
        date_key = normalize_history_date(self.active_history_date)
        for key, value in self.history_block.pairs:
            if self._is_date_key(key) and normalize_history_date(key) == date_key and isinstance(value, Block):
                return value
        block = Block()
        self.history_block.append(date_key, block)
        return block

    def _effective_scalar(self, key: str, default=None):
        value = self.history_block.get(key, default)
        for block in self._active_blocks():
            if key in block:
                value = block.get(key, value)
        return value

    def _effective_tag_list(self, add_key: str, remove_key: str) -> list[str]:
        values = [str(v).upper() for v in self.history_block.get_all(add_key)]
        for block in self._active_blocks():
            for removed in block.get_all(remove_key):
                tag = str(removed).upper()
                values = [v for v in values if v != tag]
            for added in block.get_all(add_key):
                tag = str(added).upper()
                if tag not in values:
                    values.append(tag)
        return values

    @property
    def owner(self) -> str:
        return str(self._effective_scalar("owner", "---"))

    @owner.setter
    def owner(self, tag: str):
        self._edit_history_block().set("owner", tag.strip().upper())

    @property
    def controller(self) -> str:
        return str(self._effective_scalar("controller", self.owner))

    @controller.setter
    def controller(self, tag: str):
        self._edit_history_block().set("controller", tag.strip().upper())

    # -- cores / claims -------------------------------------------------------

    def _normalize_tag(self, tag: str) -> str:
        return str(tag).strip().upper()

    def add_core(self, tag: str):
        tag = self._normalize_tag(tag)
        if not tag:
            return
        self.remove_core(tag)
        self._edit_history_block().append("add_core_of", tag)

    def remove_core(self, tag: str):
        tag = self._normalize_tag(tag)
        block = self._edit_history_block()
        block.pairs = [
            (k, v) for (k, v) in block.pairs
            if not (k == "add_core_of" and str(v).upper() == tag)
        ]
        if self.active_history_date and tag in self.cores:
            block.append("remove_core_of", tag)

    def add_claim(self, tag: str):
        tag = self._normalize_tag(tag)
        if not tag:
            return
        self.remove_claim(tag)
        self._edit_history_block().append("add_claim_by", tag)

    def remove_claim(self, tag: str):
        tag = self._normalize_tag(tag)
        block = self._edit_history_block()
        block.pairs = [
            (k, v) for (k, v) in block.pairs
            if not (k == "add_claim_by" and str(v).upper() == tag)
        ]
        if self.active_history_date and tag in self.claims:
            block.append("remove_claim_by", tag)

    def clear_cores(self):
        block = self._edit_history_block()
        inherited = list(self.cores)
        block.remove("add_core_of")
        if self.active_history_date:
            for tag in inherited:
                block.append("remove_core_of", tag)

    def clear_claims(self):
        block = self._edit_history_block()
        inherited = list(self.claims)
        block.remove("add_claim_by")
        if self.active_history_date:
            for tag in inherited:
                block.append("remove_claim_by", tag)

    def clear_cores_and_claims(self, include_remove_directives: bool = True):
        """Remove all current core/claim lines from this state history block.

        include_remove_directives also strips remove_core_of/remove_claim_by,
        because old cleanup directives can be confusing when StateForge is
        force-assigning a clean new country start.
        """
        block = self._edit_history_block()
        for key in ("add_core_of", "add_claim_by"):
            block.remove(key)
        if include_remove_directives:
            for key in ("remove_core_of", "remove_claim_by"):
                block.remove(key)

    @property
    def victory_points(self) -> list[tuple[int, int]]:
        """Returns list of (province_id, points)."""
        vp_block = self.history_block.get("victory_points")
        results = []
        # victory_points may appear multiple times (one per VP province)
        for vp in self.history_block.get_all("victory_points"):
            if isinstance(vp, ListValue) and len(vp) >= 2:
                try:
                    results.append((int(vp[0]), int(vp[1])))
                except (ValueError, TypeError):
                    pass
        return results

    @property
    def cores(self) -> list[str]:
        return self._effective_tag_list("add_core_of", "remove_core_of")

    @property
    def claims(self) -> list[str]:
        return self._effective_tag_list("add_claim_by", "remove_claim_by")

    @property
    def buildings(self) -> dict[str, int]:
        b = self.history_block.get("buildings")
        if isinstance(b, Block):
            return {k: v for k, v in b.pairs}
        return {}

    @property
    def resources(self) -> dict[str, float]:
        r = self.state_block.get("resources")
        if isinstance(r, Block):
            return {k: v for k, v in r.pairs}
        return {}

    @property
    def provinces(self) -> list[int]:
        p = self.state_block.get("provinces")
        if isinstance(p, ListValue):
            out = []
            for v in p:
                try:
                    out.append(int(v))
                except (ValueError, TypeError):
                    pass
            return out
        return []

    def to_text(self) -> str:
        return write_state_text(self.raw)


def load_state_file(path: str, is_override: bool = False, active_history_date: str | None = None) -> ParsedState:
    with open(path, "r", encoding="utf-8-sig") as f:
        text = f.read()
    root = parse_state_text(text)
    state_block = root.get("state")
    if not isinstance(state_block, Block):
        raise ParseError(f"No top-level 'state' block found in {path}")
    parsed = ParsedState(raw=root, state_block=state_block, source_path=path,
                         is_override=is_override)
    parsed.set_active_history_date(active_history_date)
    return parsed


def save_state_file(parsed: ParsedState, path: str):
    guard_path(path)  # hard-lock: never write a state file into the game folder
    text = parsed.to_text()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
