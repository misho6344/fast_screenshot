@echo off
net session >nul 2>&1 || (powershell -Command "Start-Process '%~f0' -Verb RunAs" & exit /b)
schtasks /delete /tn FastShot /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v ChromeFastShot /f >nul 2>&1
taskkill /im fastshot.exe /f >nul 2>&1
timeout /t 2 >nul
rmdir /s /q "%LOCALAPPDATA%\FastShot" 2>nul
echo წაშლილია.
pause