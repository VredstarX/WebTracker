from pathlib import Path

import pytest

from tracker.config import ConfigError, load_config, parse_config, parse_duration

ROOT = Path(__file__).parent.parent


def test_example_config_is_valid():
    config = load_config(ROOT / "tracker.example.toml")
    ids = [t.id for t in config.targets]
    assert "cmput-174" in ids and "cmput301-site" in ids
    course = config.target("cmput-174")
    assert course.kind == "class_schedule"
    assert course.label == "CMPUT 174"
    assert course.url == "https://apps.ualberta.ca/catalogue/course/cmput/174"
    assert course.options["components"] == ["LECTURE"]


def test_durations():
    assert parse_duration("90s").total_seconds() == 90
    assert parse_duration("15m").total_seconds() == 900
    assert parse_duration("1h").total_seconds() == 3600
    assert parse_duration("2d").total_seconds() == 172800
    with pytest.raises(ConfigError):
        parse_duration("an hour")


def test_catalogue_block_expands_per_course():
    config = parse_config({"catalogue": {"subject": "CMPUT", "courses": [174, 301], "terms": ["Fall"]}})
    assert [(t.id, t.label, t.url) for t in config.targets] == [
        ("cmput-174", "CMPUT 174", "https://apps.ualberta.ca/catalogue/course/cmput/174"),
        ("cmput-301", "CMPUT 301", "https://apps.ualberta.ca/catalogue/course/cmput/301"),
    ]
    assert config.targets[0].options["terms"] == ["Fall"]


@pytest.mark.parametrize(
    "raw, message",
    [
        ({"targets": [{"id": "a", "label": "A", "url": "https://x", "kind": "html"}] * 2}, "duplicate target id"),
        ({"targets": [{"id": "a", "label": "A", "url": "https://x", "kind": "ftp"}]}, "unknown kind"),
        ({"targets": [{"id": "a", "label": "A", "url": "https://x"}]}, "missing 'kind'"),
        ({"targets": [{"id": "A b", "label": "A", "url": "https://x", "kind": "html"}]}, "lowercase"),
        ({"targets": [{"id": "a", "label": "A", "url": "https://x", "kind": "github"}]}, "owner/name"),
        ({"targets": [{"id": "a", "label": "A", "url": "https://x", "kind": "html", "seasons": ["nope"]}]}, "unknown season"),
        ({"catalogue": {"subject": "cmput", "courses": [174], "login": True}}, "not built yet"),
        ({"seasons": [{"name": "s", "start": "2027-02-01", "end": "2027-01-01", "interval": "1h"}]}, "ends before"),
    ],
)
def test_bad_configs_say_why(raw, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(raw)
