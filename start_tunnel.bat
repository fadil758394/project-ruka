@echo off
setlocal
echo ============================================================
echo   PROJECT RUKA - Cloudflare Tunnel (Expose Local GPU to Vercel)
echo ============================================================
echo.
echo Pastikan setup_and_run.bat sudah berjalan di http://127.0.0.1:8000
echo.

where cloudflared >nul 2>nul
if errorlevel 1 (
  echo cloudflared belum terpasang. Memasang via winget...
  winget install --id Cloudflare.cloudflared -e --accept-package-agreements --accept-source-agreements
  echo.
  echo Setelah selesai install, tutup jendela ini lalu jalankan start_tunnel.bat lagi.
  pause
  exit /b 0
)

echo Menjalankan Cloudflare Quick Tunnel ke http://127.0.0.1:8000 ...
echo Salin URL https://xxxx.trycloudflare.com yang muncul di bawah,
echo lalu tempel di tombol [Backend] pada web Vercel kamu.
echo.
cloudflared tunnel --url http://127.0.0.1:8000
pause
