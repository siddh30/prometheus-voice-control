"""2026-12-23: a page's broken (lone-surrogate) emoji crashed litellm sending the
request to vLLM: "'utf-8' codec can't encode character '\\ud83d' ... surrogates not
allowed". sanitize_text must replace lone surrogates so the text always encodes,
while leaving real emoji untouched."""

from voicectl.agents.browser import sanitize_text


def test_lone_surrogate_is_replaced_so_the_text_encodes():
    broken = "song \ud83d\ude00 half \ud83d"      # two lone surrogates + a standalone one
    out = sanitize_text(broken)
    out.encode("utf-8")                            # must not raise
    assert "\ud83d" not in out and "\ude00" not in out
    assert "\ufffd" in out                          # the half emoji became the replacement char


def test_valid_emoji_is_untouched():
    ok = "now playing \U0001f3b5 by Chris Brown"   # a real emoji is ONE code point, not a pair
    assert sanitize_text(ok) == ok
    assert "\U0001f3b5" in sanitize_text(ok)


def test_empty_and_clean_text_pass_through():
    assert sanitize_text("") == ""
    assert sanitize_text("plain text 123") == "plain text 123"