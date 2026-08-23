[CmdletBinding()]
param(
    [string]$LibraryRoot,
    [int]$AppPort = 0,
    [switch]$SkipDocker,
    [switch]$SkipBrowser
)

function Select-LibraryRoot {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = [System.Windows.Forms.FolderBrowserDialog]::new()
    $dialog.Description = "Choose the video library folder"
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
        throw "A library folder is required."
    }
    return $dialog.SelectedPath
}

function Get-FreePort {
    $random = [System.Random]::new()
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        $port = $random.Next(20000, 60001)
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
        try {
            $listener.Start()
            return $port
        }
        catch [System.Net.Sockets.SocketException] {
        }
        finally {
            $listener.Stop()
        }
    }
    throw "Could not find a free port between 20000 and 60000."
}

if (-not $LibraryRoot) {
    $LibraryRoot = Select-LibraryRoot
}
if (-not (Test-Path -LiteralPath $LibraryRoot)) {
    New-Item -ItemType Directory -Path $LibraryRoot -Force | Out-Null
}
if (-not (Get-Item -LiteralPath $LibraryRoot).PSIsContainer) {
    throw "Library root must be a directory."
}

$resolvedRoot = (Resolve-Path -LiteralPath $LibraryRoot).Path
$probe = Join-Path $resolvedRoot ".downloader-write-$([guid]::NewGuid().ToString('N'))"
try {
    [System.IO.File]::WriteAllText($probe, "ok")
}
finally {
    if (Test-Path -LiteralPath $probe) {
        Remove-Item -LiteralPath $probe -Force
    }
}

if ($AppPort -eq 0) {
    $AppPort = Get-FreePort
}
if ($AppPort -lt 20000 -or $AppPort -gt 60000) {
    throw "AppPort must be between 20000 and 60000."
}

$composeRoot = $resolvedRoot -replace '\\', '/'
$envPath = Join-Path $PSScriptRoot ".env"
[System.IO.File]::WriteAllText($envPath, "LIBRARY_ROOT=$composeRoot`nAPP_PORT=$AppPort`n", [System.Text.UTF8Encoding]::new($false))

$url = "http://127.0.0.1:$AppPort"
if (-not $SkipDocker) {
    docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot up -d --build
    $deadline = (Get-Date).AddMinutes(2)
    $healthy = $false
    do {
        try {
            if ((Invoke-WebRequest -UseBasicParsing "$url/health" -TimeoutSec 3).Content -eq '{"status":"ok"}') {
                $healthy = $true
                break
            }
        }
        catch {
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)

    if (-not $healthy) {
        throw "Service did not become healthy at $url."
    }
}
if (-not $SkipBrowser) {
    Start-Process $url
}
