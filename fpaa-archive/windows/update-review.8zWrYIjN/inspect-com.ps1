$ErrorActionPreference = 'Stop'
function Step($name, [scriptblock]$body) {
 try { & $body; Write-Host "PASS $name" } catch { Write-Host "FAIL $name : $($_.Exception.Message)" }
}
$a = New-Object -ComObject AnadigmDesigner2.Application
try {
 $null = $a.Document.OpenNew()
 $chip = $a.Workspace.Chips.Add(9)
 $o = $chip.Cams.Add('AnadigmApex\OscillatorSine')
 $g = $chip.Cams.Add('AnadigmApex\GainInv')
 $o.Parameters('Fo').Value=80
 $g.Parameters('G').Value=1.25
 Step 'bind both profile clocks' {
  foreach ($cam in @($o,$g)) { $cam.Clocks('Clock A').ChipClock=$chip.Clocks('Clock 0'); Write-Host "readback $($cam.Name) : $($cam.Clocks('Clock A').ChipClock.Name)" }
  Write-Host "Fo $($o.Parameters('Fo').Value) G $($g.Parameters('G').Value)"
 }
 $out=$o.Contacts('Out')
 $in=$g.Contacts('In')
 Step 'connect CAM objects' { $null=$out.ConnectWire($in) }
 Step 'IsConnected property' { Write-Host $out.IsConnected }
 Step 'IsConnected(destination)' { Write-Host ($out.IsConnected($in)) }
 $cell=$chip.IOCells('IOCell1')
 $mode=$cell.Options('mode')
 Step 'SelectedChoice assignment' { $mode.SelectedChoice='Output'; Write-Host "readback $($mode.SelectedChoice)" }
 Step 'verified Output choice' { $mode.Choices('Output').Selected=$true; Write-Host "readback $($mode.Choices('Output').Selected)" }
 Step 'enumerated In endpoint' { $names=@($cell.Contacts | ForEach-Object {$_.Name}); Write-Host ($names -join ','); if ('In' -notin $names) { throw 'No enumerated In contact' } }
 Step 'string physical route' { $null=$g.Contacts('Out').ConnectWire('IOCell1\In') }
 Step 'export' { $null=$chip.WriteConfigData((Join-Path $PSScriptRoot 'direct.ahf'),0) }
} finally { $null=$a.Quit(0); Write-Host 'Quit(0) returned' }
