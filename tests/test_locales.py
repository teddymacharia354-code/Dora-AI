"""Every locale must translate exactly the same keys as English, with the same {placeholders}."""
import json
import re
from pathlib import Path

LOC = Path(__file__).resolve().parent.parent / "app" / "static" / "locales"
PH = re.compile(r"\{(\w+)\}")


def _load(name):
    return json.loads((LOC / name).read_text(encoding="utf-8"))


def test_locale_key_parity_and_placeholders():
    en = _load("en.json")
    files = sorted(p.name for p in LOC.glob("*.json"))
    assert {"en.json", "fr.json", "it.json", "sw.json"} <= set(files)
    for f in files:
        d = _load(f)
        assert set(d) == set(en), f"{f}: missing {set(en) - set(d)}, extra {set(d) - set(en)}"
        for k, v in d.items():
            assert isinstance(v, str) and v.strip(), f"{f}:{k} is empty"
            assert set(PH.findall(v)) == set(PH.findall(en[k])), f"{f}:{k} placeholders differ"


def test_no_canned_model_answers_in_locales():
    # Fixed strings explain what happened; they never pretend to be an answer from the model.
    en = _load("en.json")
    for k, v in en.items():
        assert "Sorry, Gemini is unavailable" not in v, k
