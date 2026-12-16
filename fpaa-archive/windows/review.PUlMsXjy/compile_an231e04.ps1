<#
.SYNOPSIS
    Compiles a validated AN231E04 FPAA circuit request into a primary AHF payload via AnadigmDesigner2 COM automation.

.DESCRIPTION
    Standalone native Windows PowerShell compiler worker invoked by compile_circuit or an operator.
    Validates the job directory, request.json, and trusted profile before touching COM.
    Records wrapper PID and start timestamp in process.json, instantiates AnadigmDesigner2.Application,
    builds the AN231E04 workspace with two CAMs, sets verified parameters/clocks/IO, wires contacts,
    exports the primary AHF via WriteConfigData(path, 0), ensures strict COM teardown, and writes an
    atomic receipt.json with byte count and SHA-256.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$JobDirectory,

    [Parameter(Mandatory = $true, Position = 1)]
    [string]$ProfilePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# --- Constants & Bounds ---
$MaxRequestBytes   = 65536
$MaxProfileBytes   = 131072
$MaxDiagnosticLen  = 2048
$ExpectedTarget    = "AN231E04"
$An231e04ChipCode  = 9
$ExportModePrimary = 0
$Utf8NoBom         = New-Object System.Text.UTF8Encoding($false)

# --- Helper Functions ---

function Write-Utf8Atomic {
    param(
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $parentDir = Split-Path -Parent $TargetPath
    $tmpName   = ".tmp_{0}_{1}.tmp" -f ([System.IO.Path]::GetFileName($TargetPath)), ([System.Guid]::NewGuid().ToString("N"))
    $tmpPath   = Join-Path $parentDir $tmpName

    [System.IO.File]::WriteAllText($tmpPath, $Content, $Utf8NoBom)
    if (Test-Path -LiteralPath $TargetPath) {
        [System.IO.File]::Replace($tmpPath, $TargetPath, $null)
    } else {
        [System.IO.File]::Move($tmpPath, $TargetPath)
    }
}

function Format-BoundedDiagnostic {
    param(
        [string]$Message,
        [string]$SourcePath = "",
        [Nullable[int]]$HResult = $null
    )
    $parts = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($SourcePath)) {
        $parts.Add("source=$SourcePath")
    }
    if ($null -ne $HResult) {
        $parts.Add(("hresult=0x{0:X8}" -f $HResult))
    }
    if (-not [string]::IsNullOrWhiteSpace($Message)) {
        $clean = ($Message -replace "\s+", " ").Trim()
        $parts.Add($clean)
    }
    $joined = $parts -join " | "
    if ($joined.Length -gt $MaxDiagnosticLen) {
        return $joined.Substring(0, $MaxDiagnosticLen)
    }
    return $joined
}

function Test-RegularFileBounded {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][int]$MaxBytes,
        [Parameter(Mandatory = $true)][string]$Label
    )
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw [System.ArgumentException]::new("$Label path is empty.")
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw [System.IO.FileNotFoundException]::new("$Label does not exist or is not a regular file: $Path")
    }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::Directory) {
        throw [System.IO.IOException]::new("$Label is a directory, not a regular file: $Path")
    }
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw [System.IO.IOException]::new("$Label must be a regular file, not a reparse point/symlink: $Path")
    }
    if ($item.Length -le 0 -or $item.Length -gt $MaxBytes) {
        throw [System.IO.InvalidDataException]::new("$Label size ($($item.Length) bytes) exceeds allowed bounds (1..$MaxBytes).")
    }
    return $item
}

function Test-IsFiniteNumber {
    param([object]$Value)
    if ($null -eq $Value -or $Value -is [bool] -or $Value -is [string]) {
        return $false
    }
    try {
        $d = [double]$Value
        return (-not [double]::IsNaN($d)) -and (-not [double]::IsInfinity($d))
    } catch {
        return $false
    }
}

function Get-ObjectPropertyNames {
    param([object]$Obj)
    if ($null -eq $Obj) { return @() }
    return @($Obj.PSObject.Properties | ForEach-Object { $_.Name })
}

