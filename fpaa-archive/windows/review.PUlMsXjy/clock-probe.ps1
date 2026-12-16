param($Root)
$ErrorActionPreference='Stop'
$a=New-Object -ComObject 'AnadigmDesigner2.Application'
try {
 $null=$a.Document.OpenNew()
 $c=$a.Workspace.Chips.Add(9,'EAReview')
 $o=$c.Cams.Add('AnadigmApex\OscillatorSine')
 $g=$c.Cams.Add('AnadigmApex\GainInv')
 $o.Parameters('Fo').Value=100
 $g.Parameters('G').Value=2
 $clk=$c.Clocks("Clock 0"); Write-Host "Clock 0 initial divider=$($clk.Divider)"; try { $clk.Divider=8; Write-Host "Clock 0 readback divider=$($clk.Divider) frequency=$($clk.Frequency)" } catch { Write-Host "Clock write failed: $($_.Exception.Message)" }; try { $g.Clocks("Clock A").ChipClock=$c.Clocks("Clock 1"); Write-Host "Gain Clock A readback=$($g.Clocks("Clock A").ChipClock.Name)" } catch { Write-Host "CAM clock binding failed: $($_.Exception.Message)" }
 foreach($i in $c.IOCells) {
  foreach($p in $i.Options) { Write-Host "io $($i.Name) option $($p.Name) : $(@($p.Choices | ForEach-Object {$_.Name}) -join ', ')" }
  foreach($k in $i.Contacts) { Write-Host "io $($i.Name) contact $($k.Name)" }
 }
 $null=$o.Contacts('Out').ConnectWire($g.Name+'\In')
 Write-Host "set Fo=$($o.Parameters('Fo').Value) G=$($g.Parameters('G').Value); CAM wire succeeds"
 $i=$c.IOCells('IOCell1')
 $i.Options('mode').Choices('Output').Selected=$true
 $null=$g.Contacts('Out').ConnectWire('IOCell1\In')
 Write-Host 'physical output route succeeds'
 $null=$c.WriteConfigData((Join-Path $Root 'clock-probe.ahf'),0)
 Write-Host 'wired export succeeds'
} finally { $null=$a.Quit(0); Write-Host 'Quit(0) succeeds' }
