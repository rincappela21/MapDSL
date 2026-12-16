"""Lexer behaviour: token shapes, comments, strings and coordinates."""
from mapdsl.frontend.lexer import lex, TokenType


def types(source):
    return [t.type for t in lex(source)]


def values(source):
    return [(t.type, t.value) for t in lex(source) if t.type != TokenType.EOF]


def test_always_ends_with_eof():
    assert types("") == [TokenType.EOF]
    assert types("brush")[-1] == TokenType.EOF


def test_block_and_coordinate_tokens():
    toks = values('brush "w" { box((0 0 0), (64 64 64)) }')
    assert toks[0] == (TokenType.IDENT, "brush")
    assert toks[1] == (TokenType.STRING, "w")
    assert (TokenType.LBRACE, "{") in toks
    assert toks.count((TokenType.NUMBER, "0")) == 3
    assert toks.count((TokenType.NUMBER, "64")) == 3


def test_line_comments_are_dropped():
    assert values("// a comment\nlight") == [(TokenType.IDENT, "light")]


def test_string_escapes():
    toks = values(r'mat "a\"b\\c"')
    assert toks[1] == (TokenType.STRING, 'a"b\\c')


def test_operators_lex_as_identifiers():
    # MapDSL has no operator tokens: arithmetic is recognised by the parser.
    toks = values("64 / 2 + 1")
    assert toks == [
        (TokenType.NUMBER, "64"),
        (TokenType.IDENT, "/"),
        (TokenType.NUMBER, "2"),
        (TokenType.IDENT, "+"),
        (TokenType.NUMBER, "1"),
    ]


def test_entity_io_arrow():
    toks = values("output OnPressed -> door1.Open()")
    assert (TokenType.ARROW, "->") in toks
