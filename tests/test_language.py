import pytest

from server.language import language_base, language_tag


@pytest.mark.parametrize("code, tag", [
    (None, "None"), ("ru", "ru"), ("pt-br", "pt_BR"), ("zh-hans", "zh_Hans"), ("xx-unknown", "xx_unknown")])
def test_language_tag(code, tag):
    assert language_tag(code) == tag


@pytest.mark.parametrize("code, base", [
    (None, ""), ("ru", "ru"), ("pt-br", "pt"), ("zh-hans", "zh"), ("xx-unknown", "xx")])
def test_language_base(code, base):
    assert language_base(code) == base
