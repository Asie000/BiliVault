@echo off
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  echo [BiliVault] 未找到后端虚拟环境: %CD%\.venv\Scripts\python.exe
  echo 请先执行以下命令初始化虚拟环境并安装依赖：
  echo   cd /d "%~dp0backend"
  echo   python -m venv .venv
  echo   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
  echo 如需 NVIDIA GPU CUDA 转写加速，请改用 requirements-gpu.txt
  pause
  exit /b 1
)
.\.venv\Scripts\python.exe -m app.main
pause
