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
$composeProjectName = "local-video-downloader"
if ($SkipDocker) {
    [System.IO.File]::WriteAllText($envPath, $selectedEnvContent, [System.Text.UTF8Encoding]::new($false))
}

$url = "http://127.0.0.1:$AppPort"
if (-not $SkipDocker) {
    $processEnvironment = [System.Environment]::GetEnvironmentVariables("Process")
    $libraryRootEnvName = $processEnvironment.Keys | Where-Object { $_ -ieq "LIBRARY_ROOT" } | Select-Object -First 1
    $appPortEnvName = $processEnvironment.Keys | Where-Object { $_ -ieq "APP_PORT" } | Select-Object -First 1
    $composeProjectEnvName = $processEnvironment.Keys | Where-Object { $_ -ieq "COMPOSE_PROJECT_NAME" } | Select-Object -First 1
    $hadLibraryRootEnv = $null -ne $libraryRootEnvName
    $hadAppPortEnv = $null -ne $appPortEnvName
    $hadComposeProjectEnv = $null -ne $composeProjectEnvName
    $previousLibraryRootEnv = if ($hadLibraryRootEnv) { $processEnvironment[$libraryRootEnvName] } else { $null }
    $previousAppPortEnv = if ($hadAppPortEnv) { $processEnvironment[$appPortEnvName] } else { $null }
    $previousComposeProjectEnv = if ($hadComposeProjectEnv) { $processEnvironment[$composeProjectEnvName] } else { $null }
    [System.Environment]::SetEnvironmentVariable(
        $(if ($hadLibraryRootEnv) { $libraryRootEnvName } else { "LIBRARY_ROOT" }),
        $null,
        "Process"
    )
    [System.Environment]::SetEnvironmentVariable(
        $(if ($hadComposeProjectEnv) { $composeProjectEnvName } else { "COMPOSE_PROJECT_NAME" }),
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
            $projectContainers = @(docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot ps -a -q --orphans)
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
        if ($projectContainers.Count -gt 1) {
            throw "Không thể cập nhật vì có nhiều hơn một container app đang chạy hoặc project có container khác."
        }
        $hadActiveDeployment = $projectContainers.Count -eq 1
        if ($hadActiveDeployment -and -not $envExisted) {
            throw "Không thể cập nhật ứng dụng đang chạy vì thiếu file .env trước đó để khôi phục."
        }
        if ($hadActiveDeployment) {
            $previousContainerId = $projectContainers[0]
            $previousService = [string](docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' $previousContainerId)
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousService)) {
                throw "Không thể xác minh service của container hiện có với mã lỗi $LASTEXITCODE."
            }
            if ($previousService.Trim() -ne "app") {
                throw "Không thể cập nhật vì container hiện có không thuộc service app."
            }
            $previousContainerState = [string](docker inspect --format '{{.State.Status}}' $previousContainerId)
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousContainerState)) {
                throw "Không thể xác minh trạng thái container app với mã lỗi $LASTEXITCODE."
            }
            if ($previousContainerState.Trim() -ne "running") {
                throw "Không thể cập nhật vì container app hiện có không ở trạng thái running."
            }
            $previousConfigHash = [string](docker inspect --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' $previousContainerId)
            if ($LASTEXITCODE -ne 0) {
                throw "Không thể đọc config-hash của container app với mã lỗi $LASTEXITCODE."
            }
            if ([string]::IsNullOrWhiteSpace($previousConfigHash)) {
                throw "Container app hiện có thiếu label config-hash."
            }
            $expectedConfigHashLine = [string](docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot config --hash app)
            if ($LASTEXITCODE -ne 0) {
                throw "Không thể tính config-hash của service app với mã lỗi $LASTEXITCODE."
            }
            $expectedConfigHashParts = $expectedConfigHashLine.Trim() -split '\s+'
            if ($expectedConfigHashParts.Count -ne 2 -or $expectedConfigHashParts[0] -ne "app") {
                throw "Không thể xác minh config-hash của service app."
            }
            if ($previousConfigHash.Trim() -ne $expectedConfigHashParts[1]) {
                throw "Không thể cập nhật vì config-hash không khớp với deployment hiện có."
            }
            # --build có thể thay tag trước khi up thất bại; giữ ID để khôi phục đúng image cũ.
            $previousImageId = [string](docker inspect --format '{{.Image}}' $previousContainerId)
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousImageId)) {
                throw "Không thể ghi nhận image của ứng dụng hiện có với mã lỗi $LASTEXITCODE."
            }
            $previousImageReference = [string](docker inspect --format '{{.Config.Image}}' $previousContainerId)
            if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($previousImageReference)) {
                throw "Không thể ghi nhận tên image của ứng dụng hiện có với mã lỗi $LASTEXITCODE."
            }
            $previousImageId = $previousImageId.Trim()
            $previousImageReference = $previousImageReference.Trim()
        }
        $selectedEnvWriteAttempted = $true
        [System.IO.File]::WriteAllText($envPath, $selectedEnvContent, [System.Text.UTF8Encoding]::new($false))
        $composeUpAttempted = $true
        docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot up -d --build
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
            docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot ps
            docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot logs --tail 50 app
            throw "Ứng dụng không khởi động thành công tại $url."
        }
    }
    catch {
        $setupError = $_
        if ($composeUpAttempted) {
            docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot down --remove-orphans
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
            $restoreErrorMessage = $null
            docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot up -d --wait --wait-timeout 120
            if ($LASTEXITCODE -ne 0) {
                $restoreErrorMessage = "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó thất bại với mã lỗi $LASTEXITCODE."
            }
            else {
                $restoredContainers = @(docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot ps -a -q --orphans)
                if ($LASTEXITCODE -ne 0 -or $restoredContainers.Count -ne 1) {
                    $restoreErrorMessage = "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó không đạt trạng thái running/healthy: project không có đúng một container."
                }
                else {
                    $restoredContainerService = [string](docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' $restoredContainers[0])
                    if ($LASTEXITCODE -ne 0 -or ([string]$restoredContainerService).Trim() -ne "app") {
                        $restoreErrorMessage = "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó không đạt trạng thái running/healthy: container không thuộc service app."
                    }
                    else {
                        $restoredContainerState = [string](docker inspect --format '{{.State.Status}}' $restoredContainers[0])
                        if ($LASTEXITCODE -ne 0 -or ([string]$restoredContainerState).Trim() -ne "running") {
                            $restoreErrorMessage = "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó không đạt trạng thái running/healthy: container không running."
                        }
                        else {
                            $restoredContainerHealth = [string](docker inspect --format '{{.State.Health.Status}}' $restoredContainers[0])
                            if ($LASTEXITCODE -ne 0 -or ([string]$restoredContainerHealth).Trim() -ne "healthy") {
                                $restoreErrorMessage = "$($setupError.Exception.Message) Khôi phục ứng dụng trước đó không đạt trạng thái running/healthy: container không healthy."
                            }
                        }
                    }
                }
            }
            if ($restoreErrorMessage) {
                docker compose -p $composeProjectName -f (Join-Path $PSScriptRoot "compose.yaml") --project-directory $PSScriptRoot down --remove-orphans
                if ($LASTEXITCODE -ne 0) {
                    $restoreCleanupErrorMessage = "$restoreErrorMessage Dọn deployment khôi phục thất bại với mã lỗi $LASTEXITCODE; file .env trước đó đã được khôi phục."
                    throw $restoreCleanupErrorMessage
                }
                $restoreFailureMessage = "$restoreErrorMessage Deployment khôi phục một phần đã được dọn và file .env trước đó đã được khôi phục."
                throw $restoreFailureMessage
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
        [System.Environment]::SetEnvironmentVariable(
            $(if ($hadComposeProjectEnv) { $composeProjectEnvName } else { "COMPOSE_PROJECT_NAME" }),
            $(if ($hadComposeProjectEnv) { $previousComposeProjectEnv } else { $null }),
            "Process"
        )
    }
}
Write-Host "Địa chỉ ứng dụng: $url"
if (-not $SkipBrowser) {
    Start-Process $url
}
