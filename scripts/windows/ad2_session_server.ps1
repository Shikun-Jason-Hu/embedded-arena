# File: ad2_session_server.ps1
# Purpose: Serve interactive AD2 commands over redirected standard streams.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

<#
 # 12/9/26
 # Author: Aaron Wong
.SYNOPSIS
    Persistent JSON-RPC bridge for AnadigmDesigner2 (AD2) COM automation.

.DESCRIPTION
    Reads newline-delimited JSON commands from STDIN and writes single-line JSON
    responses to STDOUT so Python (`AD2ComWrapper`) can interactively build,
    wire, inspect, and export AN231E04 FPAA designs over WSL-to-Windows interop.
    Tracks the spawned `AD20.exe` process ID so `Close` tears down the COM
    server cleanly without modal save prompts or orphaned processes.
#>

# Fail fast on unexpected PowerShell errors so the RPC loop catches and reports them.
$ErrorActionPreference = "Stop"

# Session-scoped COM object references and process tracking state.
$ad2App = $null        # AnadigmDesigner2.Application COM root object
$ownedAd2Pid = $null   # PID of the AD0.exe / AD20.exe process owned by this session
$ad2Doc = $null        # Active AD2 Document COM reference
$workspace = $null     # Active AD2 Workspace COM reference
$chip = $null          # Primary AN231E04 Chip COM reference
$cams = @{}            # Lookup map of alias/name -> CAM or IOCell COM object

