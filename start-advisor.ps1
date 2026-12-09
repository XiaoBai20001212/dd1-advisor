<#
.SYNOPSIS
    《暗黑地牢 1》本地数学军师一键启动脚本（只读存档，自动预检环境并打开浏览器看板）
.EXAMPLE
    .\start-advisor.ps1
    .\start-advisor.ps1 -ProfileSlot profile_1 -Port 18421
    .\start-advisor.ps1 -Port 18420 -RebuildWeb
#>
param(
    [int]$Port = 18420,
    [string]$GameDir = "",
    [string]$SaveDir = "",
    [string]$ProfileSlot = "",
    [switch]$RebuildWeb,
    [switch]$RebuildBackend,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"

$ProjectRoot = $PSScriptRoot
$WebDir = Join-Path $ProjectRoot "web"
$WebDistIndex = Join-Path $WebDir "dist\index.html"
$WebNodeModules = Join-Path $WebDir "node_modules"
$BackendDir = Join-Path $ProjectRoot "backend"
$CalcDir = Join-Path $ProjectRoot "calc"
$CalcPyProject = Join-Path $CalcDir "pyproject.toml"
$CalcVenvPython = Join-Path $CalcDir ".venv\Scripts\python.exe"
$ReleaseExe = Join-Path $BackendDir "target\release\dd1-server.exe"
$DebugExe = Join-Path $BackendDir "target\debug\dd1-server.exe"
$Url = "http://127.0.0.1:$Port"

function Write-Step {
    param([string]$Message)
    Write-Host "[dd1-advisor] $Message" -ForegroundColor Yellow
}

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [switch]$Silent
    )
    # In Windows PowerShell 5.1, native stderr output while `$ErrorActionPreference = "Stop"`
    # throws a terminating NativeCommandError even when exit code is 0 (e.g. cargo/pnpm progress).
    $prevErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($Silent) {
            & $FilePath @Arguments 2>&1 | Out-Null
        }
        else {
            & $FilePath @Arguments
        }
        return [int]$LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevErrorAction
    }
}

