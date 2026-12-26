"""语音播报设备自动识别（USB 音响 / i2s）单测。"""
from backend.services.production import audio_prompt as ap

CARDS_USB = """ 0 [cv186xadc      ]: cv186x_adc - cv186x_adc
                      cv186x_adc
 1 [cv186xdac      ]: cv186x_dac - cv186x_dac
                      cv186x_dac
 3 [SPA3700        ]: USB-Audio - Philips SPA3700
                      Generic Philips SPA3700 at usb-xhci-hcd.0.auto-1.1, full speed
"""

CARDS_NO_USB = """ 0 [cv186xadc      ]: cv186x_adc - cv186x_adc
 1 [cv186xdac      ]: cv186x_dac - cv186x_dac
"""


def test_parse_cards_extracts_usb_card():
    cards = ap._parse_cards(CARDS_USB)
    assert (3, "SPA3700") in [(n, i) for n, i, _ in cards]
    desc = dict((n, d) for n, _i, d in cards)[3]
    assert "USB-Audio" in desc and "SPA3700" in desc


def test_resolve_prefers_usb(monkeypatch):
    monkeypatch.setattr(ap, "_cards_text", lambda: CARDS_USB)
    devices, usb = ap._resolve_devices({"devices": ["hw:1,1"]})
    assert devices == ["plughw:3,0"]
    assert usb == 3


def test_resolve_falls_back_to_configured(monkeypatch):
    monkeypatch.setattr(ap, "_cards_text", lambda: CARDS_NO_USB)
    devices, usb = ap._resolve_devices({"devices": ["hw:1,1"]})
    assert devices == ["hw:1,1"]
    assert usb == -1


def test_resolve_auto_disabled(monkeypatch):
    monkeypatch.setattr(ap, "_cards_text", lambda: CARDS_USB)
    devices, usb = ap._resolve_devices(
        {"devices": ["hw:1,1"], "auto_device": False})
    assert devices == ["hw:1,1"]
    assert usb == -1


def test_resolve_string_devices():
    cfg = {"devices": "hw:1,1", "auto_device": False}
    devices, usb = ap._resolve_devices(cfg)
    assert devices == ["hw:1,1"]
    assert usb == -1
