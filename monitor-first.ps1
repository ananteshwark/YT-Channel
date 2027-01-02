# Run alongside this installation's bot and worker until the selected video is public.
param([Parameter(Mandatory=$true)][string]$VideoId)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
$log = Join-Path $PSScriptRoot 'data\first-video-monitor.log'
$lock = [IO.File]::Open((Join-Path $PSScriptRoot 'data\monitor.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
function Write-MonitorLog([string]$message) {
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) $message"
}
$previous = ''
$attempts = @{serve=0;bot=0}
try {
    Write-MonitorLog "Watching $VideoId"
    while ($true) {
        try {
            $status = & $python -m pipeline.monitor $VideoId
            if ($LASTEXITCODE -ne 0) { throw "Status unavailable" }
            if ($status -ne $previous) {
                Write-MonitorLog $status
                $previous = $status
            }
            if ($status -eq 'published') { break }
            $processes = Get-CimInstance Win32_Process -Filter "Name='python.exe'"
            foreach ($mode in @('serve','bot')) {
                $found = $processes | Where-Object {
                    $_.ExecutablePath -eq $python -and $_.CommandLine -match "-m pipeline $mode\s*$"
                }
                if ($found) {
                    $attempts[$mode] = 0
                    continue
                }
                if ($attempts[$mode] -ge 3) {continue}
                $attempts[$mode]++
                if ($mode -eq 'serve') {
                    & $python -m pipeline.monitor $VideoId --recover
                    if ($LASTEXITCODE -ne 0) {throw "Recovery deferred"}
                }
                $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
                $proc = Start-Process -FilePath $python -WindowStyle Hidden -WorkingDirectory $PSScriptRoot -ArgumentList "-X utf8 -u -m pipeline $mode" -PassThru -RedirectStandardError "data\$mode-$stamp.stderr.log" -RedirectStandardOutput "data\$mode-$stamp.stdout.log"
                Write-MonitorLog "Restarted $mode as $($proc.Id)"
            }
        } catch {
            Write-MonitorLog "Check failed: $($_.Exception.GetType().Name)"
        }
        Start-Sleep -Seconds 60
    }
} finally {
    $lock.Dispose()
    Write-MonitorLog 'Monitor stopped'
}
