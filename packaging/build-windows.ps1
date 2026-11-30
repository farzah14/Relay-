param(
    [string]$Version = $(if ($env:RELAY_VERSION) { $env:RELAY_VERSION } else { '0.8.0' }),
    [string]$Python = 'python',
    [string]$Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
)
$ErrorActionPreference = 'Stop'
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw 'Version must contain three numeric components.' }
if (-not (Test-Path -LiteralPath $Iscc)) {
    $compiler = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if (-not $compiler) { throw 'Inno Setup 6.3 or later is required; supply -Iscc with the path to ISCC.exe.' }
    $Iscc = $compiler.Source
}
$pythonCommand = Get-Command $Python -ErrorAction Stop
$Iscc = (Resolve-Path -LiteralPath $Iscc).Path
$compiler = (Get-Item -LiteralPath $Iscc).VersionInfo
if ([version]::new($compiler.FileMajorPart, $compiler.FileMinorPart) -lt [version]'6.3') {
    throw 'Inno Setup 6.3 or later is required; supply -Iscc with the path to ISCC.exe.'
}
$project = Split-Path -Parent $PSScriptRoot
$work = Join-Path ([IO.Path]::GetTempPath()) ("relay-windows-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
try {
    Push-Location $project
    & $pythonCommand.Source -c 'import struct,sys; assert sys.version_info[:2] == (3,12) and struct.calcsize(''P'') == 8, ''Python 3.12 x64 required'''
    if ($LASTEXITCODE -ne 0) { throw "Python check failed: $LASTEXITCODE" }
    & $pythonCommand.Source -m PyInstaller --noconfirm --name Relay-Desktop --onedir --console --noupx `
        --distpath "$work\bundle" --workpath "$work\build" --specpath "$work" `
        --paths "$project\companion" --add-data "${project}\web:web" --hidden-import windows_input `
        --exclude-module x11_input --exclude-module wayland_input "$project\companion\browser.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed: $LASTEXITCODE" }
    New-Item -ItemType Directory -Path "$work\output" | Out-Null
    & $Iscc "/DRelayVersion=$Version" "/DBundleDir=$work\bundle\Relay-Desktop" "/O$work\output" packaging/relay-desktop.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed: $LASTEXITCODE" }
    $installer = Join-Path $work 'output\Relay-Desktop-Windows-x64-Setup.exe'
    $digest = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    $target = Join-Path $project "dist\$Version"
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Copy-Item -LiteralPath $installer -Destination $target -Force
    [IO.File]::WriteAllText((Join-Path $target 'SHA256SUMS-windows.txt'), "$digest  Relay-Desktop-Windows-x64-Setup.exe`n", [Text.Encoding]::ASCII)
} finally {
    Pop-Location
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
