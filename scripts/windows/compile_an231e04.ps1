param(
    [Parameter(Mandatory, Position=0)][string]$JobDirectory,
    [Parameter(Mandatory, Position=1)][string]$ProfilePath
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$MaxJsonBytes = 16384
$MaxAhfBytes  = 16384
$ExpectedTarget = "AN231E04"
$ExpectedBackend = "ad2-com"
$OutputAhfName = "design.ahf"

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Content
    )
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

function Write-AtomicJson {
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

function Assert-PlainLocalFile {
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

    # Validate candidate circuit structure and bounds before opening COM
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

    # Record wrapper process identity before activating COM
    $procRecord = [ordered]@{
        wrapper_pid    = $PID
        started_at_utc = [DateTime]::UtcNow.ToString("o")
        request_id     = $requestId
    }
    Write-AtomicJson -TargetPath $processPath -Object $procRecord

    # Activate AnadigmDesigner2 COM and record job-owned AD0/AD20 process PID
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

    $currentStage = "COM:Chips.Add"
    $chip = $workspace.Chips.Add([int]$ad2Cfg.chip_type)

    # Instantiate osc and amp CAMs and apply scalar parameters with coercion check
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

    # Bind CAM clocks to chip clocks per profile.ad2.clock_bindings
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

    # Route osc.out -> amp.in
    $currentStage = "COM:Wire_osc_to_amp"
    $oscOut = Get-ComItemByName -Collection $oscCam.Contacts -Name ([string]$ad2Cfg.osc.out_contact)
    $ampIn  = Get-ComItemByName -Collection $ampCam.Contacts -Name ([string]$ad2Cfg.amp.in_contact)
    $oscOut.ConnectWire($ampIn) | Out-Null
    if (-not $oscOut.IsConnected($ampIn)) {
        $status = "rejected"
        $diagnostics += (New-Diagnostic -Code "route_rejected" -Message "AD2 rejected wire osc.out -> amp.in" -Path "/connections/0")
        throw "Candidate rejected"
    }

    # Configure IOCell output mode BEFORE resolving its Contacts, then wire amp.out -> IOCell.In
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

    # Export primary AN231E04 AHF (chained across quad-FPAA daisy chain when daisy_chain_chips > 1)
    $currentStage = "COM:WriteConfigData"
    if (Test-Path -LiteralPath $ahfOutPath) { Remove-Item -LiteralPath $ahfOutPath -Force }
    $chainChips = 4
    if ($ad2Cfg.PSObject.Properties["daisy_chain_chips"] -and $null -ne $ad2Cfg.daisy_chain_chips) {
        $chainChips = [int]$ad2Cfg.daisy_chain_chips
    }
    if ($chainChips -le 1) {
        $chip.WriteConfigData($ahfOutPath, 0)
    } else {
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
    if ($status -ne "rejected") {
        $status = "error"
        $diagnostics += (New-Diagnostic -Code "com_or_runtime_error" -Message "[$currentStage] $($_.Exception.Message)")
    }
} finally {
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

if ($cleanupFailed) {
    $status = "error"
    $artifact = $null
    $diagnostics += (New-Diagnostic -Code "com_cleanup_failed" -Message $cleanupDiagnostic)
}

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
