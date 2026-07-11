import pytest

from server import clean_text, extract_video_id, parse_languages


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=10", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_extract_video_id_accepts_supported_inputs(value, expected):
    assert extract_video_id(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-video",
        "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.example.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=too-short",
    ],
)
def test_extract_video_id_rejects_invalid_or_untrusted_inputs(value):
    with pytest.raises(ValueError):
        extract_video_id(value)


def test_parse_languages_preserves_priority():
    assert parse_languages("de, en,es") == ["de", "en", "es"]
    assert parse_languages(["fr", "en"]) == ["fr", "en"]
    assert parse_languages(None) == ["en"]
    assert parse_languages("") == ["en"]


def test_clean_text_removes_short_caption_cues_and_normalizes_spacing():
    transcript = [
        {"text": "[Music]"},
        {"text": " Hello   there "},
        {"text": "how are\nyou"},
        {"text": "(applause)"},
    ]

    assert clean_text(transcript) == "Hello there how are you"
