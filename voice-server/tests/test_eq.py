import numpy as np
import pytest
import yaml
from familiar_voice_server.config import ConfigError, EqBand, load_config
from familiar_voice_server.eq import Equalizer
from familiar_voice_server.worker import create_app

from .conftest import SPEECH, FakeEngine
from .http_utils import LocalTestClient as TestClient
from .http_utils import LocalTestServer as TestServer

RATE = 24000


def response_db(bands, freq):
    impulse = np.zeros(RATE, dtype=np.float32)
    impulse[0] = 1.0
    spectrum = np.abs(np.fft.rfft(Equalizer(bands, RATE)(impulse)))
    return 20 * np.log10(spectrum[int(freq)])


def test_low_shelf_boosts_lows_and_leaves_highs():
    bands = (EqBand("low_shelf", 4.0, 180.0),)
    assert response_db(bands, 30) == pytest.approx(4.0, abs=0.1)
    assert response_db(bands, 180) == pytest.approx(2.0, abs=0.05)  # half gain at the corner
    assert response_db(bands, 5000) == pytest.approx(0.0, abs=0.05)


def test_high_shelf_cuts_highs_and_leaves_lows():
    bands = (EqBand("high_shelf", -3.0, 4000.0),)
    assert response_db(bands, 11000) == pytest.approx(-3.0, abs=0.1)
    assert response_db(bands, 4000) == pytest.approx(-1.5, abs=0.05)
    assert response_db(bands, 100) == pytest.approx(0.0, abs=0.05)


def test_gain_band_is_broadband():
    assert response_db((EqBand("gain", -6.0),), 1000) == pytest.approx(-6.0, abs=0.01)


def test_state_carries_across_chunks():
    bands = (EqBand("low_shelf", 4.0, 180.0), EqBand("high_shelf", -3.0, 4000.0))
    audio = np.random.default_rng(1).uniform(-0.5, 0.5, 5000).astype(np.float32)
    whole = Equalizer(bands, RATE)(audio)
    streaming = Equalizer(bands, RATE)
    chunked = np.concatenate([streaming(chunk) for chunk in np.array_split(audio, 7)])
    np.testing.assert_allclose(chunked, whole, atol=1e-6)


def test_no_bands_returns_audio_untouched():
    audio = np.array([0.1, -0.2], dtype=np.float32)
    assert Equalizer((), RATE)(audio) is audio


def write_voice(config, extra):
    data = yaml.safe_load(config.path.read_text())
    data["voices"]["sarah"].update(extra)
    config.path.write_text(yaml.safe_dump(data))
    return load_config(config.path)


def test_config_parses_eq(config):
    loaded = write_voice(
        config,
        {
            "eq": [
                {"type": "low_shelf", "freq": 180, "gain_db": 4},
                {"type": "high_shelf", "freq": 4000, "gain_db": -3, "q": 0.5},
                {"type": "gain", "gain_db": -1},
            ]
        },
    )
    assert loaded.voices["sarah"].eq == (
        EqBand("low_shelf", 4.0, 180.0),
        EqBand("high_shelf", -3.0, 4000.0, 0.5),
        EqBand("gain", -1.0),
    )
    assert load_config(config.path).voices["sarah"].eq  # stable on reload
    assert config.voices["sarah"].eq == ()  # voices without eq stay untouched


@pytest.mark.parametrize(
    "eq,message",
    [
        ({"type": "low_shelf"}, "list of bands"),
        ([{"type": "notch", "freq": 100, "gain_db": 1}], r"eq\[0\]\.type"),
        ([{"type": "low_shelf", "freq": 100}], "gain_db"),
        ([{"type": "low_shelf", "freq": 100, "gain_db": True}], "gain_db"),
        ([{"type": "low_shelf", "freq": 100, "gain_db": 30}], "within"),
        ([{"type": "low_shelf", "gain_db": 3}], "freq"),
        ([{"type": "low_shelf", "freq": 12000, "gain_db": 3}], "freq"),
        ([{"type": "low_shelf", "freq": 100, "gain_db": 3, "q": 0}], r"\.q"),
        ([{"type": "gain", "gain_db": 3, "freq": 100}], "only type and gain_db"),
        ([{"type": "low_shelf", "freq": 100, "gain_db": 3, "width": 1}], "unknown fields"),
    ],
)
def test_config_rejects_bad_eq(config, eq, message):
    with pytest.raises(ConfigError, match=message):
        write_voice(config, {"eq": eq})


async def test_worker_applies_voice_eq(config):
    loaded = write_voice(config, {"eq": [{"type": "gain", "gain_db": -6.0206}]})
    engine = FakeEngine(loaded)
    async with TestClient(TestServer(create_app(loaded, lambda _: engine))) as client:
        response = await client.post("/speech", json=SPEECH)
        assert response.status == 200
        # FakeEngine yields [-1, 0, 1] then [0.5]; -6.02 dB halves them.
        assert await response.read() == bytes.fromhex("00c0 0000 0040 0020")


def test_single_sample_and_column_chunks_are_filtered():
    halve = Equalizer((EqBand("gain", -6.0206),), RATE)
    np.testing.assert_allclose(halve(np.array([0.5], dtype=np.float32)), [0.25], atol=1e-6)
    np.testing.assert_allclose(
        halve(np.array([[0.5], [1.0]], dtype=np.float32)), [0.25, 0.5], atol=1e-6
    )
    with pytest.raises(ValueError, match="mono"):
        halve(np.zeros((2, 3), dtype=np.float32))
