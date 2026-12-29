#!/usr/bin/env python3
"""
Günlük Kapanış Sonrası Hızlı Fiyat Güncelleyici (Incremental OHLCV Updater).
Mevcut data/prices/*.csv dosyalarının son 20 gününü Yahoo Finance'ten çeker;
eğer bölünme veya temettü düzeltmesi (corporate action) tespit ederse o hissenin
tüm geçmişini (2018-01-01'den itibaren) otomatik olarak yeniden indirir.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import List

import pandas as pd
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PRICES_DIR = DATA_DIR / "prices"


def update_all_prices() -> None:
    const_path = DATA_DIR / "xk100_constituents.csv"
    if not const_path.exists():
        raise FileNotFoundError(f"Bileşen listesi bulunamadı: {const_path}")

    df_const = pd.read_csv(const_path)
    symbols: List[str] = [str(s).strip() for s in df_const["Sembol"].tolist()]
    yf_tickers = [f"{s}.IS" for s in symbols]

    today = datetime.now()
    short_start = (today - timedelta(days=25)).strftime("%Y-%m-%d")
    end_str = (today + timedelta(days=1)).strftime("%Y-%m-%d")

    print(f"[{today.strftime('%Y-%m-%d %H:%M:%S')}] {len(symbols)} XK100 hissesi için güncel kapanış verileri çekiliyor...")

    raw = yf.download(
        tickers=yf_tickers,
        start=short_start,
        end=end_str,
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        threads=True,
        progress=False,
    )

    need_full_refresh: List[str] = []
    updated_count = 0

    for sym in symbols:
        yf_sym = f"{sym}.IS"
        csv_path = PRICES_DIR / f"{sym}.csv"
        try:
            sub = raw.copy() if len(yf_tickers) == 1 else raw[yf_sym].copy()
            if isinstance(sub.columns, pd.MultiIndex):
                sub.columns = sub.columns.get_level_values(-1)
            sub = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "Close"])
            sub = sub[(sub["Close"] > 0) & (sub["Open"] > 0)]
            sub.index = pd.to_datetime(sub.index).tz_localize(None)
            sub.index.name = "Date"

            if sub.empty:
                continue

            if not csv_path.exists():
                need_full_refresh.append(sym)
                continue

            old_df = pd.read_csv(csv_path, parse_dates=["Date"], index_col="Date")
            old_df.index = pd.to_datetime(old_df.index).tz_localize(None)

            # Ortak tarihlerde bölünme/temettü kaynaklı geçmiş fiyat değişimi kontrolü
            overlap = old_df.index.intersection(sub.index)
            # Son bar gün içi güncellenmiş olabileceği için sondan bir önceki ortak barı kontrol et
            check_dates = [d for d in overlap if d < overlap.max()] if len(overlap) > 1 else list(overlap)
            split_detected = False
            for cd in check_dates[-3:]:
                old_c = float(old_df.loc[cd, "Close"])
                new_c = float(sub.loc[cd, "Close"])
                if old_c > 0 and abs(new_c / old_c - 1.0) > 0.0025:
                    split_detected = True
                    break

            if split_detected:
                need_full_refresh.append(sym)
            else:
                combined = pd.concat([old_df[~old_df.index.isin(sub.index)], sub]).sort_index()
                combined.index.name = "Date"
                combined.to_csv(csv_path)
                updated_count += 1
        except Exception:
            continue

    if need_full_refresh:
        print(f"Bölünme/temettü veya eksik geçmiş tespit edilen {len(need_full_refresh)} hisse tam yenileniyor: {need_full_refresh}")
        full_tickers = [f"{s}.IS" for s in need_full_refresh]
        raw_full = yf.download(
            tickers=full_tickers,
            start="2018-01-01",
            end=end_str,
            interval="1d",
            auto_adjust=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        for sym in need_full_refresh:
            try:
                sub = raw_full.copy() if len(full_tickers) == 1 else raw_full[f"{sym}.IS"].copy()
                if isinstance(sub.columns, pd.MultiIndex):
                    sub.columns = sub.columns.get_level_values(-1)
                sub = sub[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "Close"])
                sub = sub[(sub["Close"] > 0) & (sub["Open"] > 0)]
                sub.index = pd.to_datetime(sub.index).tz_localize(None)
                sub.index.name = "Date"
                if len(sub) >= 20:
                    sub.to_csv(PRICES_DIR / f"{sym}.csv")
                    updated_count += 1
            except Exception:
                continue

    print(f"Fiyat güncelleme tamamlandı: {updated_count}/{len(symbols)} hisse güncel.")


if __name__ == "__main__":
    update_all_prices()
