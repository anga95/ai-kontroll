param([switch]$Once)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$statusPath = Join-Path $root 'cpu-latest.json'
[System.Reflection.Assembly]::LoadFrom('C:\Program Files (x86)\FanControl\LibreHardwareMonitorLib.dll') | Out-Null
$computer = [LibreHardwareMonitor.Hardware.Computer]::new()
$computer.IsCpuEnabled = $true
try {
    $computer.Open()
    do {
        $temperatures = foreach ($hardware in $computer.Hardware) {
            $hardware.Update()
            foreach ($sensor in $hardware.Sensors) {
                if ($sensor.SensorType -eq 'Temperature' -and $null -ne $sensor.Value -and $sensor.Name -notlike '*Distance*') {
                    [pscustomobject]@{Name=$sensor.Name;Identifier=$sensor.Identifier.ToString();Celsius=[double]$sensor.Value}
                }
            }
        }
        $reading = [pscustomobject]@{
            Timestamp=(Get-Date).ToUniversalTime().ToString('o')
            ProcessId=$PID
            Elevated=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
            Temperatures=@($temperatures)
            MaximumCelsius=($temperatures.Celsius | Measure-Object -Maximum).Maximum
        }
        $reading | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath ($statusPath + '.tmp') -Encoding utf8
        # Windows readers can briefly hold the destination without delete sharing.
        # Keep atomic replacement and retry a bounded time; never publish a partial JSON file.
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            try {
                [System.IO.File]::Move(($statusPath + '.tmp'), $statusPath, $true)
                break
            } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
                if ($attempt -eq 19) { throw }
                Start-Sleep -Milliseconds 50
            }
        }
        if ($Once) {
            $computer.GetReport() | Set-Content -LiteralPath (Join-Path $root 'cpu-report.txt')
            break
        }
        if (-not $temperatures) { throw 'No readable CPU temperature sensors.' }
        Start-Sleep -Seconds 1
    } while (-not (Test-Path -LiteralPath (Join-Path $root 'stop-cpu-monitor')))
} catch {
    [pscustomobject]@{Timestamp=(Get-Date).ToUniversalTime().ToString('o');Error=$_.Exception.Message} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath
    $computer.GetReport() | Set-Content -LiteralPath (Join-Path $root 'cpu-report.txt')
    exit 1
} finally {
    $computer.Close()
}
