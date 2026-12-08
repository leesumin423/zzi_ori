@echo off
cd /d "%~dp0"
echo =========================================
echo    미국포트폴리오 엑셀 보정 (화면에 결과 표시)
echo =========================================
echo.
echo  - 엑셀 파일을 먼저 닫아주세요.
echo  - 미국주식_ 시트(종가/배당/환율/Q~Z), 배당시트(월말 환율),
echo    전체주식현황(연말 종가)을 그 시점 기준으로 고쳐 data 폴더 원본에 저장합니다.
echo  - 고치기 전 원본은 output\백업 폴더에 남습니다.
echo.
set PYCMD=
python --version >nul 2>nul
if %errorlevel%==0 set PYCMD=python
if "%PYCMD%"=="" (
    py --version >nul 2>nul
    if not errorlevel 1 set PYCMD=py
)
if "%PYCMD%"=="" (
    echo [안내] Python이 없습니다. 자산대시보드_실행하기.bat 안내를 따라 설치해주세요.
    pause
    exit /b 1
)
%PYCMD% -m pip install --disable-pip-version-check -q openpyxl msoffcrypto-tool lxml
%PYCMD% updater.py
%PYCMD% asset_dashboard.py --fix-excel
echo.
echo 끝났습니다. 위 내용은 output\엑셀보정_내역.txt 에도 저장돼 있어요.
pause