function Assert-ExactKeys {
    param(
        [Parameter(Mandatory = $true)][object]$Obj,
        [Parameter(Mandatory = $true)][string[]]$AllowedKeys,
        [Parameter(Mandatory = $true)][string[]]$RequiredKeys,
        [Parameter(Mandatory = $true)][string]$Context
    )
    if ($null -eq $Obj -or $Obj -is [System.Collections.IEnumerable] -and -not ($Obj -is [pscustomobject])) {
        throw [System.IO.InvalidDataException]::new("$Context must be a JSON object.")
    }
    $actual = Get-ObjectPropertyNames -Obj $Obj
    foreach ($req in $RequiredKeys) {
        if ($actual -notcontains $req) {
            throw [System.IO.InvalidDataException]::new("$Context missing required key '$req'.")
        }
    }
    foreach ($act in $actual) {
        if ($AllowedKeys -notcontains $act) {
            throw [System.IO.InvalidDataException]::new("$Context contains unexpected key '$act'.")
        }
    }
}

function Classify-ComFailure {
    param([System.Exception]$Exception)
    $msg = $Exception.Message
    $hr  = $Exception.HResult
    # Known candidate-dependent AnadigmDesigner2 COM errors (e.g. out-of-range, unachievable capacitor/clock synthesis, invalid topology)
    $candidatePatterns = @(
        "out of range",
        "cannot be realized",
        "parameter value",
        "invalid parameter",
        "clock frequency",
        "capacitor ratio",
        "connection failed",
        "cannot connect"
    )
    foreach ($pat in $candidatePatterns) {
        if ($msg -match [regex]::Escape($pat)) {
            return "rejected"
        }
    }
    # License, COM activation, ProgID/CLSID, RPC, or unknown system failures
    return "error"
}

