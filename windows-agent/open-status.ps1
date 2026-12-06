$ErrorActionPreference = 'Stop'
$aiRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$url = 'http://127.0.0.1:8766/'
$ready = $false
try {
    $value = Invoke-RestMethod -Uri ($url + 'api/status') -TimeoutSec 3
    $ready = $null -ne $value.profiles -and $null -ne $value.gpus
} catch {}
if (-not $ready) {
    if (Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Port8766 används av en annan tjänst eller statusservern svarar inte.'
    }
    Start-Process -FilePath (Join-Path $aiRoot 'runtime\Scripts\python.exe') -ArgumentList ('"' + (Join-Path $PSScriptRoot 'live_status.py') + '"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 200
        try {
            $value = Invoke-RestMethod -Uri ($url + 'api/status') -TimeoutSec 2
            if ($null -ne $value.profiles) { $ready = $true; break }
        } catch {}
    }
}
if (-not $ready) { throw 'Statusservern kunde inte startas. Se windows-agent\live_status.py.' }
Start-Process $url
