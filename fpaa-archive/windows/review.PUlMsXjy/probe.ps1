param($Root)
$ErrorActionPreference='Stop'
function Probe($Label,[scriptblock]$Action) {
  try { & $Action; Write-Host "PASS $Label" } catch { Write-Host "FAIL $Label : $($_.Exception.Message)" }
}
$a=New-Object -ComObject 'AnadigmDesigner2.Application'
try {
  Write-Host 'PASS COM activation'
  $null=$a.Document.OpenNew()
  Write-Host 'PASS OpenNew'
  Probe 'Chips.Add(type only)' { $null=$a.Workspace.Chips.Add(9) }
  $c=$a.Workspace.Chips.Add(9,'Review')
  Write-Host "PASS Chips.Add type=$($c.ChipType)"
  Probe 'Cams.Add(key only)' { $null=$c.Cams.Add('AnadigmApex\OscillatorSine') }
  $o=$c.Cams.Add('AnadigmApex\OscillatorSine',[Type]::Missing,8,5)
  $g=$c.Cams.Add('AnadigmApex\GainInv',[Type]::Missing,15,5)
  Write-Host 'PASS CAMs added'
  foreach($m in @($o,$g)) {
    foreach($p in $m.Parameters) { Write-Host "param $($m.Name) $($p.Name)=$($p.Value)" }
    foreach($k in $m.Contacts) { Write-Host "contact $($m.Name) $($k.Name)" }
    foreach($k in $m.Clocks) { Write-Host "camclock $($m.Name) $($k.Name)=$($k.ChipClock)" }
  }
  foreach($k in $c.Clocks) { Write-Host "chipclock $($k.Name) frequency=$($k.Frequency) divider=$($k.Divider)" }
  foreach($k in $c.IOCells) { Write-Host "io $($k.Name)" }
  Probe 'Gain parameter G' { $g.Parameters('G').Value=2; Write-Host "gain=$($g.Parameters('G').Value)" }
  Probe 'oscillator frequency' { $o.Parameters('Frequency').Value=100; Write-Host "frequency=$($o.Parameters('Frequency').Value)" }
  Probe 'CAM to CAM' { $null=$o.Contacts('Out').ConnectWire($g.Name+'\In') }
  Probe 'CAM to IO' { $null=$g.Contacts('Out').ConnectWire('OutputCell1\In') }
  Probe 'format 0 export' { $null=$c.WriteConfigData((Join-Path $Root 'probe.ahf'),0); Get-Item (Join-Path $Root 'probe.ahf') | Select-Object -ExpandProperty Length }
  Probe 'workspace Clear' { $null=$a.Workspace.Clear() }
  Probe 'Quit without flag' { $null=$a.Quit() }
} finally {
  Probe 'Quit(0)' { $null=$a.Quit(0) }
  $null=[Runtime.InteropServices.Marshal]::FinalReleaseComObject($a)
}
