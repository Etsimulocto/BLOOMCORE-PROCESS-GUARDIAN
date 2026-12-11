# =============================================================================
# BLOOMCORE PROCESS GUARDIAN
# File: build_windows.ps1
# Purpose: Build local desktop EXE, icon and desktop shortcut.
# Requires Windows PowerShell 5.1 and Python 3.10+.
# Does not enable startup unless -EnableStartup is explicitly passed.
# =============================================================================
param([switch]$EnableStartup, [switch]$SkipDesktopShortcut)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== BloomCore Guardian Windows Build ===" -ForegroundColor Cyan
python --version
if ($LASTEXITCODE -ne 0) { throw "Python is not available on PATH." }

python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
python -m pip install "pyinstaller>=6,<7" "pillow>=10,<13"
if ($LASTEXITCODE -ne 0) { throw "Packaging dependency installation failed." }

python tools\build_icon.py
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }

# --onedir: predictable launching; --windowed: no PowerShell window.
python -m PyInstaller --noconfirm --clean --onedir --windowed --name BloomCoreGuardian --icon "assets\guardian.ico" --add-data "assets\guardian.ico;assets" app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$exe = Join-Path $PSScriptRoot "dist\BloomCoreGuardian\BloomCoreGuardian.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "Built EXE not found." }
$ws = New-Object -ComObject WScript.Shell

if (-not $SkipDesktopShortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $link = $ws.CreateShortcut((Join-Path $desktop "BloomCore Guardian.lnk"))
    $link.TargetPath = $exe
    $link.WorkingDirectory = Split-Path $exe
    $link.IconLocation = "$exe,0"
    $link.Description = "BloomCore Process Guardian - read-only system monitor"
    $link.Save()
    Write-Host "Desktop shortcut created." -ForegroundColor Green
}

if ($EnableStartup) {
    $startup = [Environment]::GetFolderPath("Startup")
    $link = $ws.CreateShortcut((Join-Path $startup "BloomCore Guardian.lnk"))
    $link.TargetPath = $exe
    $link.WorkingDirectory = Split-Path $exe
    $link.IconLocation = "$exe,0"
    $link.Save()
    Write-Host "Startup shortcut created at your request." -ForegroundColor Green
}
Write-Host ""
Write-Host "Build complete: $exe" -ForegroundColor Green
Write-Host "No system processes or services were altered."
Write-Host "Unsigned local EXEs may trigger Windows SmartScreen."
