# Freyja - builds the Microsoft Store package  installer\Output\Freyja-<version>.msix
#
# Run build.ps1 first (it prepares installer\build\python and installer\build\freyja).
# The package is left UNSIGNED: the Microsoft Store signs it as the publisher.
# -TestSign signs it with a throw-away certificate so it can be installed on a test PC.
#
# The identity comes from Partner Center > Freyja ERP > Product identity:
#   -IdentityName  "12345PFBProjectLTD.FreyjaERP"     (Package/Identity/Name)
#   -Publisher     "CN=1A2B3C4D-...."                  (Package/Identity/Publisher)
#   -PublisherDisplay "PFB Project ltd"
param(
  [string]$IdentityName = "PFBProjectLTD.FreyjaERP",
  [string]$Publisher = "CN=PFB Project ltd",
  [string]$PublisherDisplay = "PFB Project ltd",
  [switch]$TestSign
)
$ErrorActionPreference = "Stop"
$Here      = Split-Path -Parent $MyInvocation.MyCommand.Path
$Installer = Split-Path -Parent $Here
$Root      = Split-Path -Parent $Installer
$Build     = Join-Path $Installer "build"
$Layout    = Join-Path $Build "msix"
$Out       = Join-Path $Installer "Output"
function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }

$Version = (Select-String -Path (Join-Path $Root "backend\core.py") -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
$MsixVersion = "$Version.0"                       # the Store wants a.b.c.0
foreach ($d in "python", "freyja") {
  if (-not (Test-Path (Join-Path $Build $d))) { throw "Run installer\build.ps1 first (installer\build\$d is missing)" }
}

Step "Layout"
if (Test-Path $Layout) { Remove-Item -Recurse -Force $Layout }
New-Item -ItemType Directory -Force -Path $Layout, $Out | Out-Null
Copy-Item -Recurse (Join-Path $Build "python") $Layout
Copy-Item -Recurse (Join-Path $Build "freyja") $Layout
Copy-Item (Join-Path $Here "freyja.ini") (Join-Path $Layout "freyja\freyja.ini")
Copy-Item -Recurse (Join-Path $Here "Assets") $Layout
(Get-Content -Raw (Join-Path $Here "AppxManifest.xml")).
  Replace("@IDENTITY_NAME@", $IdentityName).Replace("@PUBLISHER@", $Publisher).
  Replace("@PUBLISHER_DISPLAY@", $PublisherDisplay).Replace("@VERSION@", $MsixVersion) |
  Set-Content -Encoding utf8 (Join-Path $Layout "AppxManifest.xml")

# The app folder is read-only once installed: compile Python now, checked by hash
# (not by file date, which the package does not keep), so start-up stays fast.
& "$Layout\python\python.exe" -m compileall -q --invalidation-mode unchecked-hash "$Layout\freyja" "$Layout\python\Lib\site-packages"
if ($LASTEXITCODE) { throw "compileall failed" }

Step "Starter (Freyja.exe)"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
foreach ($n in "Freyja", "Freyja-serve") {
  & $csc /nologo /target:winexe /optimize+ "/out:$Layout\$n.exe" (Join-Path $Here "FreyjaStub.cs")
  if ($LASTEXITCODE) { throw "csc failed" }
}

Step "Package"
$sdk = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Directory -ErrorAction SilentlyContinue |
       Where-Object { Test-Path "$($_.FullName)\x64\makeappx.exe" } | Sort-Object Name -Descending | Select-Object -First 1
if (-not $sdk) { throw "makeappx.exe not found: install the Windows 10/11 SDK" }
$makeappx = "$($sdk.FullName)\x64\makeappx.exe"
$msix = Join-Path $Out "Freyja-$Version.msix"
& $makeappx pack /o /h SHA256 /d $Layout /p $msix
if ($LASTEXITCODE) { throw "makeappx failed" }

if ($TestSign) {
  Step "Test signature"
  $cert = New-SelfSignedCertificate -Type Custom -Subject $Publisher -KeyUsage DigitalSignature `
          -FriendlyName "Freyja MSIX test" -CertStoreLocation "Cert:\CurrentUser\My" `
          -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
  $pfx = Join-Path $Build "msix-test.pfx"
  $pw = ConvertTo-SecureString -String "freyja-test" -Force -AsPlainText
  Export-PfxCertificate -Cert $cert -FilePath $pfx -Password $pw | Out-Null
  Export-Certificate -Cert $cert -FilePath (Join-Path $Out "Freyja-msix-test.cer") | Out-Null
  & "$($sdk.FullName)\x64\signtool.exe" sign /fd SHA256 /f $pfx /p "freyja-test" $msix
  if ($LASTEXITCODE) { throw "signtool failed" }
  Remove-Item $pfx
  Write-Host "To install on a test PC: trust Freyja-msix-test.cer (Local Machine > Trusted People), then open the .msix"
}

Write-Host ""
Write-Host "Done: $msix" -ForegroundColor Green
Write-Host ("Size: {0:N0} MB" -f ((Get-Item $msix).Length / 1MB))
