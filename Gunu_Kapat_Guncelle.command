#!/bin/zsh
# ============================================================================
# XK100 Şampiyonlar Fonu — Gün Sonu Tek Tık Güncelleyici (macOS Çift Tıkla)
# Kullanım: Her işlem günü BIST kapanışından (18:10) sonra çift tıklayın.
# ============================================================================

set -e
cd "$(dirname "$0")"

echo "============================================================"
echo "  XK100 ŞAMPİYONLAR FONU — GÜN SONU GÜNCELLEMESİ BAŞLIYOR"
echo "============================================================"

# 1) Yahoo Finance üzerinden güncel kapanış fiyatlarını çek
./.venv/bin/python update_prices_incremental.py

# 2) Fon muhasebesini işle ve docs/index.html + iCloud kopyasını üret
./.venv/bin/python fund_manager.py

# 3) GitHub Pages bağlantısı varsa otomatik buluta (mobil linke) gönder
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if git remote get-url origin >/dev/null 2>&1; then
    echo ""
    echo "GitHub Pages mobil sayfası güncelleniyor..."
    git add docs/ fund_data/fund_state.json fund_data/champion_universe.json
    if ! git diff --cached --quiet; then
      TIMESTAMP=$(date "+%Y-%m-%d %H:%M")
      git commit -m "Fon gün sonu güncellemesi: $TIMESTAMP"
      git push origin HEAD
      echo "✅ Mobil web sayfanız (GitHub Pages) başarıyla güncellendi!"
    else
      echo "ℹ️ GitHub üzerinde değişiklik yok, zaten güncel."
    fi
  else
    echo ""
    echo "ℹ️ Not: Henüz GitHub Pages uzak deposu (origin) bağlanmamış."
    echo "   Yerel ve iCloud Drive paneliniz güncellendi."
  fi
fi

# 4) Güncellenen web panelini tarayıcıda aç
open "docs/index.html"

echo ""
echo "✅ İşlem tamamlandı! Pencereyi kapatabilirsiniz."
