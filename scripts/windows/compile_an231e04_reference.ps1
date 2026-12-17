# File: compile_an231e04_reference.ps1
# Purpose: Retain the earlier single-job AD2 worker for implementation comparison.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# Fixed oscillator -> amplifier -> output compiler for native Windows PowerShell.
param(
    [Parameter(Mandatory, Position=0)][string]$JobDirectory,
    [Parameter(Mandatory, Position=1)][string]$ProfilePath
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false, $true)

function Read-JsonFile($Path, [int]$Limit) {
    <#
    .SYNOPSIS
        Return JSON decoded from Path after checking file type and byte Limit. Throw on
        invalid input.
    #>
    $file = Get-Item -LiteralPath $Path -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -le 0 -or $file.Length -gt $Limit) {
        throw 'Invalid compiler input file.'
    }
    $utf8.GetString([IO.File]::ReadAllBytes($file.FullName)) | ConvertFrom-Json
}

function Write-JobJson($Name, $Data) {
    <#
    .SYNOPSIS
        Publish Data under Name in the current job by moving a complete UTF-8 temporary
        file.
    #>
    $path = Join-Path $job.FullName $Name
    $tmp = Join-Path $job.FullName ('.' + [guid]::NewGuid().ToString('N'))
    [IO.File]::WriteAllText($tmp, ($Data | ConvertTo-Json -Depth 8 -Compress), $utf8)
    [IO.File]::Move($tmp, $path)
}

function Assert-Keys($Object, [string[]]$Keys) {
    <#
    .SYNOPSIS
        Throw if Object has missing, unexpected or incorrectly cased fields relative to
        Keys.
    #>
    if ($Object -isnot [pscustomobject] -or @($Object.PSObject.Properties).Count -ne $Keys.Count) {
        throw 'Unexpected JSON object fields.'
    }
    foreach ($key in $Keys) {
        if ($key -cnotin $Object.PSObject.Properties.Name) { throw "Missing field $key." }
    }
}

function Test-Number($Value) {
    <#
    .SYNOPSIS
        Return true for supported finite numeric values, excluding strings and booleans.
    #>
    ($Value -is [int] -or $Value -is [long] -or $Value -is [double] -or $Value -is [decimal]) -and
        -not [double]::IsNaN($Value) -and -not [double]::IsInfinity($Value)
}

function Set-Failure($Status, $Code, $Message) {
    <#
    .SYNOPSIS
        Update the shared response with Status, Code and a sanitized Message of at most
        512 characters.
    #>
    $response.status = $Status
    $clean = ($Message -replace '[\p{C}\s]+', ' ').Trim()
    $response.diagnostics = @(@{code=$Code; message=$clean.Substring(0, [Math]::Min(512, $clean.Length))})
}

