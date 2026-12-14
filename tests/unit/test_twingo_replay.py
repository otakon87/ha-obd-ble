"""La riproduzione non deve fidarsi dei valori memorizzati da versioni precedenti."""

import pytest

from scripts.twingo_replay import decode_report


def test_replay_drops_old_soc_and_recomputes_range():
    recorded = {
        "values": {"soc": 0, "range": 500},
        "reads": [
            {"tx": "7E4", "rx": "7EC", "request": "015B", "status": "ok"},
            {"tx": "7E4", "rx": "7EC", "request": "223451", "status": "ok", "payload": "AAAA"},
        ],
        "transcript": [
            {"cmd": "ATSH7E4", "response": ["OK"]},
            {"cmd": "ATCRA7EC", "response": ["OK"]},
            {"cmd": "015B", "response": ["7EC03415B00"]},
            {"cmd": "223451", "response": ["7E80562345100EE", "7EC05623451007D"]},
        ],
    }
    replay = decode_report({"data": {"last_test": recorded}})
    assert replay["valori"] == {"range": 125}
    assert replay["fuori_profilo"] == ["015B"]
    recorded["transcript"][0]["response"] = ["?"]
    assert not decode_report(recorded)["valori"]


def test_empty_diagnostics():
    with pytest.raises(ValueError):
        decode_report({"data": {"last_test": None}})
