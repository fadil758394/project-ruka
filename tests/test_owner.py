"""No live credentials or network requests are needed for these tests."""
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from tools import friends, owner_menu


def test_denied_account_cannot_open_or_publish():
    with patch.object(friends, "is_owner", return_value=False):
        assert owner_menu.owner_menu(None) == []
        with pytest.raises(PermissionError):
            owner_menu.show_library(None)
        with pytest.raises(PermissionError):
            friends.Library()
        client = object.__new__(friends.Library)
        with pytest.raises(PermissionError):
            client.create([])
        with pytest.raises(PermissionError):
            client.revoke("a" * 32)


@pytest.mark.skipif(os.name != "nt", reason="Windows account check")
def test_enrollment_matches_process_sid_only(tmp_path, monkeypatch):
    monkeypatch.setattr(friends, "KEYS", tmp_path)
    marker = tmp_path / "owner.sid"
    sid = "S-1-5-21-100-200-300-1001"
    output = f'"machine\\owner","{sid}"'.encode()
    with patch.object(friends.subprocess, "check_output", return_value=output):
        assert not friends.is_owner()
        marker.write_text(sid)
        assert not friends.is_owner()
        (tmp_path / ".env").touch()
        assert friends.is_owner()
        marker.write_text("S-1-5-21-100-200-300-1002")
        assert not friends.is_owner()


def test_release_export_excludes_owner_modules():
    source = Path(__file__).resolve().parents[1]
    build = (source / "packaging/windows/build.ps1").read_text()
    assert "HEAD app static" in build
    assert "owner_menu" not in build and "ruka-cloud-keys" not in build
