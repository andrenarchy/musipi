import pytest

from musipi import config
from musipi.config import Audio, ConfigError, Pad


@pytest.fixture
def path(tmp_path):
    return tmp_path / "musipi" / "config.toml"


def test_defaults_are_created(path):
    loaded = config.load(path)
    assert path.exists()
    assert loaded.audio == Audio()
    assert sorted(loaded.pads) == list(range(1, 17))
    assert loaded.pads[1] == Pad(note=36, sound="kick")
    assert [loaded.pads[n].action for n in range(13, 17)] == [
        "volume-down",
        "volume-up",
        "record",
        "stop",
    ]


def test_missing_sections_use_defaults(path):
    path.parent.mkdir()
    path.write_text("[audio]\nvolume = 0.5\n")
    loaded = config.load(path)
    assert loaded.audio == Audio(volume=0.5)
    assert loaded.pads == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[audio", "config.toml"),
        ("[audio]\nvolume = 2", "volume"),
        ("[audio]\nvolumen = 1", "volumen"),
        ("[pads]\n17 = { note = 1 }", "pad 17"),
        ("[pads]\n1 = { note = 128 }", "pad 1: note"),
        ("[pads]\n1 = { sound = 'kick' }", "pad 1: .*note"),
        ("[pads]\n1 = { note = 1, action = 'explode' }", "explode"),
        ("[pads]\n1 = { note = 1, sound = 'kick', action = 'stop' }", "both"),
        ("[pads]\n1 = { note = 1 }\n2 = { note = 1 }", "pads 1 and 2 both use note 1"),
    ],
)
def test_mistakes_are_explained(path, text, message):
    path.parent.mkdir()
    path.write_text(text)
    with pytest.raises(ConfigError, match=message):
        config.load(path)


def test_edits_keep_comments_and_other_settings(path):
    config.set_notes(path, {number: 60 + number for number in range(1, 17)})
    config.assign(path, 1, "/music/boom.wav")
    config.assign(path, 2, "stop")
    config.set_kit(path, "kits/rock")
    loaded = config.load(path)
    assert loaded.pads[1] == Pad(note=61, sound="/music/boom.wav")
    assert loaded.pads[2] == Pad(note=62, action="stop")
    assert loaded.pads[3] == Pad(note=63, sound="closed-hat", choke="hat")
    assert loaded.sounds.kit == "kits/rock"
    assert "# Volume at startup" in path.read_text()


def test_pads_can_be_added_to_an_empty_file(path):
    path.parent.mkdir()
    path.write_text("")
    with pytest.raises(ConfigError, match="musipi learn"):
        config.assign(path, 5, "kick")
    config.set_notes(path, {5: 40})
    config.assign(path, 5, "kick")
    config.set_kit(path, "builtin")
    assert config.load(path).pads == {5: Pad(note=40, sound="kick")}


def test_sound_paths(path):
    config.set_kit(path, "kits/rock")
    kit = path.parent / "kits" / "rock"
    kit.mkdir(parents=True)
    (kit / "kick.wav").touch()
    loaded = config.load(path)
    assert loaded.sound_path("kick") == kit / "kick.wav"
    assert loaded.sound_path("snare") is None  # not in the kit, use the built-in one
    assert loaded.sound_path("mine.wav") == path.parent / "mine.wav"
    assert str(loaded.sound_path("/abs/mine.wav")) == "/abs/mine.wav"


def test_set_pad_restores_all_settings(path):
    before = config.load(path)
    for number in (1, 3, 13):
        config.assign(path, number, "samples/mine.wav")
        config.set_pad(path, number, before.pads[number])
    assert config.load(path) == before
