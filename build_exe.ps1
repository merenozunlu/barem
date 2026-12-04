$ErrorActionPreference = "Stop"

Write-Host "=== [0/4] Acik Barem Surecleri Kontrol Ediliyor ===" -ForegroundColor Cyan
Stop-Process -Name "Barem", "BaremLisansUretici" -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 700

Write-Host "=== [1/4] C Finansal Motoru Derleniyor (Guvenlik Sertlestirilmis 64-bit DLL) ===" -ForegroundColor Cyan
$gcc = "C:\Program Files (x86)\Embarcadero\Dev-Cpp\TDM-GCC-64\bin\gcc.exe"
if (-not (Test-Path $gcc)) {
    $gccCmd = Get-Command gcc -ErrorAction SilentlyContinue
    if ($gccCmd) { $gcc = $gccCmd.Source } else { throw "GCC derleyicisi bulunamadi!" }
}

& $gcc -O3 -Wall -Wextra -Werror -std=c99 -shared -static-libgcc -DBAREM_CLIENT_BUILD "src\core\barem_engine.c" -o "src\core\barem_engine.dll" -lm
if ($LASTEXITCODE -ne 0) { throw "GCC derleme hatasi!" }

Write-Host "=== [2/4] Uygulama Ikonu Olusturuluyor ===" -ForegroundColor Cyan
python "tools\generate_icon.py"
if ($LASTEXITCODE -ne 0) { throw "Ikon uretim hatasi!" }

Write-Host "=== [3/4] Musteri Uygulamasi Paketleniyor (dist\Barem.exe - Ozel Anahtar ICERMEZ!) ===" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --name "Barem" `
    --icon "assets\barem.ico" `
    --exclude-module "numpy" `
    --exclude-module "PIL" `
    --exclude-module "scipy" `
    --add-binary "src\core\barem_engine.dll;src\core" `
    --add-data "src\ui;src\ui" `
    "main.py"
if ($LASTEXITCODE -ne 0) { throw "Barem.exe paketleme hatasi!" }

Write-Host "=== [4/4] Satici Lisans Uretici Paketleniyor (dist\BaremLisansUretici.exe) ===" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --name "BaremLisansUretici" `
    --icon "assets\barem.ico" `
    --add-binary "src\core\barem_engine.dll;src\core" `
    --add-data ".secrets\ed25519_private.pem;.secrets" `
    "keygen.py"
if ($LASTEXITCODE -ne 0) { throw "BaremLisansUretici.exe paketleme hatasi!" }

Write-Host "`nDERLEME TAMAMLANDI!" -ForegroundColor Green
Get-ChildItem "dist\*.exe" | Select-Object Name, @{Name="Boyut (MB)";Expression={[math]::Round($_.Length / 1MB, 2)}}, LastWriteTime
