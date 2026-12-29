param([ValidateSet(1,2)][int]$LongLanes=2, [switch]$Argmax, [switch]$Rmax, [switch]$Route, [switch]$Upstream,
      [string]$Bin='D:/Xilinx/Vivado/2018.2/bin')
$ErrorActionPreference='Stop'
$base=(Resolve-Path "$PSScriptRoot/../../..").Path
$am=[int]$Argmax.IsPresent
$rmx=[int]$Rmax.IsPresent
if ($Upstream -and ($Argmax -or $Rmax)) { throw 'Upstream has no HSA feature gates' }
$target = if ($Upstream) { 'upstream' } else { "am$am-rm$rmx" }
$work=New-Item -ItemType Directory -Path "$base/vpu_runs/ooc-cl$LongLanes-$target-$([guid]::NewGuid())" -Force
$old=$env:TEMP,$env:TMP,$env:TMPDIR
Push-Location $work.FullName
try {
    $env:TEMP=$env:TMP=$env:TMPDIR=$PWD.Path
    Write-Host "Reports in $PWD"
    & "$Bin/vivado.bat" -mode batch -source "$PSScriptRoot/ooc.tcl" -tclargs $LongLanes $am $rmx ([int]$Upstream.IsPresent)
    if ($LASTEXITCODE -or !(Test-Path vpu.dcp)) { throw 'OOC synthesis failed' }
    if ($Route) {
        $dcp = (Resolve-Path vpu.dcp).Path
        & "$Bin/vivado.bat" -mode batch -log route.log -journal route.jou -source "$PSScriptRoot/route_ooc.tcl" -tclargs $dcp
        if ($LASTEXITCODE -or !(Test-Path routed.dcp)) { throw 'OOC route failed' }
    }
} finally {
    $env:TEMP,$env:TMP,$env:TMPDIR=$old
    Pop-Location
}