function Close-Ad2Instance {
    <#
    .SYNOPSIS
        Safely shuts down an AnadigmDesigner2 COM instance without hanging.
    .DESCRIPTION
        Marks the document clean (`Saved = $true`) and calls `Quit(2)`
        (`adDoNotSaveChanges`) so AD2 does not block the STA thread on a modal
        "Save changes?" dialog. Schedules a background `taskkill` watchdog and
        synchronously terminates any lingering process by PID before releasing
        the COM reference.
    #>
    param(
        [object]$App,
        [Nullable[int]]$PidToKill
    )
    # Suppress non-terminating errors (such as RPC disconnects mid-Quit) during cleanup.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # Spawn a detached ~3-second watchdog that force-kills the AD2 process tree
        # if Quit() blocks on an unexpected UI dialog.
        if ($null -ne $PidToKill) {
            Start-Process -FilePath "cmd.exe" -WindowStyle Hidden -ArgumentList @(
                "/c",
                "ping -n 4 127.0.0.1 >nul & taskkill /F /T /PID $PidToKill >nul 2>&1"
            ) | Out-Null
        }

        # Clear the dirty flag, request silent exit (Quit(2) = adDoNotSaveChanges),
        # and release the underlying COM RCW.
        if ($null -ne $App) {
            try { $App.Document.Saved = $true } catch {}
            try {
                $App.Quit(2)
            } catch {
                try { $App.Quit(0) } catch { try { $App.Quit() } catch {} }
            }
            try { [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($App) } catch {}
        }

        # If the tracked AD20.exe process is still alive after Quit(), terminate it directly.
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
    <#
    .SYNOPSIS
        Enumerates a COM collection into a standard PowerShell array.
    .DESCRIPTION
        Attempts standard `foreach` enumeration first, falling back to indexed
        `.Item(i)` lookup supporting both 0-based and 1-based AD2 COM collections.
    #>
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
    <#
    .SYNOPSIS
        Finds a named item inside an AD2 COM collection or throws if absent.
    #>
    foreach ($item in (Get-ComItems $col)) {
        if ([string]$item.Name -eq $name) {
            return $item
        }
    }
    throw "COM item '$name' not found."
}

# Main line-oriented JSON-RPC loop over STDIN / STDOUT.
:serverLoop while ($null -ne ($line = [Console]::In.ReadLine())) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $cmd = $line | ConvertFrom-Json
    $resp = @{ ok = $true; result = $null; error = $null }

    try {
        switch ($cmd.op) {
            # Launch AnadigmDesigner2 via COM and record the newly spawned AD20.exe PID.
            "Connect" {
                $beforePids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
                $ad2App = New-Object -ComObject AnadigmDesigner2.Application
                $afterPids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
                $newPids = @($afterPids | Where-Object { $beforePids -notcontains $_ })
                $ownedAd2Pid = if ($newPids.Count -gt 0) { [int]$newPids[0] } elseif ($afterPids.Count -eq 1) { [int]$afterPids[0] } else { $null }
                $resp.result = $true
            }

            # Open a fresh blank schematic document and cache Document/Workspace handles.
            "Create_design" {
                $ad2App.Document.OpenNew() | Out-Null
                $ad2Doc = $ad2App.Document
                $workspace = $ad2App.Workspace
                $resp.result = $true
            }

            # Instantiate a target FPAA chip on the workspace (e.g., chip_type 9 = AN231E04).
            "Create_chip" {
                $chip = $workspace.Chips.Add([int]$cmd.chip_type)
                $resp.result = $true
            }

            # Add a Configurable Analog Module (CAM) to the chip and register it by alias/name.
            "Add_cam" {
                $c = $chip.Cams.Add([string]$cmd.cam_name)
                $key = if ($cmd.alias) { [string]$cmd.alias } else { [string]$cmd.cam_name }
                $cams[$key] = $c
                $resp.result = $key
            }

            # Write a numeric CAM parameter and return AD2's realized/coerced value.
            "Set_parameter" {
                $c = $cams[[string]$cmd.cam]
                $p = Get-ComItemByName $c.Parameters ([string]$cmd.param)
                $p.Value = [double]$cmd.value
                $resp.result = [double]$p.Value
            }

            # Configure a chip-level clock's frequency, divider, or custom properties.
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

            # Route a chip clock domain onto a CAM's clock input pin.
            "Bind_cam_clock" {
                $c = $cams[[string]$cmd.cam]
                $camClk = Get-ComItemByName $c.Clocks ([string]$cmd.cam_clock)
                $chipClk = Get-ComItemByName $chip.Clocks ([string]$cmd.chip_clock)
                $camClk.ChipClock = $chipClk
                $resp.result = [string]$camClk.ChipClock.Name
            }

            # Switch an IOCell to "Output" mode before resolving its contacts for wiring.
            "Configure_io_output" {
                $io = Get-ComItemByName $chip.IOCells ([string]$cmd.cell)
                $modeOpt = Get-ComItemByName $io.Options "mode"
                $modeOpt.SelectedChoice = "Output"
                $cams[[string]$cmd.cell] = $io
                $resp.result = [string]$modeOpt.SelectedChoice
            }

            # Connect two CAM/IOCell contacts with a wire and verify connectivity.
            "Connect_wire" {
                $c1 = Get-ComItemByName ($cams[[string]$cmd.src_cam].Contacts) ([string]$cmd.src_contact)
                $c2 = Get-ComItemByName ($cams[[string]$cmd.dst_cam].Contacts) ([string]$cmd.dst_contact)
                $c1.ConnectWire($c2) | Out-Null
                $resp.result = [bool]$c1.IsConnected($c2)
            }

            # Export the primary AN231E04 bitstream, optionally chaining passthrough
            # frames for downstream chips on the 4-FPAA PiKa HAT daisy chain.
            "Export_ahf" {
                $outPath = [string]$cmd.output_path
                if (Test-Path -LiteralPath $outPath) { Remove-Item -LiteralPath $outPath -Force }
                $chainChips = if ($cmd.PSObject.Properties["daisy_chain_chips"] -and $null -ne $cmd.daisy_chain_chips) { [int]$cmd.daisy_chain_chips } else { 4 }

                if ($chainChips -le 1) {
                    # Single-chip AHF export directly from Chip 1.
                    $chip.WriteConfigData($outPath, 0)
                } else {
                    # Export Chip 1 (retaining header bytes 0..3, stripping trailing "00" terminator),
                    # then append payload bytes (4..end-1) from auxiliary chips 2..N plus final "00".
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

            # Enumerate all CAM types available in AD2's loaded libraries (`Library\CamName`).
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

            # Return the names of all CAM instances currently placed on the primary chip.
            "List_cams" {
                $items = @()
                foreach ($item in (Get-ComItems $chip.Cams)) {
                    $items += [string]$item.Name
                }
                $resp.result = $items
            }

            # Return all parameter names and current values for a placed CAM.
            "Get_parameters" {
                $c = $cams[[string]$cmd.cam]
                $items = @()
                foreach ($p in (Get-ComItems $c.Parameters)) {
                    $items += @{ name = [string]$p.Name; value = $p.Value }
                }
                $resp.result = $items
            }

            # Return all contact pin names for a placed CAM or IOCell.
            "Get_contacts" {
                $c = $cams[[string]$cmd.cam]
                $items = @()
                foreach ($ct in (Get-ComItems $c.Contacts)) {
                    $items += [string]$ct.Name
                }
                $resp.result = $items
            }

            # Return all chip-level clocks with their current frequency and divider settings.
            "Get_clocks" {
                $items = @()
                foreach ($clk in (Get-ComItems $chip.Clocks)) {
                    $items += @{ name = [string]$clk.Name; frequency = $clk.Frequency; divider = $clk.Divider }
                }
                $resp.result = $items
            }

            # Release COM references, shut down the owned AD20.exe instance, and exit the loop.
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

    # Flush the single-line JSON response immediately so Python's readline() never blocks.
    [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress -Depth 6))
    [Console]::Out.Flush()
}