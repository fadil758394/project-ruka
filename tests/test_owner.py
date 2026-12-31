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


def test_legacy_code_preserves_expiry_and_revokes_both_objects(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock
    from tools import invite_codes

    monkeypatch.setattr(friends, "KEYS", tmp_path)
    monkeypatch.setattr(friends, "require_owner", lambda: None)
    client = object.__new__(friends.Library)
    client.base = "https://unkvbzkhjlcacervpcpw.supabase.co/storage/v1"
    client.headers = {}
    client.check = Mock()
    client.request = Mock()
    client.sign = Mock(return_value="private-catalog")
    group = "b" * 32
    path = tmp_path / f"invite-{group}.json"
    expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    path.write_text(json.dumps({"count": 2, "expires": expiry}))
    with patch.object(friends.httpx, "post", return_value=SimpleNamespace(is_success=True)) as upload:
        _, code = client.copy_code(group)
        assert len(code) == 24 and code.startswith("RUKA-")
        assert client.copy_code(group) == (group, code)
        assert upload.call_count == 1
        assert b"private-catalog" not in upload.call_args.kwargs["content"]
        assert invite_codes.filename(code) in upload.call_args.args[0]
        assert 0 < client.sign.call_args.args[1] <= 3600
        assert json.loads(path.read_text())["expires"] == expiry
    client.revoke(group)
    assert not path.exists()
    assert [call.args[1] for call in client.request.call_args_list] == [
        "/object/ruka-friends", "/object/ruka-codes"]
