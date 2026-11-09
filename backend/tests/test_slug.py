import pytest

from note_taker.slug import slugify


@pytest.mark.parametrize(
    "title,slug",
    [
        ("Lantern Crossing", "lantern-crossing"),
        ("Mapping the Shore: Tides", "mapping-the-shore-tides"),
        ("Ćirković’s Notes", "cirkovics-notes"),
        ("A Field Guide to Harbors", "a-field-guide-to-harbors"),
        ("!!!", "untitled"),
        ("", "untitled"),
        ("  --Hello,   World--  ", "hello-world"),
        ("日本語", "untitled"),
    ],
)
def test_slugify_cases(title, slug):
    assert slugify(title) == slug
