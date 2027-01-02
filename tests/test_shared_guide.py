import shutil

import numpy as np
import pytest
import soundfile as sf

from tools.shared_guide import prepare


@pytest.mark.skipif(not shutil.which("node"), reason="Owner pitch worker requires Node.js")
def test_private_extras_are_opt_in_and_use_only_timed_text_and_note_data(tmp_path):
    sr = 16000
    tone = 0.2 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)
    sf.write(tmp_path / "vocals.wav", tone, sr)
    (tmp_path / "lyrics.lrc").write_text("[by:private]\n[00:00.00]Test caption\nprivate", encoding="utf8")
    (tmp_path / "lyrics.offset").write_text("0.5")
    assert prepare(tmp_path, False, False) == {}
    assert prepare(tmp_path, True, False) == {"lrc": "[00:00.00]Test caption", "lrc_offset": 0.5}
    data = prepare(tmp_path, False, True)
    assert set(data) == {"guide_v1"}
    assert data["guide_v1"][0][2] == 69
    assert data["guide_v1"][0][1] >= 900
    assert prepare(tmp_path, True, True)["guide_v1"] == data["guide_v1"]


def test_missing_stems_and_untimed_metadata_are_not_shared(tmp_path):
    (tmp_path / "lyrics.lrc").write_text("[ar:owner]")
    assert prepare(tmp_path, True, True) == {}
