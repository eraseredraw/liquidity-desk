@echo off
setlocal
set PYTHONIOENCODING=utf-8
cd /d "%~dp0..\.."
python3.13.exe -m liquidity_desk.trading.sentinel %*
endlocal