from __future__ import annotations

import os
import subprocess
import sys
import threading

from .config import IS_VERCEL

_POWERSHELL_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

_TOAST_PS = (
    "$ErrorActionPreference = 'Stop'; "
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
    "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
    "$t = [System.Security.SecurityElement]::Escape($env:RUKA_NOTIFY_TITLE); "
    "$b = [System.Security.SecurityElement]::Escape($env:RUKA_NOTIFY_BODY); "
    "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
    "$xml.LoadXml(\"<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>\"); "
    "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
    f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_POWERSHELL_AUMID}').Show($toast)"
)


def _send_windows_toast(title: str, body: str) -> None:
    env = os.environ.copy()
    env["RUKA_NOTIFY_TITLE"] = str(title or "PROJECT RUKA")[:120]
    env["RUKA_NOTIFY_BODY"] = str(body or "")[:240]
    try:
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                _TOAST_PS,
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def notify_desktop(title: str, body: str) -> None:
    """Fire a non-blocking native Windows toast notification (safe no-op on CI/Vercel/non-Windows)."""
    if (
        IS_VERCEL
        or sys.platform != "win32"
        or os.environ.get("PYTEST_CURRENT_TEST")
        or os.environ.get("RUKA_DISABLE_NOTIFICATIONS") == "1"
    ):
        return
    threading.Thread(
        target=_send_windows_toast,
        args=(title, body),
        daemon=True,
        name="ruka-notify",
    ).start()
