# Building the Windows installer

Use Windows x64, Python 3.13 x64 with pip on PATH, Git and Inno Setup 6.7.4.
Run from the repository root in PowerShell with a clean checkout.

```powershell
.\packaging\windows\build.ps1 -Compiler 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

The script downloads the official embedded CPython distribution, verifies its
SHA-256 and installs binary wheels constrained by requirements.lock. Only app
and static from Git HEAD are exported alongside the launchers, AI lockfile,
runtime and checksum-verified uv executable. Interactive setup offers an AI
download. Keep the task unchecked for a DSP-only smoke test.
Each run creates a fresh staging directory under outputs. Run one build at a
time. The unsigned result is outputs/release/Project-Ruka-Setup.exe.

Install in a disposable Windows profile with port 8000 free. Uncheck the
launch option at the end. From the repository root run

```powershell
$test = (Resolve-Path packaging/windows/smoke.py).Path
Push-Location "$env:LOCALAPPDATA\Programs\Project Ruka"
try { & .\runtime\python.exe -B $test } finally { Pop-Location }
```

Check the desktop window with WebView2 installed and port 18762 free.
From the installed folder, run

```powershell
$p = Start-Process -FilePath .\runtime\pythonw.exe -ArgumentList '-B desktop.pyw --check' -PassThru -Wait
Get-Content .\desktop-check.log
if ($p.ExitCode) { throw "Desktop test failed" }
```

Confirm that the log shows the expected interpreter, Studio loaded and
Server stopped True. Repeat with the AI environment installed. Check the
Start and desktop shortcuts manually and uninstall via Windows Settings.
Before public distribution review third-party redistribution terms, including
the bundled FFmpeg binary, and sign the installer. Keep build output out of Git.
