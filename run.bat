@echo off
rem 时寂桌宠启动器（开发模式）
cd /d "%~dp0"
python main.py
if errorlevel 1 (
    echo.
    echo 启动失败。请确认已安装依赖：pip install -r requirements.txt
    pause
)
