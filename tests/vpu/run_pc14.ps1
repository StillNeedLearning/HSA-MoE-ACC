param([string]$Bin = 'D:/Xilinx/Vivado/2018.2/bin', [switch]$Upstream,
      [ValidateSet(1,2)][int]$LongLanes=2, [switch]$Conflict, [switch]$ConflictB,
      [ValidateSet('pc14','vectors','stress','routing','integration','team','checks','compare')][string]$Suite = 'pc14')
$ErrorActionPreference = 'Stop'
if ($LongLanes -ne 2 -and ($Upstream -or $Suite -in @('pc14','compare','checks','team'))) {
    throw 'This configuration uses two long lanes'
}
$p = (Resolve-Path "$PSScriptRoot/../../third_party/opentpu/rtl").Path
$Bin = (Resolve-Path $Bin).Path
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$work = Join-Path (Split-Path -Parent $root) ("vpu_runs/$Suite-" + [guid]::NewGuid())
$tempDir = New-Item -ItemType Directory -Path "$work/tmp" -Force
$oldTemp, $oldTmp, $oldTmpDir = $env:TEMP, $env:TMP, $env:TMPDIR
Write-Host "Simulation logs in $work"
Push-Location $work
try {
    $env:TEMP = $env:TMP = $env:TMPDIR = $tempDir.FullName
    $pass = '^PASS PC14 '
    $top = "tb_$Suite"
    if ($Suite -eq 'compare') { $top = 'tb_pc14' }
    if ($Upstream -and $Suite -notin @('pc14','vectors','compare')) { throw 'This suite requires HSA' }
    if ($Suite -eq 'team') {
        $pass = '^PASS TEAM '
        & python -B "$PSScriptRoot/chains.py"
        if ($LASTEXITCODE) { throw 'Program generation failed' }
    }
    elseif ($Suite -eq 'checks') {
        $pass = '^PASS CHECKS '
        & python -B "$PSScriptRoot/check_cases.py"
        if ($LASTEXITCODE) { throw 'Preflight case generation failed' }
    }
    elseif ($Suite -eq 'integration') { $pass = '^PASS INTEGRATION ' }
    elseif ($Suite -notin @('pc14','compare')) {
        $top = 'tb_vectors'
        $options = @()
        if ($Suite -eq 'stress') { $options += '--stress' }
        if ($Upstream -or $Suite -eq 'routing') { $options += '--argmax' }
        & python -B "$PSScriptRoot/golden.py" vectors.txt @options
        if ($LASTEXITCODE) { throw 'Golden model failed' }
        $pass = '^PASS VECTORS '
    }
    # Vivado 2018.2 requires declarations before use. Keep upstream files intact.
    $x = Get-Content "$p/vpu/otpu_vpu.sv" -Raw
    $x = $x.Replace('  logic en;', '').Replace('  localparam bit C8', "  logic en;`n  wire beg_c;`n  localparam bit C8")
    $x = $x.Replace('wire           beg_c =','assign beg_c =')
    Set-Content -Encoding ascii otpu_vpu.sv $x
    $sources = @()
    if ($Conflict -or $ConflictB) {
        if ($Conflict -and $ConflictB) { throw 'Select one conflict port' }
        if ($ConflictB) { $sources += @('-d','LOSE_B') }
        if ($Suite -ne 'integration') { throw 'Conflict requires integration' }
        $sources += @('-d','TM_CONFLICT')
    }
    if ($Suite -in @('routing','integration','compare')) { $sources += @('-d','HSA_ROUTING') }
    if ($LongLanes -eq 1) { $sources += @('-d','HSA_CL1') }
    if ($Suite -eq 'stress') {
        $sources += @('-d','HSA_STRESS')
        $pass = '^PASS STRESS '
    }
    if (!$Upstream) { $sources += @('-d','HSA_TEST','-i',"$root/rtl/include") }
    foreach ($line in Get-Content "$root/rtl/filelists/hsa_vpu.f") {
        $file = $line.Trim()
        if ($file -notlike '*.sv') { continue }
        if ($Upstream -and $file -notlike 'third_party/*') { continue }
        if ($file -like '*/otpu_vpu.sv') { $sources += 'otpu_vpu.sv' }
        else { $sources += "$root/$file" }
    }
    if ($Suite -eq 'integration') {
        $sources += @("$p/tech/generic/otpu_tech_ram.sv","$p/seq/otpu_seq.sv","$p/mem/otpu_tmem.sv")
    }
    if ($Suite -eq 'team') {
        $sources += @("$p/tech/generic/otpu_tech_ram.sv","$p/seq/otpu_seq.sv",
                      "$p/vpu/otpu_quant.sv","$p/mem/otpu_actram.sv")
        # Extract only the team RTL from local Git objects. Never switch branches.
        $pins = [ordered]@{
            'a78a2653b1ce32a82ead99bc1ba416752f70191f' = @('tmem/derived/hsa_tmem_ram_b.sv','tmem/hsa_tmem_base.sv','tmem/hsa_tmem.sv')
            'a41e2b41ef969a867ab1e0c1550133127737e15e' = @('quant/hsa_quant.sv','quant/hsa_actram.sv')
        }
        foreach ($rev in $pins.Keys) {
            foreach ($unit in $pins[$rev]) {
                $name = Split-Path -Leaf $unit
                $lines = & git -C $root show "${rev}:rtl/$unit"
                if ($LASTEXITCODE) { throw "Missing team RTL $rev. See tests/vpu/README.md" }
                Set-Content -Encoding utf8 -Path $name -Value $lines
                $sources += $name
            }
        }
    }
    & "$bin/xvlog.bat" -sv @sources "$PSScriptRoot/$top.sv"
    if ($LASTEXITCODE) { throw 'xvlog failed' }
    & "$Bin/xelab.bat" "work.$top" -s $Suite -mt off -timescale 1ns/1ps
    if ($LASTEXITCODE) { throw 'xelab failed' }
    & "$Bin/xsim.bat" $Suite -runall
    if ($LASTEXITCODE -or !(Select-String -Path xsim.log -Pattern $pass -Quiet)) {
        throw "$Suite failed. Check xsim.log"
    }
} finally {
    $env:TEMP, $env:TMP, $env:TMPDIR = $oldTemp, $oldTmp, $oldTmpDir
    Pop-Location
}
