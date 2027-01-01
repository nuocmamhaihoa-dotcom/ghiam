import pytest

from meta_public.content_library.query_builder import (
    FacebookPostSearch,
    and_query,
    build_params,
    or_query,
)


def test_and_or_query() -> None:
    assert and_query("foo", "bar") == "foo & bar"
    assert or_query("a", "b") == "a | b"
    assert '"hà nội"' in and_query("hà nội", "thời tiết")


def test_build_params() -> None:
    params = build_params(FacebookPostSearch(q="test", since=1, until=2))
    assert params == {"q": "test", "since": 1, "until": 2}


def test_since_until_validation() -> None:
    with pytest.raises(ValueError):
        build_params(FacebookPostSearch(q="x", since=10, until=1))