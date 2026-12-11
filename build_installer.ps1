param(
    [switch]$SkipCloudflared,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$Py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$Pytest = Join-Path $PSScriptRoot ".venv\Scripts\pytest.exe"
if (-not (Test-Path $Py)) {
    throw "未找到 .venv，请先创建虚拟环境。"
}

$AppVersion = (& $Py -c "from app import __version__; print(__version__)").Trim()
if (-not $AppVersion) {
    throw "无法从 app/__init__.py 读取版本号。"
}

Write-Host "=========================================="
Write-Host " 千问眼镜 AI 中枢 正式安装包构建 (v$AppVersion)"
Write-Host "=========================================="

# Step 1: Run unit tests
if (-not $SkipTests) {
    Write-Host "[1/6] 运行单元测试..."
    if (Test-Path $Pytest) {
        & $Pytest -q
    } else {
        & $Py -m pytest -q
    }
    if ($LASTEXITCODE -ne 0) {
        throw "单元测试失败，已中止打包。"
    }
} else {
    Write-Host "[1/6] 已跳过单元测试 (-SkipTests)。"
}

# Step 2: Check PyInstaller and generate installer assets
Write-Host "[2/6] 检查 PyInstaller 并生成安装包素材..."
& $Py -m PyInstaller --version 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "正在安装 PyInstaller..."
    & $Py -m pip install pyinstaller
}
& $Py (Join-Path $PSScriptRoot "installer\generate_assets.py")
if ($LASTEXITCODE -ne 0) {
    throw "生成安装包素材失败。"
}

$AssetsDir = Join-Path $PSScriptRoot "build\installer_assets"
$StageParent = Join-Path $PSScriptRoot "build\release_stage"
$StageDir = Join-Path $StageParent "QwenGlassesHub"
$WorkDir = Join-Path $PSScriptRoot "build\pyinstaller_release"
$ReleaseDir = Join-Path $PSScriptRoot "release"

if (Test-Path $StageParent) { Remove-Item $StageParent -Recurse -Force }
if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $StageParent, $WorkDir, $ReleaseDir | Out-Null

# Step 3: Build clean release stage via PyInstaller
Write-Host "[3/6] 使用 PyInstaller 构建纯净发布目录..."
$StaticDir = Join-Path $PSScriptRoot "app\static"
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name "QwenGlassesHub" `
    --icon (Join-Path $AssetsDir "app.ico") `
    --version-file (Join-Path $AssetsDir "version_info.txt") `
    --distpath $StageParent `
    --workpath $WorkDir `
    --specpath $WorkDir `
    --paths "." `
    --add-data "$StaticDir;app/static" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    app/main.py
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 构建失败（退出码 $LASTEXITCODE）。"
}

# Step 4: Verify clean stage & optionally bundle cloudflared.exe
Write-Host "[4/6] 校验发布目录纯净度并准备可选组件..."
$ForbiddenNames = @("data", "config.json", "hub.db", "qq", "workspace")
foreach ($name in $ForbiddenNames) {
    $probe = Join-Path $StageDir $name
    if (Test-Path $probe) {
        throw "发布目录发现不应打包的私有/运行数据：$probe"
    }
}

$BundleCloudflared = "0"
$SrcCloudflared = Join-Path $PSScriptRoot "data\bin\cloudflared.exe"
if (-not $SkipCloudflared -and (Test-Path $SrcCloudflared)) {
    $StageBinDir = Join-Path $StageDir "bin"
    New-Item -ItemType Directory -Force -Path $StageBinDir | Out-Null
    Copy-Item $SrcCloudflared (Join-Path $StageBinDir "cloudflared.exe") -Force
    $BundleCloudflared = "1"
    Write-Host "已内置 cloudflared.exe 到发布包可选组件。"
} else {
    Write-Host "未内置 cloudflared.exe（SkipCloudflared=$SkipCloudflared）。"
}

# Step 5: Locate Inno Setup 6 ISCC.exe and compile installer
Write-Host "[5/6] 编译 Inno Setup 正式安装程序..."
$IsccCmd = Get-Command iscc -ErrorAction SilentlyContinue
$IsccCandidates = @(
    $(if ($IsccCmd) { $IsccCmd.Source } else { $null }),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$IsccExe = $IsccCandidates | Select-Object -First 1
if (-not $IsccExe) {
    throw "未找到 Inno Setup 6 (ISCC.exe)。请先安装 JRSoftware.InnoSetup。"
}

$InnoRoot = Split-Path $IsccExe -Parent
$IslCandidates = @(
    (Join-Path $InnoRoot "Languages\ChineseSimplified.isl"),
    (Join-Path $InnoRoot "Languages\Unofficial\ChineseSimplified.isl"),
    (Join-Path $PSScriptRoot "installer\ChineseSimplified.isl")
) | Where-Object { Test-Path $_ }
$ChineseIslPath = $IslCandidates | Select-Object -First 1
if (-not $ChineseIslPath) {
    throw "未找到 ChineseSimplified.isl 语言文件。"
}

$IssPath = Join-Path $PSScriptRoot "installer\QwenGlassesHub.iss"
& $IsccExe `
    "/DAppVersion=$AppVersion" `
    "/DStageDir=$StageDir" `
    "/DAssetsDir=$AssetsDir" `
    "/DOutputDir=$ReleaseDir" `
    "/DBundleCloudflared=$BundleCloudflared" `
    "/DChineseIslPath=$ChineseIslPath" `
    $IssPath
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup 编译失败（退出码 $LASTEXITCODE）。"
}

# Step 6: Compute SHA256 checksum
Write-Host "[6/6] 生成 SHA256 校验文件..."
$SetupName = "QwenGlassesHub-Setup-$AppVersion-win64.exe"
$SetupExe = Join-Path $ReleaseDir $SetupName
if (-not (Test-Path $SetupExe)) {
    throw "未找到生成的安装程序：$SetupExe"
}

$Hash = (Get-FileHash -Path $SetupExe -Algorithm SHA256).Hash.ToLowerInvariant()
$ShaPath = "$SetupExe.sha256"
Set-Content -Path $ShaPath -Value "$Hash  $SetupName" -Encoding ASCII

$SizeMB = [Math]::Round(((Get-Item $SetupExe).Length / 1MB), 2)
Write-Host ""
Write-Host "=========================================="
Write-Host " 打包成功！"
Write-Host " 安装包: $SetupExe ($SizeMB MB)"
Write-Host " SHA256: $Hash"
Write-Host " 校验文件: $ShaPath"
Write-Host "=========================================="
