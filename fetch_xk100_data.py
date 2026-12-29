#!/usr/bin/env python3
"""
Güncel BIST Katılım 100 (XK100) hisse listesini ve 5 yıllık backtest + uzun ısınma payı
(RSI 50 + EMA 150 yakınsaması için 2018-01-01'den itibaren) günlük OHLCV verilerini indirir.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List

import pandas as pd
import requests
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PRICES_DIR = DATA_DIR / "prices"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Content-Type": "application/json",
}


def fetch_xk100_from_tradingview() -> List[Dict[str, str]]:
    """TradingView Turkey Scanner API üzerinden güncel BIST:XK100 bileşenlerini çeker."""
    url = "https://scanner.tradingview.com/turkey/scan"
    payload1 = {
        "symbols": {"symbolset": ["SYML:BIST;XK100"]},
        "columns": ["name", "description", "sector", "market_cap_basic", "close"],
        "sort": {"sortBy": "name", "sortOrder": "asc"},
        "range": [0, 300],
    }
    resp = requests.post(url, headers=HEADERS, json=payload1, timeout=20)
    if resp.status_code == 200:
        rows = resp.json().get("data", [])
        if len(rows) >= 50:
            items = []
            for r in rows:
                d = r.get("d", [])
                ticker = str(d[0]).strip() if len(d) > 0 and d[0] else r.get("s", "").split(":")[-1]
                desc = str(d[1]).strip() if len(d) > 1 and d[1] else ticker
                sector = str(d[2]).strip() if len(d) > 2 and d[2] else "Belirtilmemiş"
                mcap = float(d[3]) if len(d) > 3 and d[3] is not None else 0.0
                items.append({"Sembol": ticker, "Sirket": desc, "Sektor": sector, "PiyasaDegeri": mcap})
            print(f"[TradingView SYML:BIST;XK100] {len(items)} hisse bulundu.")
            return items
    raise RuntimeError(f"TradingView XK100 listesi çekilemedi (HTTP {resp.status_code}).")


def download_prices(constituents: List[Dict[str, str]], warmup_start: str = "2018-01-01") -> Dict[str, str]:
    """
    Yahoo Finance üzerinden tüm hisselerin `warmup_start` tarihinden itibaren günlük
    (auto_adjust=True: bölünme/temettü düzeltmeli) fiyatlarını indirir.
    2018-01-01 başlangıcı, 5 yıllık pencere öncesinde ~1000 işlem günü ısınma verisi sağlayarak
    RSI(50) ve EMA(150) değerlerinin TradingView ile birebir yakınsamasını garanti eder.
    """
    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    end_str = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    yf_tickers = [f"{item['Sembol']}.IS" for item in constituents]
    print(f"{len(yf_tickers)} hisse için Yahoo Finance verisi indiriliyor ({warmup_start} -> {end_str})...")

    status_map: Dict[str, str] = {}
    batch_size = 50
    for b_start in range(0, len(yf_tickers), batch_size):
        batch = yf_tickers[b_start : b_start + batch_size]
        raw = yf.download(
            tickers=batch,
            start=warmup_start,
            end=end_str,
            interval="1d",
            auto_adjust=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )

        for yf_sym in batch:
            base_sym = yf_sym.replace(".IS", "")
            try:
                sub = raw.copy() if len(batch) == 1 else raw[yf_sym].copy()
                if isinstance(sub.columns, pd.MultiIndex):
                    sub.columns = sub.columns.get_level_values(-1)
                sub = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "Close"])
                sub = sub[(sub["Close"] > 0) & (sub["Open"] > 0)]
                if len(sub) >= 20:
                    sub.index.name = "Date"
                    sub.to_csv(PRICES_DIR / f"{base_sym}.csv")
                    status_map[base_sym] = f"OK ({len(sub)} bar)"
                else:
                    status_map[base_sym] = "EKSİK/BOŞ"
            except Exception as exc:
                status_map[base_sym] = f"HATA: {exc}"

    missing = [s for s, st in status_map.items() if not st.startswith("OK")]
    if missing:
        for base_sym in missing:
            try:
                t = yf.Ticker(f"{base_sym}.IS")
                sub = t.history(start=warmup_start, end=end_str, interval="1d", auto_adjust=True)
                if sub is not None and not sub.empty:
                    sub = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "Close"])
                    sub = sub[(sub["Close"] > 0) & (sub["Open"] > 0)]
                    if len(sub) >= 20:
                        sub.index = pd.to_datetime(sub.index).tz_localize(None)
                        sub.index.name = "Date"
                        sub.to_csv(PRICES_DIR / f"{base_sym}.csv")
                        status_map[base_sym] = f"OK ({len(sub)} bar)"
            except Exception as exc:
                status_map[base_sym] = f"HATA: {exc}"
            time.sleep(0.2)

    return status_map


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    const_path = DATA_DIR / "xk100_constituents.csv"
    if const_path.exists():
        df_const = pd.read_csv(const_path)
        print(f"Mevcut XK100 bileşen listesi kullanılıyor: {len(df_const)} hisse.")
    else:
        constituents = fetch_xk100_from_tradingview()
        df_const = pd.DataFrame(constituents).drop_duplicates(subset=["Sembol"]).sort_values("Sembol").reset_index(drop=True)
        df_const.to_csv(const_path, index=False)

    status_map = download_prices(df_const.to_dict("records"), warmup_start="2018-01-01")
    ok_count = sum(1 for v in status_map.values() if v.startswith("OK"))
    fail_items = {k: v for k, v in status_map.items() if not v.startswith("OK")}
    print(f"Veri indirme tamamlandı: {ok_count}/{len(df_const)} hisse başarılı.")
    if fail_items:
        print("İndirilemeyen / Yetersiz verili hisseler:", json.dumps(fail_items, ensure_ascii=False))


if __name__ == "__main__":
    main()
