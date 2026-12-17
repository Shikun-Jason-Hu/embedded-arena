# File: compile_an231e04.ps1
# Purpose: Build an AN231E04 design and return a receipt for one host job.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

<#
 # 12/8/26
 # Author: Aaron Wong
.SYNOPSIS
    Compiles a validated AN231E04 circuit request into an AHF bitstream via AD2 COM.

.DESCRIPTION
    Executes an isolated, single-shot AnadigmDesigner2 (AD2) COM compilation job:
      1. Validates `request.json` and `profile.json` on local NTFS (rejecting OneDrive
         reparse points, invalid schemas, altered topologies, or out-of-range params).
      2. Launches `AnadigmDesigner2.Application`, records the spawned `AD20.exe` PID in
         `process.json`, builds the oscillator-to-amplifier-to-IOCell circuit, and checks
         for silent parameter coercion.
      3. Exports a single-chip or 4-chip daisy-chained `.ahf` configuration bitstream
         (`design.ahf`) and writes an atomic `result.json` receipt.
      4. Tears down the COM server cleanly via `Quit(2)` (`adDoNotSaveChanges`) and a
         PID-scoped watchdog so zero `AD20.exe` processes remain.
#>

param(
    [Parameter(Mandatory, Position=0)][string]$JobDirectory,
    [Parameter(Mandatory, Position=1)][string]$ProfilePath
)

# Fail fast on unexpected errors and enforce strict variable/property checks.
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# Size limits and target hardware/backend invariants.
$MaxJsonBytes = 16384
$MaxAhfBytes  = 16384
$ExpectedTarget = "AN231E04"
$ExpectedBackend = "ad2-com"
$OutputAhfName = "design.ahf"

function Write-Utf8NoBom {
    <#
    .SYNOPSIS
        Writes text to disk using UTF-8 encoding without a byte-order mark (BOM).
    #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Content
    )
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

function Write-AtomicJson {
    <#
    .SYNOPSIS
        Serializes an object to JSON and atomically renames it into place.
    .DESCRIPTION
        Writes to a temporary GUID-named file in the target directory first, then
        replaces `TargetPath` via `Move-Item -Force` so readers never observe partial files.
    #>
    param(
        [Parameter(Mandatory)][string]$TargetPath,
        [Parameter(Mandatory)]$Object
    )
    $dir = Split-Path -Parent $TargetPath
    $tmp = Join-Path $dir (".tmp_" + [System.Guid]::NewGuid().ToString("N") + ".json")
    $json = $Object | ConvertTo-Json -Depth 10 -Compress:$false
    Write-Utf8NoBom -Path $tmp -Content $json
    Move-Item -LiteralPath $tmp -Destination $TargetPath -Force
}

