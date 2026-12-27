@echo off
setlocal DisableDelayedExpansion
rem Run from an empty output folder in the x64 Native Tools command prompt.
if not defined WindowsSdkDir exit /b 2
if not defined WindowsSDKVersion exit /b 2
if /i not "%~nx1"=="UnrealEditor.exe" exit /b 2
if not exist "%~f1" exit /b 2
if exist ClockScoped.exe exit /b 3
if exist ClockBeacon.exe exit /b 3
set "EDITOR_PATH=%~f1"
set "EDITOR_PATH=%EDITOR_PATH:\=\\%"
cl /nologo /std:c++20 /O2 /EHsc /DUNICODE /D_UNICODE /DWINVER=0x0A00 /D_WIN32_WINNT=0x0A00 /DNTDDI_VERSION=0x0A00000B "/DUE_EDITOR_EXE=L\"%EDITOR_PATH%\"" /I"%WindowsSdkDir%Include\%WindowsSDKVersion%cppwinrt" "%~dp0ClockScoped.cpp" /link windowsapp.lib d3d11.lib dxgi.lib mmdevapi.lib ole32.lib user32.lib
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /O2 /EHsc /DUNICODE /D_UNICODE "%~dp0ClockBeacon.cpp" /link user32.lib gdi32.lib winmm.lib
exit /b %errorlevel%
