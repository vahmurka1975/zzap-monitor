@echo off
chcp 65001 >nul
cd /d C:\zzap-monitor
call .venv\Scripts\activate
cd backend
start "" http://127.0.0.1:8000
python -m uvicorn main:app --reload
pause