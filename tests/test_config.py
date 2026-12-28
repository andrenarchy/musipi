from concurrent.futures import ThreadPoolExecutor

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
        "volume",
        "record",
        "mic",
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


def test_samples_remember_the_original(path):
    before = config.load(path)
    for number in (1, 3):
        for name in ("samples/a.wav", "samples/b.wav"):  # only the first one replaces the original
            pad = config.use_sample(path, number, name)
            original = before.pads[number]
            assert pad == config.Pad(note=original.note, sound=name, original=original)
            assert config.load(path).pads[number] == pad
        assert config.restore(path, number) == before.pads[number]
        assert config.restore(path, number) == before.pads[number]
    assert config.load(path) == before
    assert "# musipi configuration" in path.read_text()


def test_pads_without_a_sound_can_be_restored(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[pads]\n1 = { note = 5 }\n")
    assert config.use_sample(path, 1, "samples/a.wav").original == config.Pad(note=5)
    config.set_notes(path, {1: 6})
    assert config.restore(path, 1) == config.Pad(note=6)


def test_samples_from_older_versions_get_the_standard_drum_back(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[pads]\n"
        '3 = { note = 70, sound = "samples/sample-001.wav" }\n'
        '13 = { note = 71, sound = "samples/sample-002.wav" }\n'
        '4 = { note = 72, sound = "mine.wav" }\n'
    )
    pads = config.load(path).pads
    assert pads[3].original == config.Pad(note=70, sound="closed-hat", choke="hat")
    assert pads[13].original is pads[4].original is None
    assert config.restore(path, 3) == pads[3].original


def test_assigning_a_sound_replaces_the_original_as_well(path):
    config.use_sample(path, 1, "samples/a.wav")
    config.assign(path, 1, "clap")
    assert config.load(path).pads[1] == config.Pad(note=36, sound="clap")


def test_edits_at_the_same_time_are_all_kept(path):
    config.load(path)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: config.use_sample(path, n, f"samples/{n}.wav"), range(1, 13)))
    pads = config.load(path).pads
    assert [pads[n].sound for n in range(1, 13)] == [f"samples/{n}.wav" for n in range(1, 13)]


@pytest.mark.parametrize("original", ["5", "{ sound = 'kick', action = 'stop' }", "{ x = 1 }"])
def test_broken_originals_are_reported(tmp_path, original):
    path = tmp_path / "config.toml"
    path.write_text(f"[pads]\n1 = {{ note = 5, sound = 'a.wav', original = {original} }}\n")
    with pytest.raises(config.ConfigError, match="pad 1"):
        config.load(path)
