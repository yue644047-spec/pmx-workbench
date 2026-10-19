# Windows 启动脚本（双击或右键「使用 PowerShell 运行」）
# 作用：检查环境 → 启动后端（同时托管已构建的前端）→ 打开浏览器。
# 不需要 node / vite；前端产物在 apps/console/dist，由 `npx vite build` 生成一次即可。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "未找到虚拟环境：$python" -ForegroundColor Red
    Write-Host "请先在项目根目录执行： python -m venv .venv ; .venv\Scripts\pip install -e .[dev]"
    exit 1
}

if (-not (Test-Path (Join-Path $root "apps\console\dist\index.html"))) {
    Write-Host "前端尚未构建，正在尝试构建（需要 node）..." -ForegroundColor Yellow
    Push-Location (Join-Path $root "apps\console")
    try { & npx vite build } catch { Write-Host "构建失败：界面将显示「前端尚未构建」" -ForegroundColor Yellow }
    Pop-Location
}

# 端口被占用时换一个，避免像 8000 那样撞上别的项目
$port = 8010
while ($true) {
    $busy = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (-not $busy) { break }
    Write-Host "端口 $port 被占用，尝试 $($port + 1)" -ForegroundColor Yellow
    $port++
}

$env:PYTHONPATH = Join-Path $root "src"
$url = "http://127.0.0.1:$port/"
Write-Host "启动工作台：$url" -ForegroundColor Green
Write-Host "关闭此窗口即停止服务（Ctrl+C）"

Start-Process "powershell" -ArgumentList "-NoExit","-Command","`$env:PYTHONPATH='$($env:PYTHONPATH)'; & '$python' -m uvicorn pmx.api.app:app --port $port"
Start-Sleep -Seconds 6
Start-Process $url
