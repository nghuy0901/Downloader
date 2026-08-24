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
    $dialog.Description = "Chọn thư mục gốc để lưu thư viện video"
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
        throw "Bạn cần chọn một thư mục thư viện."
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
    throw "Không tìm thấy cổng trống trong khoảng 20000-60000."
}

function Get-SavedPort([string]$EnvPath) {
    if (Test-Path -LiteralPath $EnvPath) {
        $portLine = Get-Content -LiteralPath $EnvPath | Where-Object { $_ -match '^APP_PORT=\d+$' } | Select-Object -First 1
        if ($portLine) {
            $savedPort = [int]($portLine -replace '^APP_PORT=', '')
            if ($savedPort -ge 20000 -and $savedPort -le 60000) {
                return $savedPort
            }
        }
    }
    return 0
}

function ConvertTo-ComposeDotenvLiteral([string]$Value) {
    $escapedValue = $Value.Replace("'", "\'")
    return "'" + $escapedValue + "'"
}

if (-not $LibraryRoot) {
    $LibraryRoot = Select-LibraryRoot
}
if (-not (Test-Path -LiteralPath $LibraryRoot)) {
    try {
        New-Item -ItemType Directory -Path $LibraryRoot -Force -ErrorAction Stop | Out-Null
    }
    catch {
        throw "Không thể tạo thư mục thư viện '$LibraryRoot'. Chi tiết: $($_.Exception.Message)"
    }
}
if (-not (Get-Item -LiteralPath $LibraryRoot).PSIsContainer) {
    throw "Thư mục thư viện phải là một thư mục."
}

$resolvedRoot = (Resolve-Path -LiteralPath $LibraryRoot).Path
$probe = Join-Path $resolvedRoot ".downloader-write-$([guid]::NewGuid().ToString('N'))"
try {
    try {
        [System.IO.File]::WriteAllText($probe, "ok")
    }
    catch {
        throw "Không thể ghi vào thư mục thư viện '$resolvedRoot'. Chi tiết: $($_.Exception.Message)"
    }
}
finally {
    if (Test-Path -LiteralPath $probe) {
        Remove-Item -LiteralPath $probe -Force
    }
}

$envPath = Join-Path $PSScriptRoot ".env"
if ($AppPort -eq 0) {
    $AppPort = Get-SavedPort $envPath
    if ($AppPort -eq 0) {
        $AppPort = Get-FreePort
    }
}
if ($AppPort -lt 20000 -or $AppPort -gt 60000) {
    throw "AppPort phải nằm trong khoảng 20000-60000."
}

$composeRoot = $resolvedRoot -replace '\\', '/'
$libraryRootLiteral = ConvertTo-ComposeDotenvLiteral $composeRoot
[System.IO.File]::WriteAllText($envPath, "LIBRARY_ROOT=$libraryRootLiteral`nAPP_PORT=$AppPort`n", [System.Text.UTF8Encoding]::new($false))

$url = "http://127.0.0.1:$AppPort"
if (-not $SkipDocker) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "Bạn cần cài Docker Desktop và bảo đảm lệnh docker dùng được."
    }
    docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot up -d --build
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose thất bại với mã lỗi $LASTEXITCODE."
    }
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
        docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot ps
        docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot logs --tail 50 app
        throw "Ứng dụng không khởi động thành công tại $url."
    }
}
Write-Host "Địa chỉ ứng dụng: $url"
if (-not $SkipBrowser) {
    Start-Process $url
}
