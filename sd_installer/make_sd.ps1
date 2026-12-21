# Assemble the SD card folder and zip from the repository (Windows PowerShell 5.1 or 7):
#   powershell -ExecutionPolicy Bypass -File sd_installer\make_sd.ps1 [-Binary path\to\hamib]
# Binary: -Binary, else daemon\out\hamib (built by `make qnx` in daemon\).
# Output: dist\hamib, dist\sd_installer\ (unzip-ready card layout), dist\sd_installer.zip.
# Never copies a hamib.conf (the user creates it on the card from hamib.conf.example).
param([string]$Binary = "")

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
if ($Binary -eq "") { $Binary = Join-Path $repo "daemon\out\hamib" }
if (-not (Test-Path $Binary) -or (Get-Item $Binary).Length -eq 0) {
    throw "binary $Binary not found: build it first (cd daemon; make qnx, or sh scripts/build_qnx.sh)"
}
$head = [System.IO.File]::ReadAllBytes((Resolve-Path $Binary)) | Select-Object -First 20
if ($head[0] -ne 0x7f -or $head[1] -ne 0x45 -or $head[2] -ne 0x4c -or $head[3] -ne 0x46) {
    throw "$Binary is not an ELF binary"
}
if ($head[4] -ne 1 -or $head[18] -ne 0x28) {
    Write-Warning "$Binary is an ELF but not 32-bit ARM; is it a host build?"
}

$dist = Join-Path $repo "dist"
$out = Join-Path $dist "sd_installer"
$zip = Join-Path $dist "sd_installer.zip"
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
if (Test-Path $zip) { Remove-Item -Force $zip }
foreach ($d in @("mod", "ha_mmi\scripts", "hamib")) {
    New-Item -ItemType Directory -Force (Join-Path $out $d) | Out-Null
}

$copies = @(
    @("sd_installer\README.txt", "README.txt"),
    @("sd_installer\mod\command.sh", "mod\command.sh"),
    @("sd_installer\mod\custom.sh", "mod\custom.sh"),
    @("sd_installer\ha_mmi\action.txt", "ha_mmi\action.txt"),
    @("sd_installer\ha_mmi\usb_eth_ids.txt", "ha_mmi\usb_eth_ids.txt"),
    @("sd_installer\ha_mmi\scripts\main.sh", "ha_mmi\scripts\main.sh"),
    @("sd_installer\ha_mmi\scripts\lib.sh", "ha_mmi\scripts\lib.sh"),
    @("sd_installer\ha_mmi\scripts\extras.sh", "ha_mmi\scripts\extras.sh"),
    @("sd_installer\hamib\hamib.conf.example", "hamib\hamib.conf.example"),
    @("daemon\deploy\start.sh", "hamib\start.sh"),
    @("daemon\conf\ha_sensors.map", "hamib\ha_sensors.map")
)
foreach ($c in $copies) {
    $src = Join-Path $repo $c[0]
    $dst = Join-Path $out $c[1]
    # The unit's ksh needs LF line endings: refuse files with CR (e.g. a checkout with autocrlf).
    $bytes = [System.IO.File]::ReadAllBytes($src)
    if ($c[1] -notlike "*.txt" -and $c[1] -notlike "*.example" -and ($bytes -contains 13)) {
        throw "$src has CR line endings; check out the repository with LF (see .gitattributes)"
    }
    [System.IO.File]::WriteAllBytes($dst, $bytes)
}
Copy-Item -Force $Binary (Join-Path $out "hamib\hamib")
if ((Resolve-Path $Binary).Path -ne (Join-Path $dist "hamib")) {
    Copy-Item -Force $Binary (Join-Path $dist "hamib")
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
# .NET 4.6.1+ writes "/" separators, so the zip also unpacks correctly outside Windows.
[System.IO.Compression.ZipFile]::CreateFromDirectory($out, $zip)
Write-Output "card folder: $out"
Write-Output "zip: $zip"
Get-ChildItem $dist | Format-Table Name, Length -AutoSize
