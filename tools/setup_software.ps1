param([string]$BasePython = "$env:USERPROFILE\anaconda3\python.exe")
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$environmentRoot = Join-Path $projectRoot '.venv'
& $BasePython -m venv --without-pip --system-site-packages $environmentRoot
if ($LASTEXITCODE -ne 0) { throw 'Cannot create project Python environment.' }
$projectPython = Join-Path $environmentRoot 'Scripts\python.exe'
$temporaryRoot = Join-Path $projectRoot 'output\tmp'
New-Item -ItemType Directory -Path $temporaryRoot -Force | Out-Null
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
try {
    $env:TEMP = $temporaryRoot
    $env:TMP = $temporaryRoot
    & $projectPython -m pip install --disable-pip-version-check --only-binary=:all: -r (Join-Path $projectRoot 'configs\requirements-software.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot install project dependencies.' }
    & $projectPython -c "import numpy,pytest,torch,transformers; print('Software environment imports OK')"
    if ($LASTEXITCODE -ne 0) { throw 'Cannot import software dependencies.' }
} finally {
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
}
