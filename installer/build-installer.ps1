# Builds dist\PiP-Wisp-Setup.exe from dist\PiP-Wisp.exe with IExpress (included with Windows).
# Run build (PyInstaller) first: python -m PyInstaller PiP-Wisp.spec
# Usage (from the project folder): powershell -ExecutionPolicy Bypass -File installer\build-installer.ps1

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $project 'dist\PiP-Wisp.exe'
$output = Join-Path $project 'dist\PiP-Wisp-Setup.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "Missing $exe. Build the app first." }

# IExpress is picky about spaces in paths, so the work happens in the temp folder.
$work = Join-Path $env:TEMP 'pipwisp-setup-build'
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
$payload = Join-Path $work 'payload'
New-Item -ItemType Directory -Force -Path $payload | Out-Null
Copy-Item -LiteralPath $exe -Destination $payload
foreach ($file in 'install.cmd', 'install.ps1', 'uninstall.ps1') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $payload
}

$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=Install PiP-Wisp for your Windows account?
DisplayLicense=
FinishMessage=PiP-Wisp is installed. Find it in the Start menu.
TargetName=$work\PiP-Wisp-Setup.exe
FriendlyName=PiP-Wisp Setup
AppLaunched=install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[Strings]
FILE0=PiP-Wisp.exe
FILE1=install.cmd
FILE2=install.ps1
FILE3=uninstall.ps1
[SourceFiles]
SourceFiles0=$payload\
[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
%FILE3%=
"@
$sedPath = Join-Path $work 'PiP-Wisp-Setup.sed'
Set-Content -LiteralPath $sedPath -Value $sed -Encoding ascii

& iexpress.exe /N /Q $sedPath | Out-Null
$built = Join-Path $work 'PiP-Wisp-Setup.exe'
if (-not (Test-Path -LiteralPath $built)) { throw 'IExpress did not produce the setup program.' }
Copy-Item -LiteralPath $built -Destination $output -Force
Write-Host "Built $output"
