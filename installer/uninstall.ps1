# PiP-Wisp uninstaller. Removes the program, the Start menu shortcut and the Installed apps entry.

$ErrorActionPreference = 'SilentlyContinue'
$dest = Join-Path $env:LOCALAPPDATA 'PiP-Wisp'

Get-Process -Name 'PiP-Wisp' | Stop-Process -Force
Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Programs')) 'PiP-Wisp.lnk') -Force
Remove-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PiP-Wisp' -Recurse -Force

# This script lives inside the folder it removes, so a helper process deletes the folder after it exits.
$cleanup = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '$dest' -Recurse -Force"
Start-Process -FilePath 'powershell' -WindowStyle Hidden -ArgumentList @('-NoProfile', '-Command', $cleanup)
