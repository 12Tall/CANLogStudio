@echo off
REM Build CAN Log Studio for Windows x64 with Nuitka (MSVC).
REM   build_windows.bat            -> standalone folder + onefile exe
REM   build_windows.bat standalone -> standalone folder only
REM Output: build\standalone\CANLogStudio.dist\CANLogStudio.exe and build\onefile\CANLogStudio.exe
setlocal
cd /d "%~dp0"
set MODE=%1
if "%MODE%"=="" set MODE=all
if "%PYTHON%"=="" set PYTHON=python
%PYTHON% scripts\collect_licenses.py || exit /b 1

set COMMON=--enable-plugin=pyside6 ^
 --include-qt-plugins=sensible,platforms,imageformats,iconengines ^
 --include-data-dir=resources=resources ^
 --include-data-files=THIRD_PARTY_NOTICES.md=THIRD_PARTY_NOTICES.md ^
 --include-data-dir=LICENSES=LICENSES ^
 --include-package=can.io ^
 --nofollow-import-to=pytest ^
 --nofollow-import-to=tests ^
 --windows-icon-from-ico=resources/app.ico ^
 --windows-console-mode=attach ^
 --output-filename=CANLogStudio.exe ^
 --product-name="CAN Log Studio" ^
 --product-version=1.0.0 ^
 --file-description="CAN Log Studio" ^
 --company-name="CAN Log Studio" ^
 --msvc=latest ^
 --assume-yes-for-downloads ^
 --remove-output

if /I "%MODE%"=="onefile" goto onefile
%PYTHON% -m nuitka --mode=standalone %COMMON% --output-dir=build\standalone main.py || exit /b 1
if exist build\standalone\CANLogStudio.dist rmdir /s /q build\standalone\CANLogStudio.dist
move build\standalone\main.dist build\standalone\CANLogStudio.dist || exit /b 1
if /I "%MODE%"=="standalone" goto done

:onefile
%PYTHON% -m nuitka --mode=onefile %COMMON% --output-dir=build\onefile main.py || exit /b 1

:done
echo Build finished.
endlocal
