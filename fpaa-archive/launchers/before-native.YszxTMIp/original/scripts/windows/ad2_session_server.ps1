$ErrorActionPreference = "Stop"
$ad2App = $null
$ownedAd2Pid = $null
$ad2Doc = $null
$workspace = $null
$chip = $null
$cams = @{}

function Close-Ad2Instance {
    param(
        [object]$App,
        [Nullable[int]]$PidToKill
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($null -ne $PidToKill) {
            Start-Process -FilePath "cmd.exe" -WindowStyle Hidden -ArgumentList @(
                "/c",
                "ping -n 4 127.0.0.1 >nul & taskkill /F /T /PID $PidToKill >nul 2>&1"
            ) | Out-Null
        }
        if ($null -ne $App) {
            try { $App.Document.Saved = $true } catch {}
            try {
                $App.Quit(2)
            } catch {
                try { $App.Quit(0) } catch { try { $App.Quit() } catch {} }
            }
            try { [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($App) } catch {}
        }
        if ($null -ne $PidToKill) {
            $p = Get-Process -Id $PidToKill -ErrorAction SilentlyContinue
            if ($null -ne $p) {
                try {
                    $p.Kill()
                    $null = $p.WaitForExit(2000)
                } catch {}
                if ($null -ne (Get-Process -Id $PidToKill -ErrorAction SilentlyContinue)) {
                    & taskkill.exe /F /T /PID $PidToKill 2>$null | Out-Null
                }
            }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Get-ComItems($col) {
    $out = @()
    try {
        foreach ($item in $col) { $out += $item }
        if ($out.Count -gt 0) { return ,$out }
    } catch {}
    $cnt = 0
    try { $cnt = [int]$col.Count } catch {}
    for ($i = 0; $i -lt $cnt; $i++) {
        try { $out += $col.Item($i) } catch {
            try { $out += $col.Item($i + 1) } catch {}
        }
    }
    return ,$out
}

function Get-ComItemByName($col, [string]$name) {
    foreach ($item in (Get-ComItems $col)) {
        if ([string]$item.Name -eq $name) {
            return $item
        }
    }
    throw "COM item '$name' not found."
}

:serverLoop while ($null -ne ($line = [Console]::In.ReadLine())) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $cmd = $line | ConvertFrom-Json
    $resp = @{ ok = $true; result = $null; error = $null }
    try {
        switch ($cmd.op) {
            "Connect" {
                $beforePids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
                $ad2App = New-Object -ComObject AnadigmDesigner2.Application
                $afterPids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
                $newPids = @($afterPids | Where-Object { $beforePids -notcontains $_ })
                $ownedAd2Pid = if ($newPids.Count -gt 0) { [int]$newPids[0] } elseif ($afterPids.Count -eq 1) { [int]$afterPids[0] } else { $null }
                $resp.result = $true
            }
            "Create_design" {
                $ad2App.Document.OpenNew() | Out-Null
                $ad2Doc = $ad2App.Document
                $workspace = $ad2App.Workspace
                $resp.result = $true
            }
            "Create_chip" {
                $chip = $workspace.Chips.Add([int]$cmd.chip_type)
                $resp.result = $true
            }
            "Add_cam" {
                $c = $chip.Cams.Add([string]$cmd.cam_name)
                $key = if ($cmd.alias) { [string]$cmd.alias } else { [string]$cmd.cam_name }
                $cams[$key] = $c
                $resp.result = $key
            }
            "Set_parameter" {
                $c = $cams[[string]$cmd.cam]
                $p = Get-ComItemByName $c.Parameters ([string]$cmd.param)
                $p.Value = [double]$cmd.value
                $resp.result = [double]$p.Value
            }
            "Set_clock" {
                $clk = Get-ComItemByName $chip.Clocks ([string]$cmd.clock_name)
                if ($null -ne $cmd.frequency) { $clk.Frequency = [double]$cmd.frequency }
                if ($null -ne $cmd.divider) { $clk.Divider = [int]$cmd.divider }
                if ($null -ne $cmd.value) {
                    if ($cmd.value -is [PSCustomObject]) {
                        foreach ($prop in $cmd.value.PSObject.Properties) {
                            $clk.($prop.Name) = $prop.Value
                        }
                    } else {
                        $clk.Frequency = [double]$cmd.value
                    }
                }
                $resp.result = @{ name = [string]$clk.Name; frequency = $clk.Frequency; divider = $clk.Divider }
            }
            "Bind_cam_clock" {
                $c = $cams[[string]$cmd.cam]
                $camClk = Get-ComItemByName $c.Clocks ([string]$cmd.cam_clock)
                $chipClk = Get-ComItemByName $chip.Clocks ([string]$cmd.chip_clock)
                $camClk.ChipClock = $chipClk
                $resp.result = [string]$camClk.ChipClock.Name
            }
            "Configure_io_output" {
                $io = Get-ComItemByName $chip.IOCells ([string]$cmd.cell)
                $modeOpt = Get-ComItemByName $io.Options "mode"
                $modeOpt.SelectedChoice = "Output"
                $cams[[string]$cmd.cell] = $io
                $resp.result = [string]$modeOpt.SelectedChoice
            }
            "Connect_wire" {
                $c1 = Get-ComItemByName ($cams[[string]$cmd.src_cam].Contacts) ([string]$cmd.src_contact)
                $c2 = Get-ComItemByName ($cams[[string]$cmd.dst_cam].Contacts) ([string]$cmd.dst_contact)
                $c1.ConnectWire($c2) | Out-Null
                $resp.result = [bool]$c1.IsConnected($c2)
            }
            "Export_ahf" {
                $outPath = [string]$cmd.output_path
                if (Test-Path -LiteralPath $outPath) { Remove-Item -LiteralPath $outPath -Force }
                $chainChips = if ($cmd.PSObject.Properties["daisy_chain_chips"] -and $null -ne $cmd.daisy_chain_chips) { [int]$cmd.daisy_chain_chips } else { 4 }
                if ($chainChips -le 1) {
                    $chip.WriteConfigData($outPath, 0)
                } else {
                    $c1Tmp = "$outPath.tmp1.ahf"
                    $chip.WriteConfigData($c1Tmp, 0)
                    $c1Lines = @(Get-Content -LiteralPath $c1Tmp -Encoding ASCII)
                    Remove-Item -LiteralPath $c1Tmp -Force
                    $chainedLines = New-Object System.Collections.Generic.List[string]
                    foreach ($b in $c1Lines[0..($c1Lines.Count - 2)]) { $chainedLines.Add([string]$b) }
                    for ($devIdx = 2; $devIdx -le $chainChips; $devIdx++) {
                        $auxChip = $workspace.Chips.Add([int]$chip.ChipType)
                        $auxTmp = "$outPath.tmp$devIdx.ahf"
                        $auxChip.WriteConfigData($auxTmp, 0)
                        $auxLines = @(Get-Content -LiteralPath $auxTmp -Encoding ASCII)
                        Remove-Item -LiteralPath $auxTmp -Force
                        foreach ($b in $auxLines[4..($auxLines.Count - 2)]) { $chainedLines.Add([string]$b) }
                    }
                    $chainedLines.Add("00")
                    $enc = New-Object System.Text.UTF8Encoding($false)
                    [System.IO.File]::WriteAllText($outPath, (($chainedLines -join "`r`n") + "`r`n"), $enc)
                }
                $resp.result = (Test-Path -LiteralPath $outPath)
            }
            "List_available_cams" {
                $items = @()
                foreach ($lib in (Get-ComItems $ad2App.CamLibraries)) {
                    $libName = [string]$lib.Name
                    foreach ($ct in (Get-ComItems $lib.CamTypes)) {
                        $cName = if ($ct -is [string]) { $ct } else { [string]$ct.Name }
                        $items += "$libName\$cName"
                    }
                }
                $resp.result = $items
            }
            "List_cams" {
                $items = @()
                foreach ($item in (Get-ComItems $chip.Cams)) {
                    $items += [string]$item.Name
                }
                $resp.result = $items
            }
            "Get_parameters" {
                $c = $cams[[string]$cmd.cam]
                $items = @()
                foreach ($p in (Get-ComItems $c.Parameters)) {
                    $items += @{ name = [string]$p.Name; value = $p.Value }
                }
                $resp.result = $items
            }
            "Get_contacts" {
                $c = $cams[[string]$cmd.cam]
                $items = @()
                foreach ($ct in (Get-ComItems $c.Contacts)) {
                    $items += [string]$ct.Name
                }
                $resp.result = $items
            }
            "Get_clocks" {
                $items = @()
                foreach ($clk in (Get-ComItems $chip.Clocks)) {
                    $items += @{ name = [string]$clk.Name; frequency = $clk.Frequency; divider = $clk.Divider }
                }
                $resp.result = $items
            }
            "Close" {
                $cams.Clear()
                $c = $null
                $auxChip = $null
                $chip = $null
                $workspace = $null
                $ad2Doc = $null
                Close-Ad2Instance -App $ad2App -PidToKill $ownedAd2Pid
                $ad2App = $null
                $ownedAd2Pid = $null
                [System.GC]::Collect()
                [System.GC]::WaitForPendingFinalizers()
                $resp.result = $true
                [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress -Depth 6))
                [Console]::Out.Flush()
                break serverLoop
            }
            default {
                throw "Unknown operation: $($cmd.op)"
            }
        }
    } catch {
        $resp.ok = $false
        $resp.error = $_.Exception.Message
    }
    [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress -Depth 6))
    [Console]::Out.Flush()
}
