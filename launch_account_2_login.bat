@echo off
echo ========================================================
echo Launching Chrome for Gemini Account 2 Authentication...
echo Profile Directory: data\browser_profiles\account_2
echo ========================================================
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --user-data-dir="%~dp0data\browser_profiles\account_2" "https://gemini.google.com/app"
pause
