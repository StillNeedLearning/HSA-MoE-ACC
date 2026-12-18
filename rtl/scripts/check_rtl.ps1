# Native PowerShell entry. The Linux checks use the existing OpenTPU distribution.
param([string]$Unit = '', [ValidateRange(0,3)][int]$Profile = 0,
      [string]$Distribution = 'OpenTPU-Ubuntu',
      [ValidateRange(0,2)][int]$IssueMode)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$arguments = @('-d', $Distribution, '--cd', $root, '--exec', 'bash', 'rtl/scripts/check_rtl.sh')
if (!$Unit -and ($PSBoundParameters.ContainsKey('IssueMode') -or $PSBoundParameters.ContainsKey('Profile'))) { $Unit = 'top' }
if ($Unit) { $arguments += @($Unit, "$Profile") }
if ($PSBoundParameters.ContainsKey('IssueMode')) { $arguments += "$IssueMode" }
& wsl.exe @arguments
exit $LASTEXITCODE
