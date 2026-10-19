# Windows 打包脚本：生成 dist-exe\PMXWorkbench\PMXWorkbench.exe
# 用 one-folder（不是 one-file）：启动快、杀毒软件误报少、便于替换 .env 与静态资源。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Write-Host "缺虚拟环境" -ForegroundColor Red; exit 1 }
if (-not (Test-Path "apps\console\dist\index.html")) {
    Write-Host "前端未构建：先在 apps/console 执行 npx vite build" -ForegroundColor Red
    exit 1
}

# 把前端产物复制进 Python 包内：PyInstaller 对包内数据文件的支持比 --add-data 稳
$consoleDst = "$root\src\pmx\_console"
if (Test-Path $consoleDst) { Remove-Item $consoleDst -Recurse -Force }
New-Item -ItemType Directory -Path $consoleDst | Out-Null
Copy-Item "$root\apps\console\dist\*" $consoleDst -Recurse -Force

& $python -m PyInstaller --noconfirm --clean `
    --name PMXWorkbench `
    --paths "$root\src" `
    --collect-all fastapi `
    --collect-all starlette `
    --collect-all pydantic `
    --collect-all uvicorn `
    --collect-all sqlalchemy `
    --collect-all jinja2 `
    --collect-data pmx `
    --add-data "$root\src\pmx\_console;pmx/_console" `
    --distpath "dist-exe" --workpath "build-exe" --specpath "build-exe" `
    --add-data "$root\apps\console\dist;apps/console/dist" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    --collect-submodules "sqlalchemy.dialects.sqlite" `
    --collect-submodules "pmx" `
    "$root\scripts\windows_entry.py"

Write-Host ""
# 前端产物拷到 exe 旁边：PyInstaller 的数据打包在本机不稳定（曾出现 _internal/apps 空目录），
# 复制到固定位置后由程序按路径查找，最可靠。
$finalConsole = "$root\dist-exe\PMXWorkbench\console"
if (Test-Path $finalConsole) { Remove-Item $finalConsole -Recurse -Force }
Copy-Item "$root\apps\console\dist" $finalConsole -Recurse -Force

Write-Host "打包完成：dist-exe\PMXWorkbench\PMXWorkbench.exe" -ForegroundColor Green
Write-Host "前端已拷贝到：dist-exe\PMXWorkbench\console" -ForegroundColor Green
