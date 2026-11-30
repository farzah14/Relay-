param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
$Installer = (Resolve-Path -LiteralPath $Installer).Path
$expected = (Get-Content -LiteralPath (Join-Path (Split-Path $Installer) 'SHA256SUMS-windows.txt') -Raw).Trim()
$actual = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash.ToLowerInvariant() + '  ' + (Split-Path $Installer -Leaf)
if ($expected -cne $actual) { throw 'Windows installer checksum mismatch.' }
$root = Join-Path ([IO.Path]::GetTempPath()) ("Relay test " + [guid]::NewGuid())
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Relay Desktop.lnk'
if (Test-Path -LiteralPath $shortcut) { throw 'Smoke test requires a clean account without a Relay Desktop shortcut.' }
$process = $null
try {
    $setup = Start-Process -FilePath $Installer -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', "/DIR=`"$root`"") -Wait -PassThru
    if ($setup.ExitCode -ne 0) { throw "Installer failed: $($setup.ExitCode)" }
    $exe = Join-Path $root 'Relay-Desktop.exe'
    if (-not (Test-Path -LiteralPath $exe) -or -not (Test-Path -LiteralPath $shortcut)) { throw 'Installer did not create executable and Start shortcut.' }
    $process = Start-Process -FilePath $exe -PassThru
    $deadline = (Get-Date).AddSeconds(20)
    $port = $null
    do {
        if ($process.HasExited) { throw 'Installed Relay exited before the dashboard started.' }
        $listeners = @(Get-NetTCPConnection -OwningProcess $process.Id -State Listen -ErrorAction SilentlyContinue | Where-Object LocalAddress -eq '127.0.0.1')
        foreach ($listener in $listeners) {
            try {
                $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$($listener.LocalPort)/" -TimeoutSec 2
                if ($response.Content -like '*Quit Relay*') { $port = $listener.LocalPort; break }
            } catch { }
        }
        if (-not $port) { Start-Sleep -Milliseconds 300 }
    } while (-not $port -and (Get-Date) -lt $deadline)
    if (-not $port) { throw 'Installed dashboard did not respond within 20 seconds.' }
    $js = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/app.js"
    if ($js.StatusCode -ne 200 -or $js.Headers['Content-Type'] -notlike '*javascript*') { throw 'Bundled dashboard JavaScript unavailable.' }
    try {
        $state = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/api/state" -SkipHttpErrorCheck
        if ($state.StatusCode -ne 401) { throw 'Unauthenticated state endpoint was not rejected.' }
    } catch { throw "State authorization check failed: $_" }
} finally {
    if ($process -and -not $process.HasExited) { Stop-Process -Id $process.Id -Force; $process.WaitForExit() }
    $uninstaller = Join-Path $root 'unins000.exe'
    if (Test-Path -LiteralPath $uninstaller) {
        $uninstall = Start-Process -FilePath $uninstaller -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
        if ($uninstall.ExitCode -ne 0) { throw "Uninstaller failed: $($uninstall.ExitCode)" }
        if ((Test-Path -LiteralPath (Join-Path $root 'Relay-Desktop.exe')) -or (Test-Path -LiteralPath $shortcut)) { throw 'Uninstall left the executable or shortcut.' }
    }
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
Write-Host 'Windows installer smoke test passed.'
