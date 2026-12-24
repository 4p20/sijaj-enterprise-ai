#Requires -Version 5.1
# Optional Secondary Desktop Wrapper Bundler (Creates Native-Like Frameless Windows Shortcut)
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$StartScript = Join-Path $RepoRoot "scripts\start-gateway.ps1"
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopDir "SIYAJ Enterprise AI.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "powershell.exe"
$Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$StartScript`""
$Shortcut.WorkingDirectory = $RepoRoot
$Shortcut.Description = "SIYAJ Enterprise Local AI Gateway"
$Shortcut.Save()

Write-Host "[SIYAJ] Desktop app launcher created at: $ShortcutPath" -ForegroundColor Green
