@echo off
cd /d "%~dp0"

rem Venv fora do OneDrive: sincronizar milhares de arquivos corrompe o ambiente.
set "VENV=%USERPROFILE%\.venvs\streamlit_lattes"

set "UV=uv"
where uv >nul 2>&1 || set "UV=%APPDATA%\Python\Python312\Scripts\uv.exe"

rem Testa se a venv existe E se o interpretador ainda e valido
set "VENV_OK="
if exist "%VENV%\Scripts\streamlit.exe" (
    "%VENV%\Scripts\python.exe" -c "import streamlit" >nul 2>&1 && set "VENV_OK=1"
)

if not defined VENV_OK (
    echo Ambiente virtual ausente ou quebrado. Recriando com uv...
    if exist "%VENV%" rmdir /s /q "%VENV%"
    "%UV%" venv "%VENV%" || goto :erro
    "%UV%" pip install -p "%VENV%" -r requirements.txt || goto :erro
)

"%VENV%\Scripts\streamlit.exe" run app.py
pause
exit /b 0

:erro
echo.
echo Falha ao preparar o ambiente. Verifique se o uv esta instalado.
pause
exit /b 1
