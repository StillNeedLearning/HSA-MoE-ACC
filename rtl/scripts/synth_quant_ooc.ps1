param(
    [ValidateSet('actram','quant','quant_actram','both')][string]$Unit = 'both',
    [string]$Vivado = 'D:/Xilinx/Vivado/2018.3/bin/vivado.bat'
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$tcl = Join-Path $PSScriptRoot 'synth_quant_ooc.tcl'
$units = if ($Unit -eq 'both') { 'actram','quant' } else { $Unit }
$failed = @()
foreach ($name in $units) {
    $dir = New-Item -ItemType Directory -Force -Path (Join-Path $root "output/hsa-synth/$name")
    Push-Location -LiteralPath $dir.FullName
    try {
        & $Vivado -mode batch -notrace -source $tcl -tclargs $name
        if ($LASTEXITCODE -ne 0 -or !(Select-String -Quiet -Path vivado.log -Pattern "^OOC_COMPLETE hsa_$name ")) {
            $failed += $name
        }
    } finally {
        Pop-Location
    }
}
if ($failed.Count) { throw "OOC synthesis failed for $failed. Check output/hsa-synth/<unit>/vivado.log" }
