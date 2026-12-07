@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo ==== 메일 위젯 설치 파일 만들기 ====

rem conda 'mail' 환경의 python을 우선 사용
set PY=%USERPROFILE%\anaconda3\envs\mail\python.exe
if not exist "%PY%" set PY=%USERPROFILE%\miniconda3\envs\mail\python.exe
if not exist "%PY%" set PY=python

"%PY%" -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 goto fail
"%PY%" build.py
if errorlevel 1 goto fail

echo.
echo 완료! dist 폴더의 MailWidget_Setup_*.exe 를 다른 사람에게 주면 됩니다.
explorer dist
pause
exit /b 0

:fail
echo.
echo 빌드 실패 - 위 오류 메시지를 확인하세요.
pause
exit /b 1
