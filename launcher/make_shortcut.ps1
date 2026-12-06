# Creates the GeoCase.lnk launcher shortcut in the project root.
# Kept ASCII-only: Windows PowerShell 5.1 reads BOM-less files as ANSI,
# so Cyrillic here would turn into mojibake.
#
# Run:  powershell -ExecutionPolicy Bypass -File launcher\make_shortcut.ps1

$ErrorActionPreference = 'Stop'

$launcherDir = $PSScriptRoot
$rootDir = Split-Path -Parent $launcherDir

$target = Join-Path $launcherDir 'start.bat'
$icon = Join-Path $launcherDir 'geocase.ico'
$shortcutPath = Join-Path $rootDir 'GeoCase.lnk'

if (-not (Test-Path $target)) { throw "Missing launcher script: $target" }
if (-not (Test-Path $icon)) { throw "Missing icon: $icon (run make_icon.py first)" }

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $launcherDir
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = 'GeoCase: start backend and frontend'
# 7 = minimized: server windows carry the logs, the launcher itself is noise.
$shortcut.WindowStyle = 7
$shortcut.Save()

Write-Host "Shortcut created: $shortcutPath"
