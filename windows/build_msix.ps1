# Build Astro Session Downloader as an MSIX package (x64), for the Microsoft Store. Runs on Windows with the
# Windows SDK (GitHub's windows-latest has it). Uses build.ps1 -StageOnly for the bundled Python and asdwin.
# Laid out like Astro Plan Sender's build_msix.ps1, so the suite's Store apps match.
#
#   powershell -ExecutionPolicy Bypass -File windows\build_msix.ps1                 # for the Store (unsigned)
#   powershell -ExecutionPolicy Bypass -File windows\build_msix.ps1 -TestSign       # signed with a throwaway
#                                                                                   # test certificate (.cer beside it)
# The defaults are the app's Store identity (Partner Center → Product management → Product identity).
#
# Result: windows\build\Astro-Session-Downloader.msix. With -TestSign that one is signed with the test certificate
# (Astro-Session-Downloader-test.cer), and Astro-Session-Downloader-Store.msix is the unsigned copy to upload.
param(
    [string]$Name = "AstroImagingTools.AstroSessionDownloader",
    [string]$Publisher = "CN=12002DEA-96D2-4923-89C1-DE1926B30977",
    [string]$PublisherDisplay = "Astro Imaging Tools",
    [string]$Build = "",
    [switch]$TestSign
)
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Out = Join-Path $Here "build"

& (Join-Path $Here "build.ps1") -StageOnly -Build $Build
if ($LASTEXITCODE -ne 0) { throw "build.ps1 failed" }
$Stage = Join-Path $Out "stage"

# The entry point, "Astro Session Downloader.exe" (launcher\Launcher.cs), with the C# compiler that comes with Windows.
$Csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $Csc)) { throw "csc.exe not found: needs .NET Framework 4 (part of Windows 10 and 11)" }
& $Csc /nologo /optimize /target:winexe /platform:x64 /reference:System.Core.dll `
    "/win32icon:$(Join-Path $Here 'icon.ico')" "/out:$(Join-Path $Stage 'Astro Session Downloader.exe')" (Join-Path $Here "launcher\Launcher.cs")
if ($LASTEXITCODE -ne 0) { throw "csc failed" }

# The package's own files beside the app: manifest and logos.
$Version = (Get-Content (Join-Path $Here "VERSION")).Trim()
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "VERSION must be a.b.c, got $Version" }
$Manifest = (Get-Content -Raw (Join-Path $Here "msix\AppxManifest.xml")).
    Replace("@NAME@", $Name).Replace("@PUBLISHER@", $Publisher).
    Replace("@PUBLISHER_DISPLAY@", $PublisherDisplay).Replace("@VERSION@", "$Version.0")
Set-Content -Path (Join-Path $Stage "AppxManifest.xml") -Value $Manifest -Encoding utf8
Copy-Item -Recurse -Force (Join-Path $Here "msix\Assets") (Join-Path $Stage "Assets")

$Kit = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Recurse -Filter makeappx.exe |
    Where-Object { $_.FullName -match '\\x64\\' } | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $Kit) { throw "makeappx.exe not found: install the Windows SDK" }
$Msix = Join-Path $Out "Astro-Session-Downloader.msix"
& $Kit.FullName pack /o /d $Stage /p $Msix | Select-String -Pattern "^MakeAppx : (error|warning)|Package creation" | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) { throw "makeappx failed" }

if ($TestSign) {
    Copy-Item $Msix (Join-Path $Out "Astro-Session-Downloader-Store.msix")      # the unsigned copy, for the Store
    # A throwaway self-signed certificate whose subject matches the manifest's Publisher. Only for test installs:
    # the PC must trust Astro-Session-Downloader-test.cer (Local Machine → Trusted People) to install it. Its subject
    # is the Store's publisher ID, but it is a throwaway certificate: only the Store's own signature is trusted elsewhere.
    $Cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Publisher -CertStoreLocation Cert:\CurrentUser\My `
        -KeyUsage DigitalSignature -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
    Export-Certificate -Cert $Cert -FilePath (Join-Path $Out "Astro-Session-Downloader-test.cer") | Out-Null
    $Pfx = Join-Path $env:TEMP "asd-test.pfx"
    $Pw = ConvertTo-SecureString -String ([guid]::NewGuid().ToString()) -Force -AsPlainText
    Export-PfxCertificate -Cert $Cert -FilePath $Pfx -Password $Pw | Out-Null
    $SignTool = Join-Path $Kit.DirectoryName "signtool.exe"
    & $SignTool sign /fd SHA256 /f $Pfx /p ([Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($Pw))) $Msix
    if ($LASTEXITCODE -ne 0) { throw "signtool failed" }
    Remove-Item $Pfx
    Remove-Item "Cert:\CurrentUser\My\$($Cert.Thumbprint)"
}
$Hash = (Get-FileHash -Algorithm SHA256 $Msix).Hash.ToLower()
Write-Host "Built $Msix ($([math]::Round((Get-Item $Msix).Length / 1MB)) MB), version $Version.0, SHA-256 $Hash"