function Ensure-CalcEnvironment {
    if (-not (Test-Path $CalcPyProject)) {
        throw "未找到 Python 计算引擎目录（缺少 $CalcPyProject），请确认脚本位于 dd1-advisor 项目根目录。"
    }

    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if (Test-Path $CalcVenvPython) {
        $importExitCode = Invoke-NativeCommand -FilePath $CalcVenvPython -Arguments @("-c", "import dd1_calc, ortools, numpy, pydantic") -Silent
        if ($importExitCode -ne 0) {
            if ($null -ne $uvCmd) {
                throw "检测到 calc\.venv 依赖不完整（缺少 dd1_calc / ortools / numpy / pydantic）。请先运行：Set-Location `"$CalcDir`"; uv sync"
            }
            throw "检测到 calc\.venv 依赖不完整，且系统未安装 uv。请先安装 uv（https://docs.astral.sh/uv/），再在 `"$CalcDir`" 执行：uv sync"
        }
        return
    }

    if ($null -eq $uvCmd) {
        throw "未找到 Python 虚拟环境（$CalcVenvPython），且系统未安装 uv，无法运行科学计算引擎。请先安装 uv（https://docs.astral.sh/uv/），再执行：Set-Location `"$CalcDir`"; uv sync"
    }

    Write-Step "未检测到 calc\.venv，将通过 uv 自动调用计算引擎（建议先在 calc 目录执行 uv sync 以加快启动）。"
}

function Get-LatestFrontendSourceTime {
    $candidates = @()
    foreach ($rootFile in @("index.html", "package.json", "pnpm-lock.yaml", "tsconfig.json", "tsconfig.node.json", "vite.config.ts")) {
        $fullPath = Join-Path $WebDir $rootFile
        if (Test-Path $fullPath) {
            $candidates += (Get-Item $fullPath).LastWriteTimeUtc
        }
    }
    $webSrcDir = Join-Path $WebDir "src"
    if (Test-Path $webSrcDir) {
        $srcTimes = Get-ChildItem -Path $webSrcDir -Recurse -File |
            ForEach-Object { $_.LastWriteTimeUtc }
        if ($null -ne $srcTimes) {
            $candidates += $srcTimes
        }
    }
    if ($candidates.Count -eq 0) {
        return $null
    }
    return ($candidates | Measure-Object -Maximum).Maximum
}

function Ensure-FrontendBuild {
    $hasDist = Test-Path $WebDistIndex
    $latestFrontendTime = Get-LatestFrontendSourceTime
    $distFresh = $hasDist -and (
        ($null -eq $latestFrontendTime) -or
        ((Get-Item $WebDistIndex).LastWriteTimeUtc -ge $latestFrontendTime)
    )
    if ((-not $RebuildWeb) -and $distFresh) {
        return
    }
    $pnpmCmd = Get-Command pnpm -ErrorAction SilentlyContinue
    if ($null -eq $pnpmCmd) {
        if ($hasDist -and (-not $RebuildWeb)) {
            Write-Step "警告：现有 web/dist 早于最新前端源码，但本机未安装 pnpm，暂时继续使用现有静态构建。"
            return
        }
        throw "未找到 pnpm，请先安装 Node.js 与 pnpm 后再构建前端。"
    }
    if ($hasDist -and (-not $RebuildWeb)) {
        Write-Step "检测到 web/src 或前端配置晚于现有 web/dist，自动重新构建最新静态看板..."
    }
    else {
        Write-Step "正在检查并构建前端静态看板 (web/dist)..."
    }
    Push-Location $WebDir
    try {
        if (-not (Test-Path $WebNodeModules)) {
            $installCode = Invoke-NativeCommand -FilePath "pnpm" -Arguments @("install")
            if ($installCode -ne 0) {
                throw "pnpm install 失败（退出码 $installCode）。"
            }
        }
        $buildCode = Invoke-NativeCommand -FilePath "pnpm" -Arguments @("run", "build")
        if ($buildCode -ne 0) {
            throw "pnpm run build 失败（退出码 $buildCode）。"
        }
    }
    finally {
        Pop-Location
    }
}

function Get-LatestBackendSourceTime {
    $candidates = @()
    foreach ($rootFile in @("Cargo.toml", "Cargo.lock")) {
        $fullPath = Join-Path $BackendDir $rootFile
        if (Test-Path $fullPath) {
            $candidates += (Get-Item $fullPath).LastWriteTimeUtc
        }
    }
    $cratesDir = Join-Path $BackendDir "crates"
    if (Test-Path $cratesDir) {
        $srcTimes = Get-ChildItem -Path $cratesDir -Recurse -File -Include *.rs,Cargo.toml |
            ForEach-Object { $_.LastWriteTimeUtc }
        if ($null -ne $srcTimes) {
            $candidates += $srcTimes
        }
    }
    if ($candidates.Count -eq 0) {
        return $null
    }
    return ($candidates | Measure-Object -Maximum).Maximum
}

function Invoke-BackendReleaseBuild {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw "未找到可用的最新 dd1-server.exe 且系统未安装 cargo，无法编译后端。"
    }
    Write-Step "正在编译最新 Rust 本地后端 Release 版 (dd1-server / dd1-cli)..."
    Push-Location $BackendDir
    try {
        $cargoCode = Invoke-NativeCommand -FilePath "cargo" -Arguments @("build", "--release", "-p", "dd1-server", "-p", "dd1-cli")
        if ($cargoCode -ne 0) {
            throw "cargo build 失败（退出码 $cargoCode）。"
        }
    }
    finally {
        Pop-Location
    }
    if (-not (Test-Path $ReleaseExe)) {
        throw "编译完成但未找到 $ReleaseExe。"
    }
    return $ReleaseExe
}

function Resolve-ServerExecutable {
    if ($RebuildBackend) {
        return Invoke-BackendReleaseBuild
    }

    $hasRelease = Test-Path $ReleaseExe
    $hasDebug = Test-Path $DebugExe
    if ((-not $hasRelease) -and (-not $hasDebug)) {
        return Invoke-BackendReleaseBuild
    }

    $latestSourceTime = Get-LatestBackendSourceTime
    $releaseTime = if ($hasRelease) { (Get-Item $ReleaseExe).LastWriteTimeUtc } else { $null }
    $debugTime = if ($hasDebug) { (Get-Item $DebugExe).LastWriteTimeUtc } else { $null }

    $releaseFresh = $hasRelease -and (($null -eq $latestSourceTime) -or ($releaseTime -ge $latestSourceTime))
    $debugFresh = $hasDebug -and (($null -eq $latestSourceTime) -or ($debugTime -ge $latestSourceTime))

    if ($releaseFresh) {
        return $ReleaseExe
    }
    if ($debugFresh) {
        if ($hasRelease) {
            Write-Step "检测到 Release 二进制早于最新后端源码，已改用更新的 Debug 构建（如需刷新 Release 版请加 -RebuildBackend）。"
        }
        return $DebugExe
    }

    if ($null -ne (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Step "检测到后端源码或 Cargo.lock 晚于现有 dd1-server.exe，自动重建最新 Release 版以避免旧二进制掩盖更新..."
        return Invoke-BackendReleaseBuild
    }

    Write-Step "警告：现有 dd1-server.exe 早于最新后端源码，但本机未安装 cargo，暂时继续使用现有构建。"
    if ($hasRelease -and $hasDebug -and ($debugTime -gt $releaseTime)) {
        return $DebugExe
    }
    if ($hasRelease) { return $ReleaseExe }
    return $DebugExe
}

function Test-PortAvailability {
    $existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $existing) {
        return $true
    }
    $ownerPid = $existing.OwningProcess
    $nextPort = $Port + 1
    $portError = $null
    try {
        $status = Invoke-RestMethod -Uri "$Url/api/status" -TimeoutSec 2
        if ($null -ne $status -and $status.schema_version -ge 1) {
            if ($status.schema_version -lt 2) {
                $portError = "端口 $Port 正在运行旧版 v1 dd1-server（PID $ownerPid，schema_version=$($status.schema_version)），与当前 v2 前端不兼容。请先关闭该旧版窗口，或改用其他端口启动：.\start-advisor.ps1 -Port $nextPort"
            }
            elseif ($RebuildWeb -or $RebuildBackend) {
                $portError = "端口 $Port 已有 dd1-server（PID $ownerPid）正在运行，无法在运行期间原地重编覆盖产物。请先关闭该窗口再执行重建，或改用其他端口：.\start-advisor.ps1 -Port $nextPort"
            }
            else {
                $runningSlot = ""
                if ($null -ne $status.profile_slot) {
                    $runningSlot = [string]$status.profile_slot
                }
                if ((-not [string]::IsNullOrWhiteSpace($ProfileSlot)) -and ($runningSlot -ne $ProfileSlot.Trim())) {
                    $portError = "端口 $Port 已有 dd1-server 运行在槽位 '$runningSlot'，与指定的 '-ProfileSlot $ProfileSlot' 不一致。请改用其他端口启动，例如：.\start-advisor.ps1 -Port $nextPort -ProfileSlot $ProfileSlot"
                }
                else {
                    if ($status.ready -eq $true) {
                        Write-Step "dd1-server v2 已在 $Url 运行（槽位：$runningSlot，庄园：$($status.estate_name)，第 $($status.week) 周）。"
                    }
                    else {
                        Write-Step "dd1-server v2 已在 $Url 运行并正在后台初始化（槽位：$runningSlot）。"
                    }
                    if (-not $NoBrowser) {
                        Start-Process $Url
                    }
                    return $false
                }
            }
        }
    }
    catch {
        # Port is held by another service or unresponsive endpoint.
    }
    if ($null -ne $portError) {
        throw $portError
    }
    throw "端口 $Port 已被其他进程（PID $ownerPid）占用，请改用其他端口，例如：.\start-advisor.ps1 -Port $nextPort"
}

# Check port & running version BEFORE rebuilding web/dist or dd1-server.exe so we never overwrite
# assets under a running v1/v2 process or hit Windows exe lock errors.
if (-not (Test-PortAvailability)) {
    exit 0
}

Ensure-CalcEnvironment
Ensure-FrontendBuild
$ServerExe = Resolve-ServerExecutable

$ServerArgs = @("--port", "$Port")
if (-not [string]::IsNullOrWhiteSpace($GameDir)) {
    $ServerArgs += @("--game-dir", $GameDir)
}
if (-not [string]::IsNullOrWhiteSpace($SaveDir)) {
    $ServerArgs += @("--save-dir", $SaveDir)
}
if (-not [string]::IsNullOrWhiteSpace($ProfileSlot)) {
    $ServerArgs += @("--profile-slot", $ProfileSlot.Trim())
}

Write-Step "正在启动《暗黑地牢 1》本地只读军师服务..."
Write-Host "  看板地址：$Url" -ForegroundColor Green
if (-not [string]::IsNullOrWhiteSpace($ProfileSlot)) {
    Write-Host "  指定槽位：$($ProfileSlot.Trim())" -ForegroundColor Cyan
}
Write-Host "  按 Ctrl+C 可随时安全关闭服务（所有游戏与存档目录均 100% 只读）。" -ForegroundColor Cyan

$BrowserJob = $null
if (-not $NoBrowser) {
    $BrowserJob = Start-Job -ScriptBlock {
        param($TargetUrl)
        $opened = $false
        # 75 * 400ms = 30s readiness probe window (covers cold gamedata scan + Python startup).
        for ($i = 0; $i -lt 75; $i++) {
            Start-Sleep -Milliseconds 400
            try {
                $status = Invoke-RestMethod -Uri "$TargetUrl/api/status" -TimeoutSec 2
                if ($null -ne $status -and $status.schema_version -ge 2) {
                    if (-not [string]::IsNullOrWhiteSpace([string]$status.init_error)) {
                        break
                    }
                    if ($status.ready -eq $true) {
                        Start-Process $TargetUrl
                        $opened = $true
                        break
                    }
                }
            }
            catch {
                # Keep polling until server listens and finishes bootstrap.
            }
        }
        if (-not $opened) {
            try {
                $fallback = Invoke-RestMethod -Uri "$TargetUrl/api/status" -TimeoutSec 2
                if ($null -ne $fallback -and $fallback.schema_version -ge 2 -and [string]::IsNullOrWhiteSpace([string]$fallback.init_error)) {
                    Start-Process $TargetUrl
                }
            }
            catch {
                # Server exited or failed to start; do not open a broken tab.
            }
        }
    } -ArgumentList $Url
}

$ServerExitCode = 0
Push-Location $ProjectRoot
try {
    $ServerExitCode = Invoke-NativeCommand -FilePath $ServerExe -Arguments $ServerArgs
}
finally {
    Pop-Location
    if ($null -ne $BrowserJob) {
        Stop-Job -Job $BrowserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $BrowserJob -Force -ErrorAction SilentlyContinue
    }
}
if ($ServerExitCode -ne 0) {
    exit $ServerExitCode
}
