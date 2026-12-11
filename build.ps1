param(
    [switch]$OneFile,
    [switch]$Installer
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($Installer) {
    & (Join-Path $PSScriptRoot "build_installer.ps1")
    exit $LASTEXITCODE
}

$Py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "未找到 .venv，请先创建虚拟环境。"
}

Write-Host "[1/3] 检查 PyInstaller..."
& $Py -m PyInstaller --version 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "正在安装 PyInstaller..."
    & $Py -m pip install pyinstaller
}

Write-Host "[2/3] 生成图标文件..."
& $Py -c "from pathlib import Path; from app.icon_gen import ensure_app_ico; ensure_app_ico(Path('data/app.ico'))"

$ModeFlag = if ($OneFile) { "--onefile" } else { "--onedir" }

$DistDir = Join-Path $PSScriptRoot "dist\QwenGlassesHub"
$DataDir = Join-Path $DistDir "data"
$BackupData = Join-Path $PSScriptRoot "build\_saved_dist_data"
if (Test-Path $DataDir) {
    if (Test-Path $BackupData) { Remove-Item $BackupData -Recurse -Force }
    Move-Item $DataDir $BackupData
}
$WorkspaceDir = Join-Path $DistDir "workspace"
$BackupWorkspace = Join-Path $PSScriptRoot "build\_saved_dist_workspace"
if (Test-Path $WorkspaceDir) {
    if (Test-Path $BackupWorkspace) { Remove-Item $BackupWorkspace -Recurse -Force }
    Move-Item $WorkspaceDir $BackupWorkspace
}

Write-Host "[3/3] 开始构建 QwenGlassesHub ($ModeFlag)..."
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    $ModeFlag `
    --name "QwenGlassesHub" `
    --icon "data/app.ico" `
    --paths "." `
    --add-data "app/static;app/static" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    app/main.py

$BuildCode = $LASTEXITCODE
if ((Test-Path $BackupData) -and (Test-Path $DistDir)) {
    Move-Item $BackupData $DataDir -Force
}
if ((Test-Path $BackupWorkspace) -and (Test-Path $DistDir)) {
    Move-Item $BackupWorkspace $WorkspaceDir -Force
}

if ($BuildCode -ne 0) {
    throw "PyInstaller 构建失败（退出码 $BuildCode），请先关闭正在运行的 QwenGlassesHub.exe 后重试。"
}

Write-Host "构建完成！输出目录：dist\QwenGlassesHub"
