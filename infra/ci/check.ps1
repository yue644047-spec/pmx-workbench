<#
    Local quality gate - the local equivalent of PLT-06 (CI/CD gate).

    A failing gate blocks the merge: the script exits non-zero, and both the
    local pre-commit hook and CI read that code. There is deliberately no
    skip switch: exceptions must go through exception approval and leave an
    audit trail (tech-solution PLT-06).

    Kept ASCII-only on purpose: Windows PowerShell 5.1 reads .ps1 as ANSI and
    would mangle non-ASCII text, breaking parsing.

    Usage: powershell -ExecutionPolicy Bypass -File infra\ci\check.ps1
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

$py = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }

# src layout: pytest reads pythonpath from pyproject; set it explicitly for -c runs
$env:PYTHONPATH = Join-Path $root "src"

Write-Host "== gate 1/3: unit and integration tests =="
& $py -m pytest -q
if ($LASTEXITCODE -ne 0) { Write-Error "tests failed - gate blocked"; exit 1 }

Write-Host "== gate 2/3: dependency license allowlist =="
& $py "infra\ci\license_gate.py"
if ($LASTEXITCODE -ne 0) { Write-Error "license gate failed - gate blocked"; exit 1 }

Write-Host "== gate 3/3: application assembly smoke =="
& $py -c "from pmx.api.app import create_app; app = create_app(); print('app assembled, routes:', len(app.routes))"
if ($LASTEXITCODE -ne 0) { Write-Error "app cannot be assembled - gate blocked"; exit 1 }

Write-Host "all gates passed"
exit 0
