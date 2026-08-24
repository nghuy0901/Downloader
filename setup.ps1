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
$probeCreated = $false
try {
    try {
        [System.IO.File]::WriteAllText($probe, "ok")
        $probeCreated = $true
    }
    catch {
        throw "Không thể ghi vào thư mục thư viện '$resolvedRoot'. Chi tiết: $($_.Exception.Message)"
    }
    try {
        Remove-Item -LiteralPath $probe -Force -ErrorAction Stop
        $probeCreated = $false
    }
    catch {
        throw "Không thể xóa file kiểm tra quyền ghi trong '$resolvedRoot'. Chi tiết: $($_.Exception.Message)"
    }
}
finally {
    if ($probeCreated -and (Test-Path -LiteralPath $probe)) {
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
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
$envExisted = Test-Path -LiteralPath $envPath
$previousEnvBytes = if ($envExisted) { [System.IO.File]::ReadAllBytes($envPath) } else { $null }
$selectedEnvContent = "LIBRARY_ROOT=$libraryRootLiteral`nAPP_PORT=$AppPort`n"
if ($SkipDocker) {
    [System.IO.File]::WriteAllText($envPath, $selectedEnvContent, [System.Text.UTF8Encoding]::new($false))
}

$url = "http://127.0.0.1:$AppPort"
if (-not $SkipDocker) {
    $processEnvironment = [System.Environment]::GetEnvironmentVariables("Process")
    $libraryRootEnvName = $processEnvironment.Keys | Where-Object { $_ -ieq "LIBRARY_ROOT" } | Select-Object -First 1
    $appPortEnvName = $processEnvironment.Keys | Where-Object { $_ -ieq "APP_PORT" } | Select-Object -First 1
    $hadLibraryRootEnv = $null -ne $libraryRootEnvName
    $hadAppPortEnv = $null -ne $appPortEnvName
    $previousLibraryRootEnv = if ($hadLibraryRootEnv) { $processEnvironment[$libraryRootEnvName] } else { $null }
    $previousAppPortEnv = if ($hadAppPortEnv) { $processEnvironment[$appPortEnvName] } else { $null }
    [System.Environment]::SetEnvironmentVariable(
        $(if ($hadLibraryRootEnv) { $libraryRootEnvName } else { "LIBRARY_ROOT" }),
        $null,
        "Process"
    )
    [System.Environment]::SetEnvironmentVariable(
        $(if ($hadAppPortEnv) { $appPortEnvName } else { "APP_PORT" }),
        $null,
        "Process"
    )
    $composeUpAttempted = $false
    $hadActiveDeployment = $false
    $previousImageId = $null
    $previousImageReference = $null
    $selectedEnvWriteAttempted = $false
    try {
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
            throw "Bạn cần cài Docker Desktop và bảo đảm lệnh docker dùng được."
        }
        try {
            if (-not $envExisted) {
                [System.Environment]::SetEnvironmentVariable("LIBRARY_ROOT", $composeRoot, "Process")
                [System.Environment]::SetEnvironmentVariable("APP_PORT", [string]$AppPort, "Process")
            }
            $activeAppContainers = @(docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot ps -q app)
            $detectionExitCode = $LASTEXITCODE
        }
        finally {
            if (-not $envExisted) {
                [System.Environment]::SetEnvironmentVariable("LIBRARY_ROOT", $null, "Process")
                [System.Environment]::SetEnvironmentVariable("APP_PORT", $null, "Process")
            }
        }
        if ($detectionExitCode -ne 0) {
            throw "Không thể kiểm tra ứng dụng Docker hiện có với mã lỗi $detectionExitCode."
        }
        if ($activeAppContainers.Count -gt 1) {
            throw "Không thể cập nhật vì có nhiều hơn một container app đang chạy."
        }
        $hadActiveDeployment = $activeAppContainers.Count -eq 1
        if ($hadActiveDeployment -and -not $envExisted) {
            throw "Không thể cập nhật ứng dụng đang chạy vì thiếu file .env trước đó để khôi phục."
        }
        if ($hadActiveDeployment) {
            # --build có thể thay tag trước khi up thất bại; giữ ID để khôi phục đúng image cũ.
            $previousImageId = [string](docker inspect --format '{{.Image}}' $activeAppContainers[0])
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousImageId)) {
                throw "Không thể ghi nhận image của ứng dụng hiện có với mã lỗi $LASTEXITCODE."
            }
            $previousImageReference = [string](docker inspect --format '{{.Config.Image}}' $activeAppContainers[0])
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousImageReference)) {
                throw "Không thể ghi nhận tên image của ứng dụng hiện có với mã lỗi $LASTEXITCODE."
            }
            $previousImageId = $previousImageId.Trim()
            $previousImageReference = $previousImageReference.Trim()
        }
        $selectedEnvWriteAttempted = $true
        [System.IO.File]::WriteAllText($envPath, $selectedEnvContent, [System.Text.UTF8Encoding]::new($false))
        $composeUpAttempted = $true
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
    catch {
        $setupError = $_
        if ($composeUpAttempted) {
            docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot down --remove-orphans
            if ($LASTEXITCODE -ne 0) {
                throw "$($setupError.Exception.Message) Dọn container thất bại với mã lỗi $LASTEXITCODE; file .env mới được giữ lại."
            }
        }
        if ($selectedEnvWriteAttempted) {
            if ($envExisted) {
                [System.IO.File]::WriteAllBytes($envPath, $previousEnvBytes)
            }
            elseif (Test-Path -LiteralPath $envPath) {
                Remove-Item -LiteralPath $envPath -Force -ErrorAction Stop
            }
        }
        if ($hadActiveDeployment -and $composeUpAttempted) {
            docker image tag $previousImageId $previousImageReference
            if ($LASTEXITCODE -ne 0) {
                throw "$($setupError.Exception.Message) Khôi phục image ứng dụng trước đó thất bại với mã lỗi $LASTEXITCODE; file .env trước đó đã được khôi phục."
            }
            docker compose -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot up -d
            if ($LASTEXITCODE -ne 0) {
                throw "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó thất bại với mã lỗi $LASTEXITCODE; file .env trước đó đã được khôi phục."
            }
        }
        throw
    }
    finally {
        [System.Environment]::SetEnvironmentVariable(
            $(if ($hadLibraryRootEnv) { $libraryRootEnvName } else { "LIBRARY_ROOT" }),
            $(if ($hadLibraryRootEnv) { $previousLibraryRootEnv } else { $null }),
            "Process"
        )
        [System.Environment]::SetEnvironmentVariable(
            $(if ($hadAppPortEnv) { $appPortEnvName } else { "APP_PORT" }),
            $(if ($hadAppPortEnv) { $previousAppPortEnv } else { $null }),
            "Process"
        )
    }
}
Write-Host "Địa chỉ ứng dụng: $url"
if (-not $SkipBrowser) {
    Start-Process $url
}
