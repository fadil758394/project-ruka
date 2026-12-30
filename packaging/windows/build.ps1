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
Copy-Item "$PSScriptRoot\launch.py" $stage
& "$stage\runtime\python.exe" -B -c "from app.main import app; import scipy.signal, soundfile; print(app.title)"
if ($LASTEXITCODE) { throw "Runtime smoke test failed" }
& $Compiler "/DStage=$stage" "$PSScriptRoot\setup.iss"
if ($LASTEXITCODE) { throw "Installer build failed" }
