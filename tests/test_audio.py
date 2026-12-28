from types import SimpleNamespace

import numpy as np
import pytest

from musipi import audio
from musipi.audio import AudioError, AudioInput
from musipi.config import Audio

HEADPHONES = {
    "name": "bcm2835 Headphones: - (hw:2,0)",
    "max_input_channels": 0,
    "max_output_channels": 8,
    "default_samplerate": 44100.0,
}
MICROPHONE = {
    "name": "Microphone: USB Audio (hw:3,0)",
    "max_input_channels": 1,
    "max_output_channels": 0,
    "default_samplerate": 44100.0,
}
INTERFACE = {
    "name": "Interface: USB Audio (hw:4,0)",
    "max_input_channels": 4,
    "max_output_channels": 2,
    "default_samplerate": 48000.0,
}


@pytest.fixture
def devices(monkeypatch):
    """The audio devices that PortAudio finds, and the input streams that were opened."""
    devices = [HEADPHONES, MICROPHONE, INTERFACE]

    class InputStream:
        active = False

        def __init__(self, **settings):
            self.settings = settings

        def start(self):
            self.active = True

        def close(self):
            self.active = False

    def check_input_settings(device, channels, dtype, samplerate):
        if samplerate != devices[device]["default_samplerate"]:
            raise audio.sd.PortAudioError("Invalid sample rate")

    monkeypatch.setattr(
        audio.sd, "query_devices", lambda index=None: devices if index is None else devices[index]
    )
    monkeypatch.setattr(audio.sd, "check_input_settings", check_input_settings)
    monkeypatch.setattr(audio.sd, "InputStream", InputStream)
    return devices


def test_devices_are_found_by_name(devices):
    assert audio.find_output("headphones") == 0
    assert audio.find_output("") is None
    assert audio.find_input("") == 1
    assert audio.find_input("interface") == 2
    with pytest.raises(AudioError, match="bcm2835 Headphones"):
        audio.find_output("missing")
    with pytest.raises(AudioError, match="Interface: USB Audio"):
        audio.find_input("missing")
    del devices[1:]
    with pytest.raises(AudioError, match="no microphone found"):
        audio.find_input("")


@pytest.mark.parametrize(
    ("name", "channels", "samplerate"),
    [
        ("Microphone", 1, 44100),  # doesn't support 48000
        ("Interface", 2, 48000),
    ],
)
def test_microphones_are_opened_the_way_they_support(devices, name, channels, samplerate):
    microphone = AudioInput(Audio(input=name))
    settings = microphone._stream.settings
    assert (settings["channels"], settings["samplerate"]) == (channels, samplerate)
    assert microphone.samplerate == samplerate


def test_recording(devices):
    microphone = AudioInput(Audio())
    hear = microphone._stream.settings["callback"]
    data = np.zeros((audio.INPUT_BLOCKSIZE, 1), dtype=np.float32)

    def play(*values):
        for value in values:
            data[:] = value  # PortAudio reuses its memory as well
            hear(data, len(data), SimpleNamespace(currentTime=0, inputBufferAdcTime=0), None)

    play(1)
    assert microphone.stop() is None
    assert microphone.start()
    play(2, 3)
    recorded = microphone.stop()
    play(4)
    assert recorded.shape == (2 * audio.INPUT_BLOCKSIZE, 1)
    assert list(recorded[:: audio.INPUT_BLOCKSIZE, 0]) == [2, 3]

    microphone.start()
    assert not microphone.full
    play(*[5] * 2000)
    assert microphone.full
    assert len(microphone.stop()) / microphone.samplerate == pytest.approx(30, abs=0.1)

    microphone.close()
    assert not microphone.start()
