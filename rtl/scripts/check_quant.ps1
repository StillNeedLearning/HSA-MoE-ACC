# Run from Windows. Only local verification outputs are written, no bitstream.
param(
    [string]$Python = 'python',
    [string]$VivadoBin = 'D:/Xilinx/Vivado/2018.3/bin',
    [string]$Distribution = 'Ubuntu-24.04'
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
function Invoke-QuantCheck {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Failed ($LASTEXITCODE): $Program $Arguments"
    }
}
Push-Location -LiteralPath $root
try {
    $out = 'output/preflight'
    foreach ($tool in 'xvlog', 'xelab', 'xsim') {
        if (!(Test-Path -LiteralPath (Join-Path $VivadoBin "$tool.bat"))) {
            throw "Missing $tool.bat in $VivadoBin"
        }
    }
    Invoke-QuantCheck $Python @('-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                                '--rootdir=tests', 'tests/test_quant_golden.py')
    Invoke-QuantCheck 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                                        'rtl/scripts/check_rtl.ps1', '-Distribution', $Distribution)
    foreach ($mode in 'actram', 'hsa-actram') {
        $options = @('-B', 'tools/run_actram.py', '--bin', $VivadoBin, '--out', "$out/$mode")
        if ($mode -eq 'hsa-actram') { $options += '--hsa' }
        Invoke-QuantCheck $Python $options
    }
    $options = @('-B', 'tools/run_quant.py', '--bin', $VivadoBin, '--out', $out)
    Invoke-QuantCheck $Python $options
    Invoke-QuantCheck $Python ($options + '--hsa')
    Invoke-QuantCheck $Python @('-B', 'tools/compare_quant_runs.py', '--out', $out)
    foreach ($seed in '0xace1', '0x1d0f') {
        Invoke-QuantCheck $Python ($options + @('--paired', $seed))
    }
    Invoke-QuantCheck $Python @('-B', 'tools/replay_quant_window.py', '--bin', $VivadoBin,
                                '--out', "$out/qst-window")
    Write-Output "PASS QUANT and ACT RAM module checks. See $out"
} finally {
    Pop-Location
}
