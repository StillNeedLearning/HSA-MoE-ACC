[CmdletBinding()]
param(
    [ValidateRange(1,65535)] [int]$Port = 8786,
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$node = (Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$baseUrl = "http://127.0.0.1:$Port/"
$hash = [System.Security.Cryptography.SHA256]::Create()
try {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($PSScriptRoot.ToLowerInvariant())
    $instance = [System.BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
} finally { $hash.Dispose() }

function Get-VisualStatus {
    try {
        $request = [System.Net.HttpWebRequest]::Create($baseUrl + 'health')
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 800
        $request.ReadWriteTimeout = 800
        $response = $request.GetResponse()
        try {
            $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
            try { $record = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        } finally { $response.Dispose() }
        if ($record.ok -and $record.app -eq 'lfm3-omni-2b-visual' -and $record.instance -eq $instance) { return $record }
    } catch { return $null }
}

$status = Get-VisualStatus
if (-not $status) {
    $probe = [System.Net.Sockets.TcpClient]::new()
    try {
        $busy = $false
        try { $probe.Connect('127.0.0.1',$Port); $busy = $probe.Connected } catch [System.Net.Sockets.SocketException] {}
    } finally { $probe.Dispose() }
    if ($busy) { throw "Port $Port is occupied by another service. Run Start-Visual.ps1 -Port 8787 or choose another port." }
    $service = Start-Process -FilePath $node -ArgumentList @('server.mjs','--port',"$Port") -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    for ($i=0; $i -lt 35; $i++) {
        Start-Sleep -Milliseconds 160
        $status = Get-VisualStatus
        if ($status -or $service.HasExited) { break }
    }
    if (-not $status) { throw "Visualizer did not start. For diagnostics run node server.mjs --port $Port from $PSScriptRoot" }
}
Write-Host "LFM3-Omni-2B Accelerator Visualizer  $baseUrl  PID $($status.pid)"
if (-not $NoBrowser) { Start-Process -FilePath $baseUrl }
