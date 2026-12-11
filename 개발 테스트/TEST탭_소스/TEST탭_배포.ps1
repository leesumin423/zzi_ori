# TEST 탭 코드를 자금포털에 반영하는 스크립트 (자금포털 PC의 담당자만 실행)
#
#   .\TEST탭_배포.ps1 -Check            바뀐 점만 보여 줍니다(아무것도 복사하지 않음)
#   .\TEST탭_배포.ps1                   바뀐 점을 보고, y를 누르면 백업 후 복사합니다
#   .\TEST탭_배포.ps1 -Portal "포털 폴더 경로"   포털 폴더가 기본 위치가 아닐 때
#
# 복사 대상: devtest_routes.py, templates\devtest.html (포털의 통합포털\ 폴더로)
# 복사하지 않는 것: 로컬실행\ 폴더, app.py (app.py 연결은 포털 쪽에서 따로 관리)
# 반드시 먼저: 합쳐진 PR의 코드를 읽고 확인한 뒤 실행하세요. 이 파일들은 포털 안에서 그대로 실행됩니다.
param(
    [string]$Portal = (Join-Path $PSScriptRoot '..\..\..\통합포털'),
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path (Join-Path $Portal 'app.py'))) { throw "포털 폴더를 찾지 못했습니다: $Portal  (-Portal 로 경로를 지정하세요)" }
$Portal = (Resolve-Path $Portal).Path
$files = @('devtest_routes.py', 'templates\devtest.html')
$changed = @()
foreach ($f in $files) {
    $src = Join-Path $PSScriptRoot $f
    $dst = Join-Path $Portal $f
    if (-not (Test-Path $dst)) { Write-Host "[새 파일] $f"; $changed += $f; continue }
    if ((Get-FileHash $src).Hash -eq (Get-FileHash $dst).Hash) { Write-Host "[변경 없음] $f"; continue }
    Write-Host "[변경] $f"
    git --no-pager diff --no-index --stat -- $dst $src
    git --no-pager diff --no-index -- $dst $src
    $changed += $f
}
if ($changed.Count -eq 0) { Write-Host '반영할 변경이 없습니다.'; return }
if ($Check) { Write-Host "`n(확인만 했습니다. 복사하려면 -Check 없이 다시 실행하세요.)"; return }
$ans = Read-Host "`n위 $($changed.Count)개 파일을 포털에 반영할까요? (y/N)"
if ($ans -ne 'y') { Write-Host '취소했습니다.'; return }
$stamp = Get-Date -Format 'yyyyMMdd_HHmm'
foreach ($f in $changed) {
    $src = Join-Path $PSScriptRoot $f
    $dst = Join-Path $Portal $f
    if (Test-Path $dst) { Copy-Item $dst "$dst.bak_$stamp" }
    Copy-Item $src $dst -Force
    Write-Host "반영: $f"
}
Write-Host "`n포털을 재시작해야 반영됩니다. (9000번 포트의 app.py를 끈 뒤 'Start-ScheduledTask -TaskName TonghapPortal_Watchdog')"
