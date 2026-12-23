@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
python -X utf8 "%~dp0import_ui.pyw" %*
if errorlevel 1 pause
popd
