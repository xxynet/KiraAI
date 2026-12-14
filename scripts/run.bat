@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"
cd ..

:: Backward compatibility: rename .venv to venv if needed
if exist ".venv" if not exist "venv" (
    echo [compat] Renaming .venv to venv...
    rename .venv venv
)

set "USE_UV=0"
where uv >nul 2>nul
if not errorlevel 1 (
    set "USE_UV=1"
    echo uv detected. Using uv.
) else (
    echo uv not found. Falling back to the system Python.
)

echo [1/4] Testing pip mirrors...

set "MIRROR_URL="
set "BEST_SPEED=-1"
set "REACHABLE_MIRRORS="

for %%M in (
    "pypi.org|https://pypi.org/simple/"
    "pypi.tuna.tsinghua.edu.cn|https://pypi.tuna.tsinghua.edu.cn/simple/"
    "mirrors.aliyun.com|https://mirrors.aliyun.com/pypi/simple/"
    "mirrors.cloud.tencent.com|https://mirrors.cloud.tencent.com/pypi/simple/"
) do (
    for /f "tokens=1,2 delims=|" %%N in ("%%~M") do (
        set "NAME=%%N"
        set "URL=%%O"
        call :test_mirror
    )
)

echo.
if defined MIRROR_URL (
    echo   Selected: !MIRROR_URL!
) else (
    echo   No package index is reachable.
)

if not exist "venv" (
    echo [2/4] Creating virtual environment...
    if "!USE_UV!"=="1" (
        if defined MIRROR_URL (
            uv venv venv --python 3.11 --seed --index-url "!MIRROR_URL!"
            if errorlevel 1 (
                echo uv failed to create the virtual environment. Falling back to the system Python.
                set "USE_UV=0"
                python -m venv --clear venv
            )
        ) else (
            echo Skipping uv environment creation because no package index was selected.
            set "USE_UV=0"
            python -m venv venv
        )
    ) else (
        python -m venv venv
    )
    if errorlevel 1 (
        echo Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo Virtual environment already exists.
)

echo [3/4] Activating virtual environment...
call .\venv\Scripts\activate.bat
if errorlevel 1 (
    echo Failed to activate virtual environment.
    pause
    exit /b 1
)

echo [4/4] Installing dependencies...
if not defined MIRROR_URL (
    echo   All mirrors unreachable, using default PyPI.
    set "MIRROR_URL=https://pypi.org/simple/"
)

if "!USE_UV!"=="1" (
    uv pip install --python ".\venv\Scripts\python.exe" --upgrade pip -i "!MIRROR_URL!"
) else (
    python -m pip install --upgrade pip -i "!MIRROR_URL!"
)
if errorlevel 1 echo Warning: Failed to upgrade pip. Continuing with dependency installation.

call :install_requirements "!MIRROR_URL!"
if not errorlevel 1 goto :install_done

for %%M in (!REACHABLE_MIRRORS!) do (
    if /i not "%%M"=="!MIRROR_URL!" (
        echo   Retrying dependency installation with %%M
        call :install_requirements "%%M"
        if not errorlevel 1 goto :install_done
    )
)

echo   Retrying dependency installation with !MIRROR_URL!
call :install_requirements "!MIRROR_URL!"
if not errorlevel 1 goto :install_done

echo Failed to install dependencies.
pause
exit /b 1

:install_requirements
if "!USE_UV!"=="1" (
    uv pip install --python ".\venv\Scripts\python.exe" -r requirements.txt -i "%~1"
) else (
    python -m pip install -r requirements.txt -i "%~1"
)
if errorlevel 1 exit /b 1
exit /b 0

:test_mirror
set "T=" & set "SPEED=" & set "HTTP=" & set "OK=" & set "SPEED_INT="
for /f "tokens=1-3" %%A in ('curl -s -o NUL -r 0-32767 -w "%%{http_code} %%{time_connect} %%{speed_download}" -m 5 "!URL!" 2^>NUL') do (set "HTTP=%%A" & set "T=%%B" & set "SPEED=%%C")
if "!HTTP!"=="200" set "OK=1"
if "!HTTP!"=="206" set "OK=1"
if defined OK (
    set "REACHABLE_MIRRORS=!REACHABLE_MIRRORS! !URL!"
    for /f "tokens=1 delims=." %%S in ("!SPEED!") do set "SPEED_INT=%%S"
    if not defined SPEED_INT set "SPEED_INT=0"
    call :parse_ms "!T!" MS
    call :format_speed !SPEED_INT! FMT
    echo     !NAME! ... !MS!ms, !FMT!
    if !SPEED_INT! gtr !BEST_SPEED! (set "BEST_SPEED=!SPEED_INT!" & set "MIRROR_URL=!URL!")
) else (
    echo     !NAME! ... unreachable
)
goto :eof

:parse_ms
set "S=%~1"
for /f "tokens=1,2 delims=." %%X in ("%S%") do (set "SEC=%%X" & set "FRAC=%%Y")
if not defined SEC set "SEC=0"
set "FRAC=%FRAC%000"
set "FRAC=%FRAC:~0,3%"
set /a "MS_VAL=%SEC%*1000+1%FRAC%-1000"
set "%~2=%MS_VAL%"
goto :eof

:format_speed
set /a "VAL=%~1"
if !VAL! geq 1048576 (
    set /a "DISP=!VAL!/1048576"
    set "%~2=!DISP! MB/s"
) else if !VAL! geq 1024 (
    set /a "DISP=!VAL!/1024"
    set "%~2=!DISP! KB/s"
) else (
    set "%~2=!VAL! B/s"
)
goto :eof

:install_done

echo ==============================
echo  Launching application...
echo ==============================

setlocal disabledelayedexpansion
python main.py %*
pause
