# Assemble the SD card folder and zip from the repository (Windows PowerShell 5.1 or 7):
#   powershell -ExecutionPolicy Bypass -File sd_installer\make_sd.ps1 [-Static] [-Binary path\to\hamib]
#              [-HmiJar path\to\HamibMenu.jar | -NoHmi]
# Binary: -Binary, else daemon\out\hamib-dyn (`make qnx-dynamic` in daemon\: linked against the
# unit's libc.so.3/libsocket.so.3, no QNX code inside; the one for releases), or with -Static
# daemon\out\hamib (`make qnx`: embeds QNX libc code, for own use only).
# HMI module: -HmiJar, else hmi_module\build\HamibMenu.jar (hmi_module/build.sh; it needs your
# own converted lsd.jar, see hmi_module\README.md), or a release's HamibMenu.jar. -NoHmi makes a
# card without the module (install then skips it).
# Output: dist\hamib, dist\HamibMenu.jar, dist\sd_installer\ (unzip-ready card layout),
# dist\sd_installer.zip. Never copies a hamib.conf (the user creates it on the card from
# hamib.conf.example). The built jar is never committed: releases attach it.
param([string]$Binary = "", [switch]$Static, [string]$HmiJar = "", [switch]$NoHmi)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
Add-Type -AssemblyName System.IO.Compression.FileSystem
$how = "make qnx-dynamic, or sh scripts/build_qnx.sh dynamic"
if ($Static) {
    $how = "make qnx, or sh scripts/build_qnx.sh"
    Write-Warning "static binary (contains QNX libc code): do not publish it"
}
if ($Binary -eq "") {
    $Binary = Join-Path $repo $(if ($Static) { "daemon\out\hamib" } else { "daemon\out\hamib-dyn" })
}
if (-not (Test-Path $Binary) -or (Get-Item $Binary).Length -eq 0) {
    throw "binary $Binary not found: build it first (cd daemon; $how)"
}
$head = [System.IO.File]::ReadAllBytes((Resolve-Path $Binary)) | Select-Object -First 20
if ($head[0] -ne 0x7f -or $head[1] -ne 0x45 -or $head[2] -ne 0x4c -or $head[3] -ne 0x46) {
    throw "$Binary is not an ELF binary"
}
if ($head[4] -ne 1 -or $head[18] -ne 0x28) {
    Write-Warning "$Binary is an ELF but not 32-bit ARM; is it a host build?"
}

# The module jar holds exactly the replaced Activator and our own classes (hmi_module/build.sh).
if (-not $NoHmi) {
    if ($HmiJar -eq "") { $HmiJar = Join-Path $repo "hmi_module\build\HamibMenu.jar" }
    if (-not (Test-Path $HmiJar) -or (Get-Item $HmiJar).Length -eq 0) {
        throw "HMI module $HmiJar not found: build it (sh hmi_module/build.sh), pass -HmiJar with a release's HamibMenu.jar, or -NoHmi for a card without the module"
    }
    try { $jz = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path $HmiJar)) }
    catch { throw "$HmiJar is not a jar: $($_.Exception.Message)" }
    try { $names = @($jz.Entries | ForEach-Object { $_.FullName }) } finally { $jz.Dispose() }
    $other = @($names | Where-Object { $_ -ne "de/audi/tghu/car/hmi/Activator.class" -and -not $_.StartsWith("local/hamib/hmi/") })
    if (($names -notcontains "de/audi/tghu/car/hmi/Activator.class") -or ($names -notcontains "local/hamib/hmi/HaCarUi.class") -or $other.Count -gt 0) {
        throw "$HmiJar is not a HamibMenu.jar from hmi_module/build.sh"
    }
    Write-Output "HMI module: $HmiJar, $($names.Count) classes"
}

$dist = Join-Path $repo "dist"
$out = Join-Path $dist "sd_installer"
$zip = Join-Path $dist "sd_installer.zip"
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
if (Test-Path $zip) { Remove-Item -Force $zip }
$distJar = Join-Path $dist "HamibMenu.jar"
if (Test-Path $distJar) { Remove-Item -Force $distJar }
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
if (-not $NoHmi) {
    Copy-Item -Force $HmiJar (Join-Path $out "hamib\HamibMenu.jar")
    Copy-Item -Force $HmiJar $distJar
} else {
    Write-Output "note: card without the HMI module (-NoHmi)"
}

# .NET 4.6.1+ writes "/" separators, so the zip also unpacks correctly outside Windows.
[System.IO.Compression.ZipFile]::CreateFromDirectory($out, $zip)
Write-Output "card folder: $out"
Write-Output "zip: $zip"
Get-ChildItem $dist | Format-Table Name, Length -AutoSize