function Release-ComSafely {
    param([ref]$ComRef)
    if ($null -ne $ComRef.Value) {
        try {
            [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($ComRef.Value)
        } catch {
            # Ignore individual RCW release errors; outer Quit/process verification handles hard failure
        } finally {
            $ComRef.Value = $null
        }
    }
}

function Get-ComItemByName {
    param(
        [Parameter(Mandatory = $true)]$Collection,
        [Parameter(Mandatory = $true)][string]$Name
    )
    try {
        $direct = $Collection.Item($Name)
        if ($null -ne $direct) { return $direct }
    } catch {}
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

# --- Main Execution ---

$exitCode       = 1
$status         = "error"
$code           = "validation_error"
$diagnostic     = ""
$currentSource  = ""
$currentHResult = $null
$ahfOutPath     = ""
$receiptPath    = ""
$processPath    = ""
$bytesWritten   = 0
$sha256Hex      = ""
$savedAd2Path   = $null
$startTimeUtc   = [DateTime]::UtcNow.ToString("o")

try {
    # 1. Validate JobDirectory & Input Files Before Touching COM
    if ([string]::IsNullOrWhiteSpace($JobDirectory) -or -not (Test-Path -LiteralPath $JobDirectory -PathType Container)) {
        throw [System.IO.DirectoryNotFoundException]::new("JobDirectory does not exist: $JobDirectory")
    }
    $jobDirItem = Get-Item -LiteralPath $JobDirectory -Force
    if ($jobDirItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw [System.IO.IOException]::new("JobDirectory must not be a reparse point/symlink: $JobDirectory")
    }
    $resolvedJobDir = $jobDirItem.FullName
    $requestPath    = Join-Path $resolvedJobDir "request.json"
    $receiptPath    = Join-Path $resolvedJobDir "receipt.json"
    $processPath    = Join-Path $resolvedJobDir "process.json"
    $ahfOutPath     = Join-Path $resolvedJobDir "circuit.ahf"

    $currentSource = $ProfilePath
    $profileFile   = Test-RegularFileBounded -Path $ProfilePath -MaxBytes $MaxProfileBytes -Label "Profile"
    $resolvedProfilePath = $profileFile.FullName

    $currentSource = $requestPath
    $null = Test-RegularFileBounded -Path $requestPath -MaxBytes $MaxRequestBytes -Label "request.json"

    # Parse JSON strictly
    $currentSource = $resolvedProfilePath
    $profileRaw = [System.IO.File]::ReadAllText($resolvedProfilePath, $Utf8NoBom)
    $profileObj = $profileRaw | ConvertFrom-Json

    $currentSource = $requestPath
    $requestRaw = [System.IO.File]::ReadAllText($requestPath, $Utf8NoBom)
    $requestObj = $requestRaw | ConvertFrom-Json

    # Validate Profile Shape
    $currentSource = $resolvedProfilePath
    Assert-ExactKeys -Obj $profileObj `
        -AllowedKeys @("profile_id", "target", "chip_type", "clock", "io", "modules", "wires", "fixed_options", "save_ad2_private_root") `
        -RequiredKeys @("profile_id", "target", "modules", "wires") `
        -Context "profile"

    if ($profileObj.target -ne $ExpectedTarget) {
        throw [System.IO.InvalidDataException]::new("Profile target '$($profileObj.target)' does not match '$ExpectedTarget'.")
    }
    if ([string]::IsNullOrWhiteSpace([string]$profileObj.profile_id)) {
        throw [System.IO.InvalidDataException]::new("Profile profile_id must be non-empty.")
    }

    # Validate Request Shape
    $currentSource = $requestPath
    Assert-ExactKeys -Obj $requestObj `
        -AllowedKeys @("target", "profile_id", "modules", "wires", "save_ad2") `
        -RequiredKeys @("target", "profile_id", "modules", "wires") `
        -Context "request.json"

    if ($requestObj.target -ne $ExpectedTarget) {
        $code = "rejected"
        throw [System.IO.InvalidDataException]::new("Request target '$($requestObj.target)' does not match '$ExpectedTarget'.")
    }
    if ($requestObj.profile_id -ne $profileObj.profile_id) {
        $code = "rejected"
        throw [System.IO.InvalidDataException]::new("Request profile_id '$($requestObj.profile_id)' does not match profile '$($profileObj.profile_id)'.")
    }

    # Validate Modules (expecting exact two CAMs matching profile IDs, types, and finite bounds)
    $profModules = @($profileObj.modules)
    $reqModules  = @($requestObj.modules)
    if ($profModules.Count -ne 2 -or $reqModules.Count -ne 2) {
        $code = "rejected"
        throw [System.IO.InvalidDataException]::new("Exactly 2 CAM modules are required (profile=$($profModules.Count), request=$($reqModules.Count)).")
    }

    $profModMap = @{}
    foreach ($pm in $profModules) {
        Assert-ExactKeys -Obj $pm -AllowedKeys @("id", "type", "cam_name", "parameters") -RequiredKeys @("id", "type", "parameters") -Context "profile.modules[]"
        $profModMap[[string]$pm.id] = $pm
    }

    $validatedModules = New-Object System.Collections.Generic.List[object]
    $seenModIds = New-Object System.Collections.Generic.HashSet[string]

    foreach ($rm in $reqModules) {
        Assert-ExactKeys -Obj $rm -AllowedKeys @("id", "type", "parameters") -RequiredKeys @("id", "type", "parameters") -Context "request.modules[]"
        $modId = [string]$rm.id
        if (-not $seenModIds.Add($modId)) {
            $code = "rejected"
            throw [System.IO.InvalidDataException]::new("Duplicate module id '$modId' in request.")
        }
        if (-not $profModMap.ContainsKey($modId)) {
            $code = "rejected"
            throw [System.IO.InvalidDataException]::new("Unknown module id '$modId' for profile '$($profileObj.profile_id)'.")
        }
        $pm = $profModMap[$modId]
        if ([string]$rm.type -ne [string]$pm.type) {
            $code = "rejected"
            throw [System.IO.InvalidDataException]::new("Module '$modId' type '$($rm.type)' does not match profile type '$($pm.type)'.")
        }

        $allowedParamNames = Get-ObjectPropertyNames -Obj $pm.parameters
        $reqParamNames     = Get-ObjectPropertyNames -Obj $rm.parameters
        Assert-ExactKeys -Obj $rm.parameters -AllowedKeys $allowedParamNames -RequiredKeys $allowedParamNames -Context "request.modules[$modId].parameters"

        $paramAssignments = New-Object System.Collections.Generic.List[object]
        foreach ($pName in $allowedParamNames) {
            $pSpec = $pm.parameters.$pName
            $pVal  = $rm.parameters.$pName

            if (-not (Test-IsFiniteNumber -Value $pVal)) {
                $code = "rejected"
                throw [System.IO.InvalidDataException]::new("Module '$modId' parameter '$pName' must be a finite number.")
            }
            $numVal = [double]$pVal
            $minVal = [double]$pSpec.min
            $maxVal = [double]$pSpec.max
            if (-not (Test-IsFiniteNumber -Value $minVal) -or -not (Test-IsFiniteNumber -Value $maxVal)) {
                throw [System.IO.InvalidDataException]::new("Profile bounds for '$modId.$pName' are non-finite.")
            }
            if ($numVal -lt $minVal -or $numVal -gt $maxVal) {
                $code = "rejected"
                throw [System.ArgumentOutOfRangeException]::new($pName, "Module '$modId' parameter '$pName' ($numVal) is outside [$minVal, $maxVal].")
            }

            $comParamName = if ($pSpec.PSObject.Properties["com_name"]) { [string]$pSpec.com_name } else { $pName }
            $tolerance    = if ($pSpec.PSObject.Properties["tolerance"]) { [double]$pSpec.tolerance } else { 1e-6 }

            $paramAssignments.Add([PSCustomObject]@{
                Name         = $pName
                ComParamName = $comParamName
                Value        = $numVal
                Tolerance    = $tolerance
            })
        }

        $camLibraryName = if ($pm.PSObject.Properties["cam_name"]) { [string]$pm.cam_name } else { [string]$pm.type }
        $validatedModules.Add([PSCustomObject]@{
            Id          = $modId
            Type        = [string]$pm.type
            CamName     = $camLibraryName
            Assignments = $paramAssignments
        })
    }

    # Validate Exact Wires against Profile Topology
    $profWires = @($profileObj.wires)
    $reqWires  = @($requestObj.wires)
    if ($reqWires.Count -ne $profWires.Count) {
        $code = "rejected"
        throw [System.IO.InvalidDataException]::new("Wire count ($($reqWires.Count)) does not match profile ($($profWires.Count)).")
    }

    $normalizedProfWires = New-Object System.Collections.Generic.HashSet[string]
    foreach ($pw in $profWires) {
        Assert-ExactKeys -Obj $pw -AllowedKeys @("from_module", "from_contact", "to_module", "to_contact") -RequiredKeys @("from_module", "from_contact", "to_module", "to_contact") -Context "profile.wires[]"
        $sig = "{0}:{1}->{2}:{3}" -f $pw.from_module, $pw.from_contact, $pw.to_module, $pw.to_contact
        [void]$normalizedProfWires.Add($sig)
    }

    $validatedWires = New-Object System.Collections.Generic.List[object]
    $seenReqWires   = New-Object System.Collections.Generic.HashSet[string]
    foreach ($rw in $reqWires) {
        Assert-ExactKeys -Obj $rw -AllowedKeys @("from_module", "from_contact", "to_module", "to_contact") -RequiredKeys @("from_module", "from_contact", "to_module", "to_contact") -Context "request.wires[]"
        $sig = "{0}:{1}->{2}:{3}" -f $rw.from_module, $rw.from_contact, $rw.to_module, $rw.to_contact
        if (-not $seenReqWires.Add($sig)) {
            $code = "rejected"
            throw [System.IO.InvalidDataException]::new("Duplicate wire '$sig' in request.")
        }
        if (-not $normalizedProfWires.Contains($sig)) {
            $code = "rejected"
            throw [System.IO.InvalidDataException]::new("Route '$sig' is not permitted by profile '$($profileObj.profile_id)'.")
        }
        $validatedWires.Add($rw)
    }

    # 2. Record Wrapper PID and Start Time in process.json BEFORE Calling COM
    $currentSource = $processPath
    $procRecord = [ordered]@{
        pid            = $PID
        start_time_utc = $startTimeUtc
        job_directory  = $resolvedJobDir
        profile_id     = [string]$profileObj.profile_id
    }
    Write-Utf8Atomic -TargetPath $processPath -Content ($procRecord | ConvertTo-Json -Depth 4)

    # 3. COM Automation Execution with Strict Cleanup
    $currentSource = "COM:AnadigmDesigner2.Application"
    $ad2App     = $null
    $ad2Doc     = $null
    $workspace  = $null
    $chip       = $null
    $camInstances = @{}
    $cleanupFailed = $false
    $cleanupErrorMsg = ""

    # Snapshot pre-existing AnadigmDesigner2 processes so we can verify owned instance exit
    $preExistingAd2Pids = @(Get-Process -Name "AnadigmDesigner2*" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)

    try {
        $ad2App = New-Object -ComObject AnadigmDesigner2.Application
        $ad2App.Document.OpenNew() | Out-Null
        $ad2Doc = $ad2App.Document
        $workspace = $ad2App.Workspace
        if ($null -eq $workspace) {
            throw [System.InvalidOperationException]::new("AnadigmDesigner2.Application.Workspace is null after OpenNew().")
        }

        $chipType = if ($profileObj.PSObject.Properties["chip_type"]) { [int]$profileObj.chip_type } else { $An231e04ChipCode }
        $chip = $workspace.Chips.Add($chipType)

        # Apply verified fixed options, clock, and IO configuration from profile
        if ($profileObj.PSObject.Properties["fixed_options"] -and $null -ne $profileObj.fixed_options) {
            foreach ($optName in (Get-ObjectPropertyNames -Obj $profileObj.fixed_options)) {
                $optVal = $profileObj.fixed_options.$optName
                if ($chip.PSObject.Properties[$optName]) {
                    $chip.$optName = $optVal
                } else {
                    $propObj = Get-ComItemByName -Collection $chip.CustomProperties -Name $optName
                    $propObj.Value = $optVal
                }
            }
        }
        if ($profileObj.PSObject.Properties["clock"] -and $null -ne $profileObj.clock) {
            foreach ($clkName in (Get-ObjectPropertyNames -Obj $profileObj.clock)) {
                $clkSpec = $profileObj.clock.$clkName
                $clkObj = Get-ComItemByName -Collection $chip.Clocks -Name $clkName
                if ($clkSpec -is [pscustomobject]) {
                    foreach ($cProp in (Get-ObjectPropertyNames -Obj $clkSpec)) {
                        $clkObj.$cProp = $clkSpec.$cProp
                    }
                } else {
                    $clkObj.Frequency = [double]$clkSpec
                }
            }
        }
        if ($profileObj.PSObject.Properties["io"] -and $null -ne $profileObj.io) {
            foreach ($ioName in (Get-ObjectPropertyNames -Obj $profileObj.io)) {
                $ioObj = Get-ComItemByName -Collection $chip.IOCells -Name $ioName
                $ioObj.Value = $profileObj.io.$ioName
            }
        }

        # Add the two CAMs and assign parameters with read-back coercion detection
        foreach ($mod in $validatedModules) {
            $currentSource = "COM:Cams.Add($($mod.CamName))"
            $camObj = $chip.Cams.Add($mod.CamName)
            $camInstances[$mod.Id] = $camObj

            foreach ($assign in $mod.Assignments) {
                $currentSource = "COM:$($mod.Id).Parameters($($assign.ComParamName))"
                $paramObj = Get-ComItemByName -Collection $camObj.Parameters -Name $assign.ComParamName
                $paramObj.Value = $assign.Value

                # Read back immediately to detect silent Designer coercion
                $readBack = [double]$paramObj.Value
                if ([Math]::Abs($readBack - $assign.Value) -gt $assign.Tolerance) {
                    $status = "rejected"
                    $code   = "coerced_value"
                    throw [System.InvalidOperationException]::new(
                        "AnadigmDesigner2 silently adjusted '$($mod.Id).$($assign.Name)' from $($assign.Value) to $readBack."
                    )
                }
            }
        }

        # Wire the two contacts using Contact.ConnectWire and verify IsConnected
        foreach ($wire in $validatedWires) {
            $currentSource = "COM:Wire($($wire.from_module).$($wire.from_contact)->$($wire.to_module).$($wire.to_contact))"
            $srcCam = $camInstances[[string]$wire.from_module]
            $dstCam = $camInstances[[string]$wire.to_module]
            $srcContact = Get-ComItemByName -Collection $srcCam.Contacts -Name ([string]$wire.from_contact)
            $dstContact = Get-ComItemByName -Collection $dstCam.Contacts -Name ([string]$wire.to_contact)
            $srcContact.ConnectWire($dstContact) | Out-Null
            if (-not $srcContact.IsConnected) {
                throw [System.InvalidOperationException]::new(
                    "ConnectWire did not connect '$($wire.from_module).$($wire.from_contact)->$($wire.to_module).$($wire.to_contact)'."
                )
            }
        }

        # Optional per-job AD2 document saved ONLY under the trusted profile's private root
        $wantSaveAd2 = $false
        if ($requestObj.PSObject.Properties["save_ad2"] -and ($requestObj.save_ad2 -eq $true)) {
            $wantSaveAd2 = $true
        }
        if ($wantSaveAd2) {
            if (-not $profileObj.PSObject.Properties["save_ad2_private_root"] -or [string]::IsNullOrWhiteSpace([string]$profileObj.save_ad2_private_root)) {
                throw [System.InvalidOperationException]::new("save_ad2 requested, but profile does not define save_ad2_private_root.")
            }
            $privateRoot = [string]$profileObj.save_ad2_private_root
            if (-not (Test-Path -LiteralPath $privateRoot -PathType Container)) {
                throw [System.IO.DirectoryNotFoundException]::new("Configured save_ad2_private_root does not exist: $privateRoot")
            }
            $jobLeaf = Split-Path -Leaf $resolvedJobDir
            $savedAd2Path = Join-Path (Get-Item -LiteralPath $privateRoot).FullName ("{0}.ad2" -f $jobLeaf)
            $currentSource = $savedAd2Path
            $ad2Doc.SaveAs($savedAd2Path)
        }

        # Export selected chip only via WriteConfigData(path, 0)
        $currentSource = $ahfOutPath
        if (Test-Path -LiteralPath $ahfOutPath) {
            Remove-Item -LiteralPath $ahfOutPath -Force
        }
        $chip.WriteConfigData($ahfOutPath, $ExportModePrimary)

        if (-not (Test-Path -LiteralPath $ahfOutPath -PathType Leaf)) {
            throw [System.IO.FileNotFoundException]::new("WriteConfigData completed without producing AHF output: $ahfOutPath")
        }

        $ahfBytes = [System.IO.File]::ReadAllBytes($ahfOutPath)
        if ($ahfBytes.Length -eq 0) {
            throw [System.IO.InvalidDataException]::new("Exported AHF file is empty (0 bytes): $ahfOutPath")
        }

        $sha256 = [System.Security.Cryptography.SHA256]::Create()
        try {
            $hashBytes = $sha256.ComputeHash($ahfBytes)
            $sha256Hex = ([System.BitConverter]::ToString($hashBytes) -replace "-", "").ToLowerInvariant()
        } finally {
            $sha256.Dispose()
        }

        $bytesWritten = $ahfBytes.Length
        $status       = "ok"
        $code         = "compiled"
        $exitCode     = 0
    }
    finally {
        # Deterministic COM teardown without saving unintended changes
        $camInstances.Clear()
        $chip = $null

        if ($null -ne $workspace) {
            try {
                $workspace.Clear()
            } catch {
                $cleanupFailed = $true
                $cleanupErrorMsg = "Workspace.Clear() failed: $($_.Exception.Message)"
            }
            $workspace = $null
        }
        $ad2Doc = $null

        if ($null -ne $ad2App) {
            try {
                $ad2App.Quit()
            } catch {
                $cleanupFailed = $true
                $cleanupErrorMsg = ($cleanupErrorMsg + " App.Quit() failed: $($_.Exception.Message)").Trim()
            }
            Release-ComSafely ([ref]$ad2App)
        }

        [System.GC]::Collect()
        [System.GC]::WaitForPendingFinalizers()

        # Verify no newly spawned AnadigmDesigner2.exe process survived cleanup
        Start-Sleep -Milliseconds 150
        $surviving = @(
            Get-Process -Name "AnadigmDesigner2*" -ErrorAction SilentlyContinue |
            Where-Object { $preExistingAd2Pids -notcontains $_.Id }
        )
        if ($surviving.Count -gt 0) {
            $cleanupFailed = $true
            $pidsStr = ($surviving | ForEach-Object { $_.Id }) -join ","
            $cleanupErrorMsg = ($cleanupErrorMsg + " Owned AnadigmDesigner2 process survived Quit (PID=$pidsStr).").Trim()
        }

        if ($cleanupFailed) {
            # Preserve original diagnostic if the primary operation already failed
            if ($status -eq "ok") {
                $status     = "error"
                $code       = "cleanup_failed"
                $diagnostic = Format-BoundedDiagnostic -Message $cleanupErrorMsg -SourcePath "COM:Cleanup"
            } elseif (-not [string]::IsNullOrWhiteSpace($cleanupErrorMsg)) {
                $combined   = "$diagnostic | cleanup_warning=$cleanupErrorMsg"
                $diagnostic = Format-BoundedDiagnostic -Message $combined
            }
            $exitCode = 1
        }
    }
}
catch [System.Runtime.InteropServices.COMException] {
    $exitCode       = 1
    $currentHResult = $_.Exception.HResult
    if ($status -ne "rejected") {
        $status = Classify-ComFailure -Exception $_.Exception
        $code   = if ($status -eq "rejected") { "vendor_rejected" } else { "com_error" }
    }
    $diagnostic = Format-BoundedDiagnostic -Message $_.Exception.Message -SourcePath $currentSource -HResult $currentHResult
}
catch {
    $exitCode       = 1
    $currentHResult = $_.Exception.HResult
    if ($code -eq "rejected" -or $status -eq "rejected") {
        $status = "rejected"
        if ($code -eq "rejected") { $code = "validation_rejected" }
    } else {
        $status = "error"
        if ($code -eq "validation_error") { $code = "runtime_error" }
    }
    $diagnostic = Format-BoundedDiagnostic -Message $_.Exception.Message -SourcePath $currentSource -HResult $currentHResult
}

# 4. Write Receipt Atomically After Normal Cleanup
try {
    if (-not [string]::IsNullOrWhiteSpace($receiptPath) -and (Test-Path -LiteralPath (Split-Path -Parent $receiptPath) -PathType Container)) {
        $receipt = [ordered]@{
            status          = $status
            code            = $code
            target          = $ExpectedTarget
            profile_id      = if ($null -ne $profileObj -and $profileObj.PSObject.Properties["profile_id"]) { [string]$profileObj.profile_id } else { $null }
            finished_at_utc = [DateTime]::UtcNow.ToString("o")
        }
        if ($status -eq "ok") {
            $receipt["ahf_file"]   = [System.IO.Path]::GetFileName($ahfOutPath)
            $receipt["byte_count"] = $bytesWritten
            $receipt["sha256"]     = $sha256Hex
            if ($null -ne $savedAd2Path) {
                $receipt["ad2_saved"] = $true
            }
        } else {
            $receipt["diagnostic"] = $diagnostic
        }
        Write-Utf8Atomic -TargetPath $receiptPath -Content ($receipt | ConvertTo-Json -Depth 5)
    }
} catch {
    # If receipt persistence itself fails, force nonzero exit
    $exitCode = 1
}

exit $exitCode
