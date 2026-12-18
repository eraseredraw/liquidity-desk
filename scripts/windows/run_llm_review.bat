@echo off
cd /d "%~dp0..\.."
python3.13.exe -m liquidity_desk.llm.llm_review %*