# Freyja - builds the Windows installer  installer\Output\Freyja-Setup-<version>.exe
#
# Run it from build-installer.cmd (double-click). It:
#   1. downloads the official embeddable Python from python.org (no Python needed on the customer's PC)
#   2. installs Freyja's packages into it (fastapi, uvicorn, pydantic, cryptography)
#   3. copies Freyja's files (no data, no databases, no customer files)
#   4. compiles installer\freyja.iss with Inno Setup (installed with winget if missing)
#
# Everything it downloads goes into installer\build\ (ignored by git).

param(
  [string]$PythonVersion = "3.13.5"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"            # makes Invoke-WebRequest 10x faster
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root   = Split-Path -Parent $Here
$Build  = Join-Path $Here "build"
$Py     = Join-Path $Build "python"
$App    = Join-Path $Build "freyja"
$Cache  = Join-Path $Build "downloads"

function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }

# The version comes from the code, so the installer can never disagree with the app.
$Version = (Select-String -Path (Join-Path $Root "backend\core.py") -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Freyja $Version - Python $PythonVersion"

New-Item -ItemType Directory -Force -Path $Build, $Cache | Out-Null

# ---------- 1. Python ----------
Step "Python $PythonVersion (embeddable, 64-bit)"
$zip = Join-Path $Cache "python-$PythonVersion-embed-amd64.zip"
if (-not (Test-Path $zip)) {
  Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -OutFile $zip -UseBasicParsing
}
if (Test-Path $Py) { Remove-Item -Recurse -Force $Py }
Expand-Archive $zip -DestinationPath $Py
# Let the embedded Python see its own site-packages (it ignores them by default).
$pth = Get-ChildItem $Py -Filter "python*._pth" | Select-Object -First 1
$short = $pth.BaseName                               # python313
@("$short.zip", ".", "Lib\site-packages", "import site") | Set-Content -Encoding ascii $pth.FullName

# ---------- 2. packages ----------
Step "Packages"
$getpip = Join-Path $Cache "get-pip.py"
if (-not (Test-Path $getpip)) { Invoke-WebRequest "https://bootstrap.pypa.io/get-pip.py" -OutFile $getpip -UseBasicParsing }
& "$Py\python.exe" $getpip --no-warn-script-location -q
if ($LASTEXITCODE) { throw "get-pip failed" }
& "$Py\python.exe" -m pip install --no-warn-script-location -q -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE) { throw "pip install failed" }
# pip itself is not needed on the customer's PC
$ErrorActionPreference = "Continue"
& "$Py\python.exe" -m pip uninstall -y -q pip setuptools wheel *> $null
$ErrorActionPreference = "Stop"
Get-ChildItem $Py -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Remove-Item -Recurse -Force (Join-Path $Py "Scripts") -ErrorAction SilentlyContinue
# Quick check that everything imports
& "$Py\python.exe" -c "import fastapi, uvicorn, pydantic, cryptography; print('packages ok')"
if ($LASTEXITCODE) { throw "the packages do not import" }

# ---------- 3. Freyja's files ----------
Step "Freyja files"
if (Test-Path $App) { Remove-Item -Recurse -Force $App }
New-Item -ItemType Directory -Force -Path $App | Out-Null
Copy-Item (Join-Path $Root "launcher.py"), (Join-Path $Root "LICENSE"), (Join-Path $Root "COPYRIGHT"),
          (Join-Path $Root "README.md"), (Join-Path $Root "requirements.txt") $App
Copy-Item -Recurse (Join-Path $Root "docs") $App
New-Item -ItemType Directory -Force -Path "$App\backend", "$App\frontend" | Out-Null
Copy-Item (Join-Path $Root "backend\*.py"), (Join-Path $Root "backend\*.sql") "$App\backend"
Copy-Item -Recurse (Join-Path $Root "frontend\*") "$App\frontend"
New-Item -ItemType Directory -Force -Path "$App\website" | Out-Null
Copy-Item (Join-Path $Root "website\freyja-mailbox.php"), (Join-Path $Root "website\freyja-block.html"), (Join-Path $Root "website\READ-ME.txt") "$App\website"
# never ship: the old background picture, caches, any data
Remove-Item -Force "$App\frontend\design\background.jpg" -ErrorAction SilentlyContinue
Get-ChildItem $App -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
# Freyja starts on the embedded Python before it is packed
Step "Smoke test"
$env:FREYJA_INI = Join-Path $Build "smoke.ini"
$smokeData = Join-Path $Build "smoke-data"
if (Test-Path $smokeData) { Remove-Item -Recurse -Force $smokeData }
# UTF-8: the path may hold accents (C:\Users\Clement)
[IO.File]::WriteAllText($env:FREYJA_INI, "[freyja]`r`nmode = local`r`nport = 8765`r`ndata = $smokeData`r`n", (New-Object Text.UTF8Encoding $false))
$smokeLog = Join-Path $Build "smoke.log"
$p = Start-Process -FilePath "$Py\python.exe" -ArgumentList "`"$App\launcher.py`" run" -PassThru -WindowStyle Hidden `
       -RedirectStandardOutput "$smokeLog.out" -RedirectStandardError $smokeLog
$ok = $false
for ($i = 0; $i -lt 120 -and -not $ok; $i++) {         # up to 60 s: the first start compiles everything
  if ($p.HasExited) { break }
  Start-Sleep -Milliseconds 500
  try { $ok = (Invoke-WebRequest "http://127.0.0.1:8765/api/version" -UseBasicParsing).Content -match "Freyja" } catch {}
}
Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
Remove-Item Env:\FREYJA_INI
Remove-Item -Recurse -Force $smokeData, (Join-Path $Build "smoke.ini") -ErrorAction SilentlyContinue
if (-not $ok) {
  Write-Host "What Freyja said:" -ForegroundColor Yellow
  if (Test-Path $smokeLog) { Get-Content $smokeLog -Tail 30 }
  throw "Freyja did not start on the embedded Python (full log: $smokeLog)"
}
Write-Host "Freyja starts: ok"

# ---------- 4. Inno Setup ----------
Step "Installer"
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
  Write-Host "Inno Setup is not installed - installing it with winget (free, about 1 minute)..."
  winget install --id JRSoftware.InnoSetup -e --accept-package-agreements --accept-source-agreements
  $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $iscc) { throw "Install Inno Setup 6 from https://jrsoftware.org/isdl.php and run this again" }
}
& $iscc "/DAppVersion=$Version" (Join-Path $Here "freyja.iss")
if ($LASTEXITCODE) { throw "Inno Setup failed" }

$exe = Join-Path $Here "Output\Freyja-Setup-$Version.exe"
Write-Host ""
Write-Host "Done: $exe" -ForegroundColor Green
Write-Host ("Size: {0:N0} MB" -f ((Get-Item $exe).Length / 1MB))
