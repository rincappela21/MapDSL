"""Unit tests for the shared VMF KeyValues writer."""
from mapdsl.backend.vmf_writer import escape_value, kv_line


def test_escape_value_handles_quotes_and_backslashes():
    assert escape_value('a"b') == 'a\\"b'
    assert escape_value("a\\b") == "a\\\\b"
    assert escape_value('a\\"b') == 'a\\\\\\"b'


def test_escape_value_converts_non_strings():
    assert escape_value(None) == ""
    assert escape_value(42) == "42"


def test_kv_line_escapes_by_default():
    assert kv_line("key", 'va"lue') == '"key" "va\\"lue"'
    assert kv_line("key", "value", "\t") == '\t"key" "value"'


def test_kv_line_can_skip_escaping():
    assert kv_line("plane", "(0 0 0) (1 0 0) (0 1 0)",
                   escape=False) == '"plane" "(0 0 0) (1 0 0) (0 1 0)"'
