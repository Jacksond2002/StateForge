param(
    [string]$Version = "",
    [switch]$SkipInstaller,
    [switch]$InstallTools
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

$script:PythonRunner = @("py", "-3")
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    $script:PythonRunner = @("python")
}

function Invoke-StateForgePython {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Arguments)
    $exe = $script:PythonRunner[0]
    $prefix = @()
    if ($script:PythonRunner.Count -gt 1) {
        $prefix = $script:PythonRunner[1..($script:PythonRunner.Count - 1)]
    }
    & $exe @prefix @Arguments
}

function Read-StateForgeVersion {
    $value = Invoke-StateForgePython -c "from version import APP_VERSION; print(APP_VERSION)"
    if (-not $value) { throw "Could not read APP_VERSION from version.py" }
    return $value.Trim()
}

function Find-Iscc {
    $candidates = @()
    if ($env:ISCC) { $candidates += $env:ISCC }
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe") }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe") }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe") }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return (Resolve-Path $candidate).Path }
    }
    return $null
}

function Try-Install-InnoSetup {
    if (-not $InstallTools) { return }
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id JRSoftware.InnoSetup -e --silent --accept-source-agreements --accept-package-agreements
        return
    }
    if (Get-Command choco -ErrorAction SilentlyContinue) {
        choco install innosetup -y
        return
    }
}

if (-not $Version) {
    $Version = Read-StateForgeVersion
}

Write-Host "StateForge release build v$Version" -ForegroundColor Cyan

Write-Host "Installing/updating Python build dependencies..."
Invoke-StateForgePython -m pip install --upgrade pip
Invoke-StateForgePython -m pip install -r requirements.txt pyinstaller

Write-Host "Cleaning previous PyInstaller output..."
if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }
New-Item -ItemType Directory -Force -Path "artifacts" | Out-Null

Write-Host "Building dist\StateForge\StateForge.exe..."
Invoke-StateForgePython -m PyInstaller --clean --noconfirm StateForge.spec

$ExePath = Join-Path $RepoRoot "dist\StateForge\StateForge.exe"
if (-not (Test-Path $ExePath)) {
    throw "PyInstaller did not create $ExePath"
}

if ($SkipInstaller) {
    Write-Host "Skipping Inno Setup installer build." -ForegroundColor Yellow
    exit 0
}

$Iscc = Find-Iscc
if (-not $Iscc) {
    Try-Install-InnoSetup
    $Iscc = Find-Iscc
}
if (-not $Iscc) {
    throw "Inno Setup 6 compiler not found. Install Inno Setup or run with -InstallTools."
}

Write-Host "Building installer with Inno Setup..."
$Artifacts = Resolve-Path "artifacts"
& $Iscc "/DMyAppVersion=$Version" "/O$Artifacts" "packaging\StateForge.iss"

$Installer = Join-Path $Artifacts "StateForgeSetup-$Version.exe"
if (-not (Test-Path $Installer)) {
    throw "Expected installer was not created: $Installer"
}

Write-Host ""
Write-Host "Release installer ready:" -ForegroundColor Green
Write-Host $Installer
Write-Host ""
Write-Host "Drag this EXE into Discord or upload it to GitHub Releases."
