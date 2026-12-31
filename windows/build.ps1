# Build the Astro Session Downloader installer for Windows (x64). Runs on Windows; needs Inno Setup 6
# for the last step (installed with Chocolatey if missing, as on GitHub Actions).
#
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1             the installer
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1 -StageOnly  only the app folder (no Inno Setup)
#
# Result: windows\build\Astro-Session-Downloader-Setup.exe (and the app folder in windows\build\stage)
param([string]$Build = "", [switch]$StageOnly)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Root  = Split-Path -Parent $PSScriptRoot
$Out   = Join-Path $PSScriptRoot "build"
$Stage = Join-Path $Out "stage"
$Cache = Join-Path $env:LOCALAPPDATA "astro-session-downloader-build"

# Python from python-build-standalone (astral-sh), pinned by checksum: the same release as the Mac app.
$PbsTag = "20261110"
$PbsPy  = "3.12.16"
$PbsSha = "e23fe5b16926de1d81661b1a97352e89fb167549c55a6825796ccd0f32ec7f1b"
$PbsName = "cpython-$PbsPy+$PbsTag-x86_64-pc-windows-msvc-install_only.tar.gz"

if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
New-Item -ItemType Directory -Force -Path $Stage, $Cache | Out-Null

Write-Host "Python $PbsPy"
$Tarball = Join-Path $Cache $PbsName
if (-not (Test-Path $Tarball)) {
    $Url = "https://github.com/astral-sh/python-build-standalone/releases/download/$PbsTag/" + $PbsName.Replace("+", "%2B")
    Invoke-WebRequest -Uri $Url -OutFile "$Tarball.part"
    Move-Item "$Tarball.part" $Tarball
}
if ((Get-FileHash -Algorithm SHA256 $Tarball).Hash.ToLower() -ne $PbsSha) {
    Remove-Item $Tarball
    throw "checksum mismatch: $PbsName"
}
tar -xzf $Tarball -C $Stage                 # gives $Stage\python
$Py = Join-Path $Stage "python\python.exe"

Write-Host "Packages"
# Wheels only, except proxy_tools (pywebview's, a few lines of pure Python published only as source).
& $Py -m pip install --quiet --disable-pip-version-check --no-warn-script-location --only-binary=:all: --no-binary=proxy-tools `
    -r (Join-Path $Root "requirements.txt") -r (Join-Path $PSScriptRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip failed" }
# Leave out what the downloader never uses.
$Lib = Join-Path $Stage "python\Lib"
foreach ($d in "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages\pip") {
    $p = Join-Path $Lib $d
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
Get-ChildItem -Path $Lib "site-packages" | Where-Object { $_.Name -like "pip-*" } | Remove-Item -Recurse -Force
foreach ($d in "tcl", "include") {
    $p = Join-Path $Stage "python\$d"
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}

Write-Host "The downloader and the tray icon"
$App = Join-Path $Stage "app"
New-Item -ItemType Directory -Force -Path $App | Out-Null
Copy-Item -Recurse (Join-Path $Root "asd") (Join-Path $App "asd")
Copy-Item -Recurse (Join-Path $PSScriptRoot "asdwin") (Join-Path $App "asdwin")
Get-ChildItem -Path $App -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
# Python finds app\ through a .pth file (the login entry can't set PYTHONPATH).
Set-Content -Path (Join-Path $Stage "python\Lib\site-packages\astro-session-downloader.pth") -Value "..\..\..\app" -Encoding ascii
& $Py -m compileall -q $App | Out-Null
Copy-Item (Join-Path $PSScriptRoot "icon.ico") (Join-Path $Stage "icon.ico")
Copy-Item (Join-Path $PSScriptRoot "msix\Assets\Square150x150Logo.png") (Join-Path $Stage "alert-icon.png")    # beside the alerts
Copy-Item (Join-Path $Root "config.example.toml") (Join-Path $Stage "config.example.toml")
if (Test-Path (Join-Path $Root "LICENSE")) { Copy-Item (Join-Path $Root "LICENSE") (Join-Path $Stage "LICENSE.txt") }
if (Test-Path (Join-Path $Root "THIRD-PARTY-NOTICES.txt")) { Copy-Item (Join-Path $Root "THIRD-PARTY-NOTICES.txt") $Stage }

$Version = (Get-Content (Join-Path $PSScriptRoot "VERSION")).Trim()
if (-not $Build) { $Build = (git -C $Root rev-list --count HEAD 2>$null) }
if (-not $Build) { $Build = "1" }
Set-Content -Path (Join-Path $Stage "VERSION") -Value $Version -Encoding ascii
Set-Content -Path (Join-Path $Stage "BUILD") -Value "$Build".Trim() -Encoding ascii

# Check it works before packing it.
& $Py -s -B -c "import asd.__main__, asd.web, asd.engine, asd.grade, numpy, asdwin.tray, asdwin.window, smbprotocol, spnego, cryptography, pystray, PIL, webview, clr; print('imports OK, downloader', asd.__version__)"
if ($LASTEXITCODE -ne 0) { throw "the bundled Python can't import everything" }
& $Py -s -B -m asdwin.tray --check
if ($LASTEXITCODE -ne 0) { throw "the tray menu check failed" }
if ($StageOnly) { Write-Host "Built the app folder in $Stage"; exit 0 }

Write-Host "Installer"
$Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $Iscc)) {
    choco install innosetup --version=6.7.4 -y --no-progress | Out-Null    # 6: installer.iss and the path above are for Inno Setup 6
}
& $Iscc /Q "/DAppVersion=$Version" "/DStage=$Stage" "/O$Out" (Join-Path $PSScriptRoot "installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
$Exe = Join-Path $Out "Astro-Session-Downloader-Setup.exe"
$Hash = (Get-FileHash -Algorithm SHA256 $Exe).Hash.ToLower()
Write-Host "Built $Exe ($([math]::Round((Get-Item $Exe).Length / 1MB)) MB), version $Version build $Build, SHA-256 $Hash"
