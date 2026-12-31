param([string]$Compiler = "ISCC.exe")
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\.."
$stage = "$PWD\outputs\stage-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $stage -Force | Out-Null
$zip = "$stage.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip" -OutFile $zip -UseBasicParsing
if ((Get-FileHash $zip).Hash -ne "9E35319BFFEDAB8B36AD44D8F377CB4F1733BCEC257A0B6D04D94F01486DDB38") { throw "Unexpected Python archive" }
Expand-Archive $zip "$stage\runtime"
@('python313.zip','.','Lib\site-packages','..','import site') | Set-Content -Encoding ascii "$stage\runtime\python313._pth"
python -m pip install --only-binary=:all: --no-compile --target "$stage\runtime\Lib\site-packages" -r requirements.txt -c "$PSScriptRoot\requirements.lock"
if ($LASTEXITCODE) { throw "Dependency install failed" }
git archive --format=zip -o "$stage-source.zip" HEAD app static
if ($LASTEXITCODE) { throw "Source export failed" }
Expand-Archive "$stage-source.zip" $stage
Copy-Item "$PSScriptRoot\launch.py","$PSScriptRoot\desktop.pyw","$PSScriptRoot\Ruka.ico" $stage
# Pure Python and shared .NET assets only. Both runtime locks already supply cffi and typing-extensions.
python -m pip install --no-deps --no-compile --target "$stage\desktop" -r "$PSScriptRoot\desktop.lock"
if ($LASTEXITCODE) { throw "Desktop dependency install failed" }
Copy-Item "$PSScriptRoot\setup_ai.py","$PSScriptRoot\ai.lock" $stage
$wheel = "$stage-uv.zip"
Invoke-WebRequest "https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl" -OutFile $wheel -UseBasicParsing
if ((Get-FileHash $wheel).Hash -ne "bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3") { throw "Unexpected uv archive" }
Expand-Archive $wheel "$stage-uv"
Copy-Item (Get-ChildItem "$stage-uv" -Recurse -Filter uv.exe).FullName $stage
Copy-Item (Get-ChildItem "$stage-uv" -Recurse -Directory -Filter licenses).FullName "$stage\uv-licenses" -Recurse
& "$stage\runtime\python.exe" -B -c "from app.main import app; import scipy.signal, soundfile; print(app.title)"
if ($LASTEXITCODE) { throw "Runtime smoke test failed" }
& $Compiler "/DStage=$stage" "$PSScriptRoot\setup.iss"
if ($LASTEXITCODE) { throw "Installer build failed" }
