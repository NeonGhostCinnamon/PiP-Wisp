# PiP-Wisp installer. Runs from the setup package (or from the payload folder).
# Installs for the current user only, so no administrator rights are needed.

$ErrorActionPreference = 'Stop'
$source = $PSScriptRoot
$dest = Join-Path $env:LOCALAPPDATA 'PiP-Wisp'
$exe = Join-Path $dest 'PiP-Wisp.exe'
$version = '2.0.0'

# Close a running copy so its files can be replaced.
Get-Process -Name 'PiP-Wisp' -ErrorAction SilentlyContinue | Stop-Process -Force

New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -LiteralPath (Join-Path $source 'PiP-Wisp.exe') -Destination $exe -Force
Copy-Item -LiteralPath (Join-Path $source 'uninstall.ps1') -Destination $dest -Force

# Start menu shortcut.
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'PiP-Wisp.lnk'))
$shortcut.TargetPath = $exe
$shortcut.WorkingDirectory = $dest
$shortcut.IconLocation = $exe
$shortcut.Description = 'Picture-in-picture for any window'
$shortcut.Save()

# Entry in Settings > Apps > Installed apps.
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PiP-Wisp'
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name 'DisplayName' -Value 'PiP-Wisp'
Set-ItemProperty -Path $key -Name 'DisplayVersion' -Value $version
Set-ItemProperty -Path $key -Name 'Publisher' -Value 'NeonGhostCinnamon'
Set-ItemProperty -Path $key -Name 'DisplayIcon' -Value $exe
Set-ItemProperty -Path $key -Name 'InstallLocation' -Value $dest
Set-ItemProperty -Path $key -Name 'UninstallString' -Value ('powershell -NoProfile -ExecutionPolicy Bypass -File "{0}"' -f (Join-Path $dest 'uninstall.ps1'))
Set-ItemProperty -Path $key -Name 'NoModify' -Value 1 -Type DWord
Set-ItemProperty -Path $key -Name 'NoRepair' -Value 1 -Type DWord

Start-Process -FilePath $exe
