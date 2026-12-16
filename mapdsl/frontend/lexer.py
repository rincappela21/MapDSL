#!/usr/bin/env python3
"""MapDSL Lexer — tokenizes .vmdsl source files."""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum, auto


class TokenType(Enum):
    LBRACE = auto()
    RBRACE = auto()
    LBRACKET = auto()
    RBRACKET = auto()
    EQUALS = auto()
    COMMA = auto()
    COLON = auto()
    LPAREN = auto()
    RPAREN = auto()
    ARROW = auto()
    STRING = auto()
    NUMBER = auto()
    IDENT = auto()
    COMMENT = auto()
    NEWLINE = auto()
    EOF = auto()


@dataclass
class Token:
    type: TokenType
    value: str
    line: int
    col: int

    def __repr__(self):
        return f"Token({self.type.name}, {self.value!r}, L{self.line}:{self.col})"


class Lexer:
    def __init__(self, source: str):
        self.source = source
        self.pos = 0
        self.line = 1
        self.col = 1

    def error(self, msg: str):
        raise SyntaxError(f"Lexer error at line {self.line}:{self.col}: {msg}")

    def peek(self, offset: int = 0) -> str:
        idx = self.pos + offset
        return self.source[idx] if idx < len(self.source) else '\0'

    def advance(self) -> str:
        c = self.source[self.pos] if self.pos < len(self.source) else '\0'
        self.pos += 1
        if c == '\n':
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return c

    def skip_whitespace(self):
        while self.pos < len(self.source):
            c = self.peek()
            if c in ' \t\r\n':
                self.advance()
            elif c == '/' and self.peek(1) == '/':
                while self.pos < len(self.source) and self.peek() != '\n':
                    self.advance()
            else:
                break

    def read_string(self, quote: str) -> Token:
        start_line, start_col = self.line, self.col
        self.advance()
        chars = []
        while self.pos < len(self.source):
            c = self.peek()
            if c == quote:
                self.advance()
                return Token(TokenType.STRING, ''.join(chars), start_line, start_col)
            if c == '\\':
                self.advance()
                next_c = self.advance()
                escapes = {'n': '\n', 't': '\t', 'r': '\r', '\\': '\\', '"': '"', "'": "'"}
                chars.append(escapes.get(next_c, next_c))
            else:
                chars.append(self.advance())
        self.error("unterminated string")

    def read_number(self) -> Token:
        start_line, start_col = self.line, self.col
        chars = []
        if self.peek() in '+-':
            chars.append(self.advance())
        while self.pos < len(self.source) and self.peek().isdigit():
            chars.append(self.advance())
        if self.peek() == '.' and self.peek(1).isdigit():
            chars.append(self.advance())
            while self.pos < len(self.source) and self.peek().isdigit():
                chars.append(self.advance())
        if self.peek() in 'eE':
            chars.append(self.advance())
            if self.peek() in '+-':
                chars.append(self.advance())
            while self.pos < len(self.source) and self.peek().isdigit():
                chars.append(self.advance())
        return Token(TokenType.NUMBER, ''.join(chars), start_line, start_col)

    def read_ident(self) -> Token:
        start_line, start_col = self.line, self.col
        chars = []
        # Allow $ as first character (for variable references like $mat)
        if self.peek() == '$':
            chars.append(self.advance())
        # Allow + or - as first character (for axis aliases like +x, -z)
        elif self.peek() in '+-':
            chars.append(self.advance())
        while self.pos < len(self.source):
            c = self.peek()
            if c == '-' and (self.peek(1).isalnum() or self.peek(1) == '_'):
                chars.append(self.advance())
            elif c == '+' and (self.peek(1).isalnum() or self.peek(1) == '_'):
                # Allow + inside identifiers for face refs like wall1.+x
                chars.append(self.advance())
            elif c.isalnum() or c in '_':
                chars.append(self.advance())
            elif c == '.' and (self.peek(1).isalnum() or self.peek(1) == '_' or self.peek(1) in '+-'):
                # Allow '.' inside identifiers for face references like
                # "floor1.top", "terrain.+z", "wall1.+x".
                # Only when followed by an alphanumeric or +/-. A standalone
                # '.' (e.g. at end of sentence) is not part of an ident.
                chars.append(self.advance())
            elif (c == '*' and chars
                  and not (self.peek(1).isalnum() or self.peek(1) in '_*')):
                # Entity names may end in a wildcard: `door_red_spawn1_*`.
                # Only a *trailing* '*' is absorbed, so `$w*2` still lexes as
                # multiplication and a standalone `*` stays an operator.
                chars.append(self.advance())
            else:
                break
        return Token(TokenType.IDENT, ''.join(chars), start_line, start_col)

    def tokenize(self) -> list[Token]:
        tokens = []
        while True:
            self.skip_whitespace()
            if self.pos >= len(self.source):
                tokens.append(Token(TokenType.EOF, '', self.line, self.col))
                break

            c = self.peek()
            start_line, start_col = self.line, self.col

            if c == '-' and self.peek(1) == '>':
                self.advance(); self.advance()
                tokens.append(Token(TokenType.ARROW, '->', start_line, start_col))
                continue

            single = {
                '{': TokenType.LBRACE, '}': TokenType.RBRACE,
                '[': TokenType.LBRACKET, ']': TokenType.RBRACKET,
                '=': TokenType.EQUALS, ',': TokenType.COMMA,
                ':': TokenType.COLON, '|': TokenType.IDENT,
                '(': TokenType.LPAREN, ')': TokenType.RPAREN,
                '>': TokenType.IDENT, '<': TokenType.IDENT,
                '*': TokenType.IDENT, '/': TokenType.IDENT,
            }
            if c in single:
                self.advance()
                tokens.append(Token(single[c], c, start_line, start_col))
                continue

            if c == '"' or c == "'":
                tokens.append(self.read_string(c))
                continue

            if c.isdigit() or (c in '+-.' and self.peek(1).isdigit()):
                tokens.append(self.read_number())
                continue

            if c.isalpha() or c == '_' or c == '$':
                tokens.append(self.read_ident())
                continue

            # Special I/O targets (§4.13): `!activator`, `!caller`, `!self`,
            # `!player`, `!world`. They appear bare in `output` statements, so
            # they lex as one identifier.
            if c == '!' and (self.peek(1).isalnum() or self.peek(1) == '_'):
                start_line, start_col = self.line, self.col
                self.advance()  # consume '!'
                chars = ['!']
                while self.pos < len(self.source) and (
                        self.peek().isalnum() or self.peek() == '_'):
                    chars.append(self.advance())
                tokens.append(Token(TokenType.IDENT, ''.join(chars),
                                     start_line, start_col))
                continue

            if c in '+-' and self.peek(1) in 'xyz':
                tokens.append(self.read_ident())
                continue

            # Treat + and - as IDENT when not followed by a digit (for arithmetic)
            if c in '+-' and not self.peek(1).isdigit():
                start_line, start_col = self.line, self.col
                self.advance()
                tokens.append(Token(TokenType.IDENT, c, start_line, start_col))
                continue

            # Hex color #RRGGBB or #RGB — treat as IDENT (parser handles it).
            if c == '#' and (self.peek(1).isalnum()):
                start_line, start_col = self.line, self.col
                self.advance()  # consume #
                chars = ['#']
                while self.pos < len(self.source) and self.peek().isalnum():
                    chars.append(self.advance())
                tokens.append(Token(TokenType.IDENT, ''.join(chars),
                                      start_line, start_col))
                continue

            # Stray control bytes appear in files produced by third-party
            # decompilers (0x1B separators, stray NULs). Outside a string they
            # carry no meaning, so skip them rather than refusing the whole
            # map — the alternative is a `.vmdsl` no MapDSL build can read.
            if c is not None and ord(c) < 32:
                self.advance()
                continue

            self.error(f"unexpected character: {c!r}")

        return tokens


def lex(source: str) -> list[Token]:
    return Lexer(source).tokenize()
