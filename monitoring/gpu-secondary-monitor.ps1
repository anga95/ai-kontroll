param([Parameter(Mandatory=$true)][string]$RunDirectory)
$ErrorActionPreference='Stop'
$outputPath=Join-Path $RunDirectory 'gpu-secondary-telemetry.jsonl'
$jobPath=Join-Path $RunDirectory 'job.json'
$gpuUuidByName=@{}
$inventory = & nvidia-smi --query-gpu=name,uuid --format=csv,noheader
if ($LASTEXITCODE -ne 0) { throw 'Could not read NVIDIA GPU inventory' }
foreach ($row in ($inventory | ConvertFrom-Csv -Header Name,Uuid)) {
    $gpuUuidByName.Add($row.Name.Trim(), $row.Uuid.Trim())
}
if ($gpuUuidByName.Count -ne 2) { throw 'Expected two distinct NVIDIA GPU models' }
[System.Reflection.Assembly]::LoadFrom('C:\Program Files (x86)\FanControl\LibreHardwareMonitorLib.dll') | Out-Null
$sensorComputer=[LibreHardwareMonitor.Hardware.Computer]::new()
$sensorComputer.IsGpuEnabled=$true
try {
    $sensorComputer.Open()
    do {
        # ReadAllText closes before JSON parsing; do not hold a job writer's file open.
        $jobText=[System.IO.File]::ReadAllText($jobPath)
        $job=$jobText | ConvertFrom-Json
        if ($job.finishedAt) { break }
        $rows=@(foreach($hardware in $sensorComputer.Hardware) {
            if (-not $gpuUuidByName.ContainsKey($hardware.Name)) { throw "Unexpected GPU sensor identity: $($hardware.Name)" }
            $hardware.Update()
            $sensors=@(foreach($sensor in $hardware.Sensors) {
                if ($sensor.SensorType -eq 'Temperature' -and $null -ne $sensor.Value) {
                    [pscustomobject]@{Name=$sensor.Name;Identifier=$sensor.Identifier.ToString();Celsius=[double]$sensor.Value}
                }
            })
            [pscustomobject]@{Name=$hardware.Name;Uuid=$gpuUuidByName[$hardware.Name];Sensors=$sensors}
        })
        if ($rows.Count -ne 2) { throw 'Both GPU sensor identities were not available' }
        [pscustomobject]@{Timestamp=(Get-Date).ToUniversalTime().ToString('o');Source='LibreHardwareMonitor/NVAPI read-only temperature sensors';Gpus=$rows} |
            ConvertTo-Json -Depth 8 -Compress | Add-Content -LiteralPath $outputPath -Encoding utf8
        Start-Sleep -Seconds 5
    } while (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'stop-gpu-secondary-monitor')))
} catch {
    [pscustomobject]@{Timestamp=(Get-Date).ToUniversalTime().ToString('o');Error=$_.Exception.Message} |
        ConvertTo-Json -Compress | Add-Content -LiteralPath $outputPath -Encoding utf8
    throw
} finally {
    $sensorComputer.Close()
}