function Get-Sha256Hex {
    <#
    .SYNOPSIS
        Computes a lowercase hexadecimal SHA-256 digest for a byte array.
    #>
    param([Parameter(Mandatory)][byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($Bytes)
        return ([System.BitConverter]::ToString($hash)).Replace("-", "").ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Close-Ad2Instance {
    <#
    .SYNOPSIS
        Shuts down an AnadigmDesigner2 COM instance without blocking on save prompts.
    .DESCRIPTION
        Marks the active document clean (`Saved = $true`), calls `Quit(2)`
        (`adDoNotSaveChanges`), releases the COM RCW, and ensures the job-owned
        `AD20.exe` process exits via both a background watchdog and direct termination.
    #>
    param(
        [object]$App,
        [Nullable[int]]$PidToKill
    )
    # Suppress non-terminating errors (e.g., RPC disconnect during Quit) during teardown.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # Schedule a detached ~3s watchdog to force-kill the process tree if Quit() hangs.
        if ($null -ne $PidToKill) {
            Start-Process -FilePath "cmd.exe" -WindowStyle Hidden -ArgumentList @(
                "/c",
                "ping -n 4 127.0.0.1 >nul & taskkill /F /T /PID $PidToKill >nul 2>&1"
            ) | Out-Null
        }

        # Clear dirty flag, invoke silent exit, and release the COM wrapper.
        if ($null -ne $App) {
            try { $App.Document.Saved = $true } catch {}
            try {
                $App.Quit(2)
            } catch {
                try { $App.Quit(0) } catch { try { $App.Quit() } catch {} }
            }
            try { [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($App) } catch {}
        }

        # Synchronously reap the owned AD20.exe PID if it is still running after Quit().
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

function Assert-PlainLocalFile {
    <#
    .SYNOPSIS
        Verifies that a file exists, is not a reparse point/OneDrive link, and fits size limits.
    #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][int]$MaxBytes,
        [Parameter(Mandatory)][string]$Label
    )
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw [System.IO.FileNotFoundException]::new("$Label not found: $Path")
    }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw [System.InvalidOperationException]::new("$Label must not be a ReparsePoint/OneDrive path: $Path")
    }
    if ($item.Length -le 0 -or $item.Length -gt $MaxBytes) {
        throw [System.InvalidOperationException]::new("$Label size ($($item.Length)) out of bounds (1..$MaxBytes)")
    }
}

function Get-ComItemByName {
    <#
    .SYNOPSIS
        Looks up a named object in an AD2 COM collection via enumeration or 0/1-based indexing.
    #>
    param(
        [Parameter(Mandatory)]$Collection,
        [Parameter(Mandatory)][string]$Name
    )
    try {
        foreach ($item in $Collection) {
            if ([string]$item.Name -eq $Name) { return $item }
        }
    } catch {}
    $cnt = 0
    try { $cnt = [int]$Collection.Count } catch {}
    for ($i = 0; $i -lt $cnt; $i++) {
        $cand = $null
        try { $cand = $Collection.Item($i) } catch {
            try { $cand = $Collection.Item($i + 1) } catch {}
        }
        if ($null -ne $cand -and [string]$cand.Name -eq $Name) {
            return $cand
        }
    }
    throw [System.Collections.Generic.KeyNotFoundException]::new("COM item '$Name' not found.")
}

function New-Diagnostic {
    <#
    .SYNOPSIS
        Constructs a bounded diagnostic entry for the JSON compilation receipt.
    #>
    param(
        [string]$Code,
        [string]$Message,
        [string]$Path = $null
    )
    $boundedMsg = if ($Message.Length -gt 512) { $Message.Substring(0, 512) } else { $Message }
    return [ordered]@{
        code    = $Code
        message = $boundedMsg
        path    = $Path
    }
}

# Receipt state and COM handles initialized prior to the guarded try/catch/finally block.
$status = "error"
$buildString = "unknown"
$requestId = ""
$circuitSha = ""
$profileId = ""
$diagnostics = @()
$artifact = $null
$cleanupFailed = $false
$cleanupDiagnostic = ""
$currentStage = "init"

$ad2App = $null
$workspace = $null
$chip = $null
$camInstances = @{}

try {
    # 1. Verify the job directory exists on local NTFS (not a OneDrive/cloud reparse point).
    if (-not (Test-Path -LiteralPath $JobDirectory -PathType Container)) {
        throw [System.IO.DirectoryNotFoundException]::new("JobDirectory missing: $JobDirectory")
    }
    $jobDirItem = Get-Item -LiteralPath $JobDirectory -Force
    if ($jobDirItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw [System.InvalidOperationException]::new("JobDirectory must not be a ReparsePoint: $JobDirectory")
    }

    $requestPath = Join-Path $JobDirectory "request.json"
    $processPath = Join-Path $JobDirectory "process.json"
    $ahfOutPath  = Join-Path $JobDirectory $OutputAhfName

    # 2. Load and validate request.json and profile.json headers and target metadata.
    Assert-PlainLocalFile -Path $requestPath -MaxBytes $MaxJsonBytes -Label "request.json"
    Assert-PlainLocalFile -Path $ProfilePath -MaxBytes $MaxJsonBytes -Label "profile.json"

    $req = (Get-Content -LiteralPath $requestPath -Raw -Encoding UTF8) | ConvertFrom-Json
    $prof = (Get-Content -LiteralPath $ProfilePath -Raw -Encoding UTF8) | ConvertFrom-Json

    if ($req.schema_version -ne 1) { throw "Invalid request schema_version" }
    $requestId  = [string]$req.request_id
    $circuitSha = [string]$req.circuit_sha256
    $profileId  = [string]$req.profile_id

    if ($prof.schema_version -ne 1) { throw "Invalid profile schema_version" }
    if (-not $prof.verified) { throw "Profile is not verified (verified=true required)" }
    if ([string]$prof.profile_id -ne $profileId) { throw "Profile ID mismatch between request and profile" }
    if ([string]$req.target -ne $ExpectedTarget) { throw "Unsupported target: $($req.target)" }

    $ad2Cfg = $prof.ad2
    $buildString = [string]$ad2Cfg.build
    if ([string]$ad2Cfg.chip_name -ne $ExpectedTarget) { throw "Profile chip_name must be $ExpectedTarget" }

    # 3. Validate candidate circuit topology, types, and parameter ranges before starting COM.
    $circuit = $req.circuit
    if ($null -eq $circuit -or $circuit.schema_version -ne 1) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "invalid_schema" -Message "Invalid circuit schema_version" -Path "/schema_version")
        throw "Candidate rejected"
    }

    $mods = @($circuit.modules)
    if ($mods.Count -ne 2 -or $mods[0].id -ne "osc" -or $mods[0].type -ne "DEMO_OSCILLATOR" -or
        $mods[1].id -ne "amp" -or $mods[1].type -ne "DEMO_AMPLIFIER") {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "invalid_modules" -Message "Expected fixed modules [osc, amp]" -Path "/modules")
        throw "Candidate rejected"
    }

    $conns = @($circuit.connections)
    if ($conns.Count -ne 2 -or
        $conns[0].from -ne "osc.out" -or $conns[0].to -ne "amp.in" -or
        $conns[1].from -ne "amp.out" -or $conns[1].to -ne "output.in") {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "invalid_connections" -Message "Fixed routing altered" -Path "/connections")
        throw "Candidate rejected"
    }

    # Ensure both frequency_setting and gain_setting are finite numbers (not booleans/strings).
    $freqVal = $mods[0].params.frequency_setting
    $gainVal = $mods[1].params.gain_setting
    if ($freqVal -is [bool] -or -not ($freqVal -is [ValueType])) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "invalid_type" -Message "frequency_setting must be numeric" -Path "/modules/0/params/frequency_setting")
        throw "Candidate rejected"
    }
    if ($gainVal -is [bool] -or -not ($gainVal -is [ValueType])) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "invalid_type" -Message "gain_setting must be numeric" -Path "/modules/1/params/gain_setting")
        throw "Candidate rejected"
    }

    # Enforce profile min/max parameter bounds.
    $freqNum = [double]$freqVal
    $gainNum = [double]$gainVal
    if ([double]::IsNaN($freqNum) -or [double]::IsInfinity($freqNum) -or
        $freqNum -lt [double]$ad2Cfg.osc.min -or $freqNum -gt [double]$ad2Cfg.osc.max) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "out_of_bounds" -Message "frequency_setting $freqNum outside [$($ad2Cfg.osc.min), $($ad2Cfg.osc.max)]" -Path "/modules/0/params/frequency_setting")
        throw "Candidate rejected"
    }
    if ([double]::IsNaN($gainNum) -or [double]::IsInfinity($gainNum) -or
        $gainNum -lt [double]$ad2Cfg.amp.min -or $gainNum -gt [double]$ad2Cfg.amp.max) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "out_of_bounds" -Message "gain_setting $gainNum outside [$($ad2Cfg.amp.min), $($ad2Cfg.amp.max)]" -Path "/modules/1/params/gain_setting")
        throw "Candidate rejected"
    }

    # 4. Record wrapper PID before activating COM so callers can track/recover hung jobs.
    $procRecord = [ordered]@{
        wrapper_pid    = $PID
        started_at_utc = [DateTime]::UtcNow.ToString("o")
        request_id     = $requestId
    }
    Write-AtomicJson -TargetPath $processPath -Object $procRecord

    # 5. Launch AnadigmDesigner2 COM, capture the owned AD20.exe PID, and open a new workspace.
    $currentStage = "COM:Application"
    $beforeAd2Pids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $ad2App = New-Object -ComObject AnadigmDesigner2.Application
    $afterAd2Pids = @(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $ownedAd2Pids = @($afterAd2Pids | Where-Object { $beforeAd2Pids -notcontains $_ })
    $ownedAd2Pid = if ($ownedAd2Pids.Count -gt 0) { [int]$ownedAd2Pids[0] } elseif ($afterAd2Pids.Count -eq 1) { [int]$afterAd2Pids[0] } else { $null }
    if ($null -ne $ownedAd2Pid) {
        $procRecord["ad2_pid"] = $ownedAd2Pid
        Write-AtomicJson -TargetPath $processPath -Object $procRecord
    }
    $ad2App.Document.OpenNew() | Out-Null
    $workspace = $ad2App.Workspace
    if ($null -eq $workspace) {
        throw "AnadigmDesigner2.Application.Workspace is null after OpenNew()"
    }

    # 6. Instantiate the primary AN231E04 chip and place/configure osc and amp CAMs.
    $currentStage = "COM:Chips.Add"
    $chip = $workspace.Chips.Add([int]$ad2Cfg.chip_type)

    # Place oscillator CAM, apply frequency_setting, and reject if AD2 coerces beyond tolerance.
    $currentStage = "COM:Add_osc"
    $oscCam = $chip.Cams.Add([string]$ad2Cfg.osc.library_key)
    $camInstances["osc"] = $oscCam
    $oscParam = Get-ComItemByName -Collection $oscCam.Parameters -Name ([string]$ad2Cfg.osc.parameter)
    $oscParam.Value = $freqNum
    $oscReadback = [double]$oscParam.Value
    $oscTol = if ($ad2Cfg.osc.PSObject.Properties["tolerance"]) { [double]$ad2Cfg.osc.tolerance } else { 1e-4 }
    if ([Math]::Abs($oscReadback - $freqNum) -gt $oscTol) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "coerced_value" -Message "AD2 coerced frequency_setting from $freqNum to $oscReadback" -Path "/modules/0/params/frequency_setting")
        throw "Candidate rejected"
    }

    # Place amplifier CAM, apply gain_setting, and reject if AD2 coerces beyond tolerance.
    $currentStage = "COM:Add_amp"
    $ampCam = $chip.Cams.Add([string]$ad2Cfg.amp.library_key)
    $camInstances["amp"] = $ampCam
    $ampParam = Get-ComItemByName -Collection $ampCam.Parameters -Name ([string]$ad2Cfg.amp.parameter)
    $ampParam.Value = $gainNum
    $ampReadback = [double]$ampParam.Value
    $ampTol = if ($ad2Cfg.amp.PSObject.Properties["tolerance"]) { [double]$ad2Cfg.amp.tolerance } else { 1e-4 }
    if ([Math]::Abs($ampReadback - $gainNum) -gt $ampTol) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "coerced_value" -Message "AD2 coerced gain_setting from $gainNum to $ampReadback" -Path "/modules/1/params/gain_setting")
        throw "Candidate rejected"
    }

    # 7. Configure chip clock frequencies/dividers and bind CAM clocks per profile.
    $currentStage = "COM:ClockBindings"
    foreach ($binding in @($ad2Cfg.clock_bindings)) {
        $targetCam = $camInstances[[string]$binding.cam_id]
        $camClk    = Get-ComItemByName -Collection $targetCam.Clocks -Name ([string]$binding.cam_clock)
        $chipClk   = Get-ComItemByName -Collection $chip.Clocks -Name ([string]$binding.chip_clock)
        if ($binding.PSObject.Properties["frequency_hz"] -and $null -ne $binding.frequency_hz) {
            $chipClk.Frequency = [double]$binding.frequency_hz
        }
        if ($binding.PSObject.Properties["divider"] -and $null -ne $binding.divider) {
            $chipClk.Divider = [int]$binding.divider
        }
        $camClk.ChipClock = $chipClk
    }

    # 8. Wire osc.out -> amp.in and verify the connection succeeded.
    $currentStage = "COM:Wire_osc_to_amp"
    $oscOut = Get-ComItemByName -Collection $oscCam.Contacts -Name ([string]$ad2Cfg.osc.out_contact)
    $ampIn  = Get-ComItemByName -Collection $ampCam.Contacts -Name ([string]$ad2Cfg.amp.in_contact)
    $oscOut.ConnectWire($ampIn) | Out-Null
    if (-not $oscOut.IsConnected($ampIn)) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "route_rejected" -Message "AD2 rejected wire osc.out -> amp.in" -Path "/connections/0")
        throw "Candidate rejected"
    }

    # 9. Set IOCell to Output mode before resolving its contacts, then wire amp.out -> IOCell.
    $currentStage = "COM:Wire_amp_to_output"
    $ampOut = Get-ComItemByName -Collection $ampCam.Contacts -Name ([string]$ad2Cfg.amp.out_contact)
    $ioCell = Get-ComItemByName -Collection $chip.IOCells -Name ([string]$ad2Cfg.output.cell)
    $modeOpt = Get-ComItemByName -Collection $ioCell.Options -Name "mode"
    $modeOpt.SelectedChoice = "Output"
    if ($ad2Cfg.output.PSObject.Properties["options"] -and $null -ne $ad2Cfg.output.options) {
        foreach ($optProp in $ad2Cfg.output.options.PSObject.Properties) {
            $optObj = Get-ComItemByName -Collection $ioCell.Options -Name $optProp.Name
            $optObj.SelectedChoice = [string]$optProp.Value
        }
    }
    $ioIn = Get-ComItemByName -Collection $ioCell.Contacts -Name ([string]$ad2Cfg.output.input_contact)
    $ampOut.ConnectWire($ioIn) | Out-Null
    if (-not $ampOut.IsConnected($ioIn)) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "route_rejected" -Message "AD2 rejected wire amp.out -> output.in" -Path "/connections/1")
        throw "Candidate rejected"
    }

    # 10. Export the primary AN231E04 AHF bitstream (chaining 4 chips for the PiKa HAT).
    $currentStage = "COM:WriteConfigData"
    if (Test-Path -LiteralPath $ahfOutPath) { Remove-Item -LiteralPath $ahfOutPath -Force }
    $chainChips = 4
    if ($ad2Cfg.PSObject.Properties["daisy_chain_chips"] -and $null -ne $ad2Cfg.daisy_chain_chips) {
        $chainChips = [int]$ad2Cfg.daisy_chain_chips
    }
    if ($chainChips -le 1) {
        # Single-chip mode: write Chip 1 configuration directly.
        $chip.WriteConfigData($ahfOutPath, 0)
    } else {
        # Multi-chip daisy-chain mode: keep Chip 1 header (bytes 0..3) and body, strip
        # trailing "00", append passthrough payloads (bytes 4..end-1) for chips 2..N,
        # and terminate the combined stream with a single "00" end-of-stream byte.
        $c1Tmp = Join-Path $JobDirectory ".tmp_chip1.ahf"
        $chip.WriteConfigData($c1Tmp, 0)
        $c1Lines = @(Get-Content -LiteralPath $c1Tmp -Encoding ASCII)
        Remove-Item -LiteralPath $c1Tmp -Force
        if ($c1Lines.Count -lt 12 -or $c1Lines[$c1Lines.Count - 1] -ne "00") {
            throw "Unexpected primary AHF structure from Chip 1 (lines=$($c1Lines.Count))"
        }
        $chainedLines = New-Object System.Collections.Generic.List[string]
        foreach ($b in $c1Lines[0..($c1Lines.Count - 2)]) {
            $chainedLines.Add([string]$b)
        }
        for ($devIdx = 2; $devIdx -le $chainChips; $devIdx++) {
            $auxChip = $workspace.Chips.Add([int]$ad2Cfg.chip_type)
            $auxTmp = Join-Path $JobDirectory ".tmp_chip$devIdx.ahf"
            $auxChip.WriteConfigData($auxTmp, 0)
            $auxLines = @(Get-Content -LiteralPath $auxTmp -Encoding ASCII)
            Remove-Item -LiteralPath $auxTmp -Force
            if ($auxLines.Count -lt 12 -or $auxLines[$auxLines.Count - 1] -ne "00") {
                throw "Unexpected passthrough AHF structure from Chip $devIdx (lines=$($auxLines.Count))"
            }
            foreach ($b in $auxLines[4..($auxLines.Count - 2)]) {
                $chainedLines.Add([string]$b)
            }
        }
        $chainedLines.Add("00")
        Write-Utf8NoBom -Path $ahfOutPath -Content (($chainedLines -join "`r`n") + "`r`n")
    }

    # 11. Verify the exported AHF file and record its byte size and SHA-256 digest.
    Assert-PlainLocalFile -Path $ahfOutPath -MaxBytes $MaxAhfBytes -Label $OutputAhfName
    $ahfBytes = [System.IO.File]::ReadAllBytes($ahfOutPath)
    $ahfSha   = Get-Sha256Hex -Bytes $ahfBytes

    $status = "ok"
    $artifact = [ordered]@{
        format     = "an231e04-primary-ahf"
        filename   = $OutputAhfName
        byte_count = $ahfBytes.Length
        sha256     = $ahfSha
    }
} catch {
    # Record runtime/COM exceptions unless the candidate was already cleanly rejected.
    if ($status -ne "rejected") {
        $status = "error"
        $diagnostics += (New-Diagnostic -Code "com_or_runtime_error" -Message "[$currentStage] $($_.Exception.Message)")
    }
} finally {
    # Release all child COM references (skipping Workspace.Clear to avoid save dialogs),
    # shut down AD2 cleanly via Close-Ad2Instance, and collect finalizers.
    $camInstances.Clear()
    $oscCam = $null; $ampCam = $null; $oscParam = $null; $ampParam = $null
    $oscOut = $null; $ampIn = $null; $ampOut = $null; $ioCell = $null; $ioIn = $null; $modeOpt = $null
    $auxChip = $null; $chip = $null; $workspace = $null
    Close-Ad2Instance -App $ad2App -PidToKill $ownedAd2Pid
    $ad2App = $null
    $ownedAd2Pid = $null
    [System.GC]::Collect()
    [System.GC]::WaitForPendingFinalizers()
}

# Surface any post-run COM cleanup failure in the receipt.
if ($cleanupFailed) {
    $status = "error"
    $artifact = $null
    $diagnostics += (New-Diagnostic -Code "com_cleanup_failed" -Message $cleanupDiagnostic)
}

# Assemble and atomically write result.json for the Python caller.
$receiptObj = [ordered]@{
    schema_version = 1
    request_id     = $requestId
    circuit_sha256 = $circuitSha
    profile_id     = $profileId
    status         = $status
    backend        = $ExpectedBackend
    build          = $buildString
    diagnostics    = $diagnostics
}
if ($status -eq "ok" -and $null -ne $artifact) {
    $receiptObj["artifact"] = $artifact
}

if (Test-Path -LiteralPath $JobDirectory -PathType Container) {
    $resultPath = Join-Path $JobDirectory "result.json"
    Write-AtomicJson -TargetPath $resultPath -Object $receiptObj
}

if ($cleanupFailed) {
    exit 1
}
exit 0