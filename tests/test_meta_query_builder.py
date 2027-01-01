import pytest

from meta_public.content_library.query_builder import (
    FacebookPostSearch,
    and_query,
    build_params,
    not_query,
    or_query,
)


def test_and_or_query_uses_single_words() -> None:
    assert and_query("foo", "bar") == "foo & bar"
    assert or_query("a", "b") == "a | b"
    assert and_query("hà nội", "thời tiết") == "hà & nội & thời & tiết"


def test_not_query() -> None:
    assert not_query("giao thong", "tai nan") == "(giao & thong) - tai - nan"


def test_build_params() -> None:
    params = build_params(FacebookPostSearch(q="ha & noi", since=1, until=2))
    assert params["q"] == "ha & noi"
    assert params["since"] == 1
    assert params["until"] == 2


def test_rejects_quoted_phrases() -> None:
    with pytest.raises(ValueError):
        build_params(FacebookPostSearch(q='"ha noi"'))


def test_since_until_validation() -> None:
    with pytest.raises(ValueError):
        build_params(FacebookPostSearch(q="x", since=10, until=1))