# Require a fresh job to avoid consuming outputs left by an earlier request.
$job = Get-Item -LiteralPath $JobDirectory -Force
if (-not $job.PSIsContainer -or ($job.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Expected a real compiler job directory.'
}
$ahf = Join-Path $job.FullName 'design.ahf'
foreach ($name in @('result.json', 'process.json', 'design.ahf')) {
    if (Test-Path -LiteralPath (Join-Path $job.FullName $name)) { throw 'Expected a fresh compiler job.' }
}
# Bind all subsequent receipts to a validated identity supplied by the host.
$request = Read-JsonFile (Join-Path $job.FullName 'request.json') 65536
Assert-Keys $request @('schema_version', 'request_id', 'profile_id', 'target', 'circuit_sha256', 'circuit')
if ($request.schema_version -isnot [int] -or $request.schema_version -ne 1 -or
    $request.target -cne 'AN231E04' -or $request.request_id -isnot [string] -or
    $request.request_id -cnotmatch '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$' -or
    $request.circuit_sha256 -isnot [string] -or $request.circuit_sha256 -cnotmatch '^[a-f0-9]{64}$' -or
    $request.profile_id -isnot [string] -or -not $request.profile_id.Trim()) {
    throw 'Invalid compiler request identity.'
}
$profile = Read-JsonFile $ProfilePath 131072
$response = [ordered]@{
    schema_version=1; request_id=$request.request_id; circuit_sha256=$request.circuit_sha256
    profile_id=$request.profile_id; build=$profile.ad2.build; backend='ad2-com'
    status='error'; diagnostics=@()
}
$phase = 'profile_error'
$diagnosticPath = $null
$ad2 = $null
$exitCode = 0
try {
    if ($profile.schema_version -isnot [int] -or $profile.schema_version -ne 1 -or
        $profile.profile_id -cne $request.profile_id -or $profile.verified -isnot [bool] -or
        -not $profile.verified) {
        throw 'The compiler requires a matching, verified demo profile.'
    }
    # Check the calibration and CAM contact map before opening Designer.
    $mapping = $profile.ad2
    if ($mapping.chip_type -isnot [int] -or $mapping.chip_type -ne 9 -or
        $mapping.build -isnot [string] -or -not $mapping.build.Trim() -or
        $mapping.chip_name -isnot [string] -or -not $mapping.chip_name.Trim() -or
        -not (Test-Number $mapping.master_clock_hz) -or $mapping.master_clock_hz -le 0 -or
        $mapping.clock_bindings -isnot [array] -or $mapping.clock_bindings.Count -ne 0) {
        throw 'This worker requires a qualified AN231E04 profile using Designer clock defaults.'
    }
    foreach ($cam in @($mapping.osc, $mapping.amp)) {
        foreach ($key in @('library_key', 'parameter', 'units', 'out_contact')) {
            if ($cam.$key -isnot [string] -or -not $cam.$key.Trim()) { throw "Missing CAM mapping $key." }
        }
        if (-not (Test-Number $cam.min) -or -not (Test-Number $cam.max) -or $cam.min -gt $cam.max) {
            throw 'Invalid CAM parameter bounds.'
        }
    }
    if ($null -ne $mapping.osc.in_contact -or
        $mapping.amp.in_contact -isnot [string] -or -not $mapping.amp.in_contact.Trim() -or
        $mapping.output.cell -isnot [string] -or -not $mapping.output.cell.Trim() -or
        $mapping.output.input_contact -isnot [string] -or -not $mapping.output.input_contact.Trim()) {
        throw 'Invalid native input contact mapping.'
    }

    # Attribute malformed topology and parameter errors to the candidate.
    $phase = 'candidate_invalid'
    $circuit = $request.circuit
    Assert-Keys $circuit @('schema_version', 'modules', 'connections')
    if ($circuit.schema_version -isnot [int] -or $circuit.schema_version -ne 1 -or
        $circuit.modules -isnot [array] -or $circuit.modules.Count -ne 2 -or
        $circuit.connections -isnot [array] -or $circuit.connections.Count -ne 2) {
        throw 'Expected the fixed two-module, two-route demo.'
    }
    $ids = @('osc', 'amp')
    $types = @('DEMO_OSCILLATOR', 'DEMO_AMPLIFIER')
    $settings = @('frequency_setting', 'gain_setting')
    $camMappings = @($mapping.osc, $mapping.amp)
    $values = @(0, 0)
    for ($i = 0; $i -lt 2; $i++) {
        $diagnosticPath = "/modules/$i"
        $module = $circuit.modules[$i]
        Assert-Keys $module @('id', 'type', 'params')
        if ($module.id -isnot [string] -or $module.type -isnot [string] -or
            $module.id -cne $ids[$i] -or $module.type -cne $types[$i]) {
            throw 'Unexpected demo CAM alias.'
        }
        $setting = $settings[$i]
        Assert-Keys $module.params @($setting)
        $diagnosticPath += "/params/$setting"
        $value = $module.params.$setting
        if (-not (Test-Number $value) -or $value -lt $camMappings[$i].min -or
            $value -gt $camMappings[$i].max) { throw "$setting is outside the permitted range." }
        $values[$i] = $value
    }
    # Only the two defined connections may reach the chip.
    $source = @('osc.out', 'amp.out')
    $destination = @('amp.in', 'output.in')
    for ($i = 0; $i -lt 2; $i++) {
        $diagnosticPath = "/connections/$i"
        $wire = $circuit.connections[$i]
        Assert-Keys $wire @('from', 'to')
        if ($wire.from -isnot [string] -or $wire.to -isnot [string] -or
            $wire.from -cne $source[$i] -or $wire.to -cne $destination[$i]) {
            throw 'Unexpected demo route.'
        }
    }

    # From this point a worker exception is a backend error.
    $phase = 'com_error'
    $diagnosticPath = $null
    # Publish the wrapper identity before COM activation can block.
    Write-JobJson 'process.json' @{
        pid=$PID; start_time_utc=(Get-Process -Id $PID).StartTime.ToUniversalTime().ToString('o')
        request_id=$request.request_id
    }
    $ad2 = New-Object -ComObject 'AnadigmDesigner2.Application'
    $null = $ad2.Document.OpenNew()
    $chip = $ad2.Workspace.Chips.Add(9, $mapping.chip_name)
    $instances = @(
        $chip.Cams.Add($mapping.osc.library_key, [Type]::Missing, 8, 5)
        $chip.Cams.Add($mapping.amp.library_key, [Type]::Missing, 15, 5)
    )
    for ($i = 0; $i -lt 2; $i++) {
        $parameter = $instances[$i].Parameters($camMappings[$i].parameter)
        # Compare readback with the request before accepting the programmed value.
        $parameter.Value = $values[$i]
        if (-not (Test-Number $parameter.Value) -or [double]$parameter.Value -ne [double]$values[$i]) {
            Set-Failure 'rejected' 'coerced_value' 'Designer returned a different parameter value.'
            $response.diagnostics[0].path = "/modules/$i/params/$($settings[$i])"
            break
        }
    }
    if ($response.status -ne 'rejected') {
        $null = $instances[0].Contacts($mapping.osc.out_contact).ConnectWire(
            $instances[1].Name + '\' + $mapping.amp.in_contact)
        $null = $instances[1].Contacts($mapping.amp.out_contact).ConnectWire(
            $mapping.output.cell + '\' + $mapping.output.input_contact)
        # Export only after wiring succeeds and bind the result to its length and digest.
        $null = $chip.WriteConfigData($ahf, 0)
        $artifact = Get-Item -LiteralPath $ahf
        if ($artifact.PSIsContainer -or ($artifact.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            $artifact.Length -le 0 -or $artifact.Length -gt 16384) { throw 'Invalid AHF export size or type.' }
        $response.artifact = @{
            format='an231e04-primary-ahf'; filename='design.ahf'; byte_count=$artifact.Length
            sha256=(Get-FileHash -LiteralPath $ahf -Algorithm SHA256).Hash.ToLowerInvariant()
        }
        $response.status = 'ok'
    }
} catch {
    $status = if ($phase -eq 'candidate_invalid') { 'rejected' } else { 'error' }
    Set-Failure $status $phase $_.Exception.Message
    if ($diagnosticPath) { $response.diagnostics[0].path = $diagnosticPath }
} finally {
    # A failed Designer shutdown invalidates the export even if the file exists.
    if ($null -ne $ad2) {
        try { $null = $ad2.Quit(0) } catch {
            $response.Remove('artifact')
            if ($response.status -eq 'ok') {
                Set-Failure 'error' 'cleanup_failed' $_.Exception.Message
            } else {
                $response.status = 'error'
                $response.diagnostics += @{code='cleanup_failed'; message='Designer Quit failed.'}
            }
            $exitCode = 1
        }
    }
}
Write-JobJson 'result.json' $response
exit $exitCode
