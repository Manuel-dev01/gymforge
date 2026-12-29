# The whole fleet on a Windows laptop: neurons in WSL, the publisher in Windows (where git can push).
#   powershell -ExecutionPolicy Bypass -File deploy\laptop.ps1 start | stop | status
# It keeps running when the terminal or editor closes, restarts what exits, and keeps the laptop
# awake (not when the lid is closed). Three minutes of almost no memory or disk stop it, see logs\laptop.log. After a reboot, start Docker Desktop and run "start" again.
param([ValidateSet("start", "stop", "status", "run")][string]$Do = "status",
      [string]$Distro = "Ubuntu", [string]$Venv = "~/.venvs/gymforge", [string]$Python = "$HOME\.venvs\gf-win\Scripts\python.exe")
$repo = Split-Path $PSScriptRoot -Parent
Set-Location $repo
New-Item -ItemType Directory -Force logs, public | Out-Null
$pidFile = "logs\laptop.pid"; $stopFile = "logs\laptop.stop"

function Get-Runner {
    if (-not (Test-Path $pidFile)) { return $null }
    $id = [int](Get-Content $pidFile)
    Get-CimInstance Win32_Process -Filter "ProcessId=$id" | Where-Object { $_.CommandLine -like "*laptop.ps1*run*" }
}

function Start-Neurons {
    $cmd = "source $Venv/bin/activate && exec python -m gymforge.cli up fleet.yaml"
    Start-Process wsl.exe -PassThru -WindowStyle Hidden -RedirectStandardError logs\up.log -RedirectStandardOutput logs\up.out.log `
        -ArgumentList "-d $Distro --cd `"$repo`" --exec bash -c `"$cmd`""
}

function Start-Publisher {
    Start-Process $Python -PassThru -WindowStyle Hidden -RedirectStandardError logs\publish.err.log -RedirectStandardOutput logs\publish.log `
        -ArgumentList "-B scripts\publish_git.py public"
}

switch ($Do) {
    "start" {
        if (Get-Runner) { "already running"; exit 0 }
        if (-not (Test-Path fleet.yaml)) { "fleet.yaml is missing, see deploy\fleet.laptop.yaml"; exit 1 }
        docker info 2>$null | Out-Null
        if ($LASTEXITCODE) { "Docker isn't running. Start Docker Desktop first."; exit 1 }
        if (Test-Path $stopFile) { Remove-Item $stopFile }
        $p = Start-Process powershell.exe -PassThru -WindowStyle Hidden `
            -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" run -Distro $Distro -Venv $Venv -Python `"$Python`""
        $p.Id | Set-Content $pidFile
        "started. Logs are in logs\, stop with: deploy\laptop.ps1 stop"
    }
    "stop" {
        $r = Get-Runner
        if (-not $r) { "not running"; exit 0 }
        New-Item -ItemType File -Force $stopFile | Out-Null
        for ($i = 0; $i -lt 60 -and (Get-Runner); $i++) { Start-Sleep 1 }
        if (Get-Runner) { "still stopping, look at logs\up.log" } else { "stopped" }
    }
    "status" {
        if (Get-Runner) { "running" } else { "not running" }
        if (Test-Path logs\status.json) {
            $s = Get-Content logs\status.json -Raw | ConvertFrom-Json
            $s.processes.PSObject.Properties | ForEach-Object {
                "{0,-16} {1,-5} up {2,6} s  restarts {3}  {4}" -f $_.Name, $(if ($_.Value.up) { "up" } else { "down" }), $_.Value.up_s, $_.Value.restarts, $_.Value.last_exit
            }
        }
    }
    "run" {
        Add-Type -Namespace W -Name K -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
        $neurons = Start-Neurons; $publisher = Start-Publisher
        $low = 0; $started = Get-Date
        while (-not (Test-Path $stopFile)) {
            [void][W.K]::SetThreadExecutionState([uint32]2147483649)
            Start-Sleep 5
            # An overloaded laptop froze for everybody on 29 December 2026: give up before that.
            $mem = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB; $disk = (Get-PSDrive C).Free / 1GB
            if ($mem -lt 300 -or $disk -lt 5) { $low++ } else { $low = 0 }
            if ($low -ge 36) {
                "{0:s} stopped: {1:N0} MB memory and {2:N1} GB disk free" -f (Get-Date), $mem, $disk | Add-Content logs\laptop.log
                New-Item -ItemType File -Force $stopFile | Out-Null
            }
            # WSL can stay offline, or stop answering, after the Wi-Fi drops while Windows recovers. Then the
            # metrics, due every 10 minutes, stop. Don't ask WSL itself: extra wsl.exe calls restarted Ubuntu.
            $seen = @($started, (Get-Item public\metrics.jsonl -ErrorAction SilentlyContinue).LastWriteTime) | Sort-Object | Select-Object -Last 1
            if (((Get-Date) - $seen).TotalMinutes -gt 25) {
                curl.exe -s -o NUL -m 15 https://test.finney.opentensor.ai
                if ($LASTEXITCODE -eq 0) {  # Windows is online, so it isn't the internet
                    "{0:s} no metrics since {1:s}, restarting $Distro" -f (Get-Date), $seen | Add-Content logs\laptop.log
                    wsl.exe --terminate $Distro | Out-Null
                    [void]$neurons.WaitForExit(20000)
                }
                $started = Get-Date
            }
            if ($neurons.HasExited) {
                "{0:s} the neurons stopped, exit {1}; starting them again" -f (Get-Date), $neurons.ExitCode | Add-Content logs\laptop.log
                Copy-Item logs\up.log logs\up.last.log
                Start-Sleep 30; $neurons = Start-Neurons; $started = Get-Date
            }
            if ($publisher.HasExited) { Start-Sleep 30; $publisher = Start-Publisher }
        }
        # The supervisor stops its own processes when it is asked politely.
        wsl.exe -d $Distro --exec pkill -TERM -f "gymforge.cli up fleet.yaml"
        [void]$neurons.WaitForExit(40000)
        if (-not $publisher.HasExited) { $publisher.Kill() }
        [void][W.K]::SetThreadExecutionState([uint32]2147483648)
    }
}
