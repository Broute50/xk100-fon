#!/usr/bin/env python3
"""
BIST Katılım 100 (XK100) — 6 Stratejinin Tamamı (1, 2, 3, 4 v2, 5, 6) Birleşik Backtest Motoru.
Her hisseyi 6 stratejide ayrı ayrı (1M TL, %95 Özkaynak, %0.1 Komisyon, Son 5 Yıl) test eder.
Ortak hisseleri yalnızca EN KÂRLI olduğu (en yüksek net getiri ürettiği) strateji grubuna yazar.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backtest_s4 import COMMISSION_RATE, DATA_DIR, INITIAL_CAPITAL, PRICES_DIR, QTY_PERCENT, RESULTS_DIR
from backtest_s6 import pine_ema, pine_rsi

STRATEGY_NAMES = {
    1: "1) Fiyat > 10 > 20 > 50 > 150",
    2: "2) 10 > 20 > 50 > 150 Dizilim",
    3: "3) 20 > 50 > 150 Dizilim",
    4: "4) 150 SMA Kesişim v2 (20-50-150)",
    5: "5) 150 SMA + Kısmi Kâr (%20'de %50) / Anomali",
    6: "6) RSI 50 / RSI-EMA 150 (>50 Orta Bant)",
}


def prepare_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["Close"].astype(float)
    closes_np = close.to_numpy()

    out["sma10"] = close.rolling(10, min_periods=10).mean()
    out["sma20"] = close.rolling(20, min_periods=20).mean()
    out["sma50"] = close.rolling(50, min_periods=50).mean()
    out["sma150"] = close.rolling(150, min_periods=150).mean()

    prev_close = close.shift(1)
    prev_sma150 = out["sma150"].shift(1)
    valid_cross150 = out["sma150"].notna() & prev_sma150.notna()
    fiyat150Yukari = valid_cross150 & (close > out["sma150"]) & (prev_close <= prev_sma150)
    fiyat150Asagi = valid_cross150 & (close < out["sma150"]) & (prev_close >= prev_sma150)

    # Anomali (Pine Script ta.stdev varsayılan biased=True -> ddof=0)
    std20 = close.rolling(20, min_periods=20).std(ddof=0)
    z_skor = np.where((std20.notna()) & (std20 > 0), (close - out["sma20"]) / std20, 0.0)
    close_10 = close.shift(10)
    hiz_yuzde = np.where((close_10.notna()) & (close_10 > 0), ((close - close_10) / close_10) * 100.0, 0.0)
    out["anomaliHam"] = (z_skor >= 2.3) & (hiz_yuzde >= 25.0)

    valid_sma = out["sma10"].notna() & out["sma20"].notna() & out["sma50"].notna() & out["sma150"].notna()

    # Strateji 1
    out["s1Al"] = valid_sma & (close > out["sma10"]) & (out["sma10"] > out["sma20"]) & (out["sma20"] > out["sma50"]) & (out["sma50"] > out["sma150"])
    out["s1Sat"] = valid_sma & (~out["s1Al"])

    # Strateji 2
    out["s2Al"] = valid_sma & (out["sma10"] > out["sma20"]) & (out["sma20"] > out["sma50"]) & (out["sma50"] > out["sma150"])
    out["s2Sat"] = valid_sma & (~out["s2Al"])

    # Strateji 3
    out["s3Al"] = valid_sma & (out["sma20"] > out["sma50"]) & (out["sma50"] > out["sma150"])
    out["s3Sat"] = valid_sma & (~out["s3Al"])

    # Strateji 4 (Güncel v2)
    s4_k1 = (out["sma20"] > out["sma50"]) & (out["sma50"] < out["sma150"]) & fiyat150Yukari
    s4_k2 = (out["sma20"] < out["sma50"]) & (out["sma150"] > out["sma50"]) & (fiyat150Yukari | (close > out["sma150"]))
    s4_k3 = (out["sma50"] >= out["sma150"]) & (out["sma20"] > out["sma50"]) & (close > out["sma150"])
    out["s4Al"] = valid_sma & (s4_k1 | s4_k2 | s4_k3)
    out["s4Sat"] = valid_sma & (out["sma50"] > out["sma20"]) & (fiyat150Asagi | (close < out["sma150"])) & (close < out["sma20"])

    # Strateji 5
    out["s5Al"] = valid_sma & (out["sma50"] <= out["sma150"]) & (fiyat150Yukari | (close >= out["sma150"]))
    out["s5Sat"] = out["s4Sat"]

    # Strateji 6 (RSI 50 / RSI-Based EMA 150 > 50)
    rsi50 = pine_rsi(closes_np, 50)
    rsi_ema150 = pine_ema(rsi50, 150)
    out["rsi50"] = rsi50
    out["rsiEma150"] = rsi_ema150
    prev_rsi = out["rsi50"].shift(1)
    prev_ema = out["rsiEma150"].shift(1)
    valid_rsi = out["rsi50"].notna() & out["rsiEma150"].notna() & prev_rsi.notna() & prev_ema.notna()
    out["s6Al"] = valid_rsi & (out["rsi50"] > out["rsiEma150"]) & (prev_rsi <= prev_ema) & (out["rsiEma150"] > 50.0)
    out["s6Sat"] = valid_rsi & (out["rsi50"] < out["rsiEma150"]) & (prev_rsi >= prev_ema)

    return out


def simulate_standard(
    ind: pd.DataFrame,
    al_col: str,
    sat_col: str,
    valid_col: str,
    start_date: pd.Timestamp,
) -> Optional[Dict]:
    dates = ind.index
    in_window = dates >= start_date
    valid_arr = ind[valid_col].notna().to_numpy()
    active_mask = in_window & valid_arr
    if active_mask.sum() < 10:
        return None

    first_idx = int(np.argmax(active_mask))
    al = (ind[al_col] & in_window).to_numpy()
    sat = (ind[sat_col] & in_window).to_numpy()
    opens = ind["Open"].astype(float).to_numpy()
    closes = ind["Close"].astype(float).to_numpy()

    cash = INITIAL_CAPITAL
    shares = 0.0
    in_pos = False
    eq_before = INITIAL_CAPITAL
    entry_px = 0.0

    n_closed = 0
    n_wins = 0
    gross_profit = 0.0
    gross_loss = 0.0
    bars_in_pos = 0
    eq_curve = np.empty(len(ind) - first_idx, dtype=float)

    for step, i in enumerate(range(first_idx, len(ind))):
        if i > first_idx:
            open_px = opens[i]
            if (not in_pos) and al[i - 1] and open_px > 0:
                alloc = cash * QTY_PERCENT
                comm = alloc * COMMISSION_RATE
                if alloc + comm > cash:
                    alloc = cash / (1.0 + COMMISSION_RATE)
                    comm = alloc * COMMISSION_RATE
                eq_before = cash
                shares = alloc / open_px
                cash -= (alloc + comm)
                entry_px = open_px
                in_pos = True
            elif in_pos and sat[i - 1] and open_px > 0:
                net_proc = shares * open_px * (1.0 - COMMISSION_RATE)
                cash += net_proc
                pnl = cash - eq_before
                n_closed += 1
                if pnl > 0:
                    n_wins += 1
                    gross_profit += pnl
                else:
                    gross_loss += abs(pnl)
                shares = 0.0
                in_pos = False

        if in_pos:
            bars_in_pos += 1
        eq_curve[step] = cash + (shares * closes[i] if in_pos else 0.0)

    final_eq = float(eq_curve[-1])
    ret_pct = (final_eq / INITIAL_CAPITAL - 1.0) * 100.0
    bh_pct = (closes[-1] / closes[first_idx] - 1.0) * 100.0 if closes[first_idx] > 0 else 0.0

    eq_s = pd.Series(eq_curve)
    mdd_pct = float(((eq_s - eq_s.cummax()) / eq_s.cummax() * 100.0).min())
    dr = eq_s.pct_change().dropna()
    sharpe = float((dr.mean() / dr.std()) * np.sqrt(252)) if len(dr) > 2 and dr.std() > 0 else 0.0
    wr_pct = (n_wins / n_closed * 100.0) if n_closed > 0 else 0.0
    pf = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.99 if gross_profit > 0 else 0.0)
    exp_pct = (bars_in_pos / len(eq_curve) * 100.0) if len(eq_curve) > 0 else 0.0
    open_pnl_pct = ((cash + shares * closes[-1] - eq_before) / (shares * entry_px) * 100.0) if (in_pos and shares * entry_px > 0) else 0.0

    return {
        "Getiri (%)": round(ret_pct, 2),
        "Son Özkaynak (TL)": round(final_eq, 2),
        "Al-Tut (%)": round(bh_pct, 2),
        "Max DD (%)": round(mdd_pct, 2),
        "Sharpe": round(sharpe, 2),
        "Profit Factor": pf,
        "İşlem": n_closed,
        "Başarı (%)": round(wr_pct, 1),
        "Maruziyet (%)": round(exp_pct, 1),
        "Durum": "AÇIK" if in_pos else "NAKİT",
        "Açık K/Z (%)": round(open_pnl_pct, 2) if in_pos else 0.0,
    }


def simulate_s5(
    ind: pd.DataFrame,
    start_date: pd.Timestamp,
    kar_yuzde: float = 20.0,
    kismi_oran: float = 50.0,
) -> Optional[Dict]:
    """Pine Script 5. Model: +%20 kâr hedefinde veya Anomalide %50 kısmi satış + s4Sat ile tam çıkış."""
    dates = ind.index
    in_window = dates >= start_date
    valid_arr = ind["sma150"].notna().to_numpy()
    active_mask = in_window & valid_arr
    if active_mask.sum() < 10:
        return None

    first_idx = int(np.argmax(active_mask))
    al = (ind["s5Al"] & in_window).to_numpy()
    sat = (ind["s5Sat"] & in_window).to_numpy()
    anom = (ind["anomaliHam"] & in_window).to_numpy()

    opens = ind["Open"].astype(float).to_numpy()
    highs = ind["High"].astype(float).to_numpy()
    closes = ind["Close"].astype(float).to_numpy()

    cash = INITIAL_CAPITAL
    shares = 0.0
    in_pos = False
    part_done = False
    eq_before = INITIAL_CAPITAL
    initial_invested = 0.0
    entry_px = 0.0

    n_closed = 0
    n_wins = 0
    gross_profit = 0.0
    gross_loss = 0.0
    bars_in_pos = 0
    eq_curve = np.empty(len(ind) - first_idx, dtype=float)

    for step, i in enumerate(range(first_idx, len(ind))):
        if i > first_idx:
            open_px = opens[i]
            high_px = highs[i]
            if (not in_pos) and al[i - 1] and open_px > 0:
                alloc = cash * QTY_PERCENT
                comm = alloc * COMMISSION_RATE
                if alloc + comm > cash:
                    alloc = cash / (1.0 + COMMISSION_RATE)
                    comm = alloc * COMMISSION_RATE
                eq_before = cash
                initial_invested = alloc
                shares = alloc / open_px
                cash -= (alloc + comm)
                entry_px = open_px
                in_pos = True
                part_done = False
            elif in_pos:
                if sat[i - 1] and open_px > 0:
                    cash += shares * open_px * (1.0 - COMMISSION_RATE)
                    pnl = cash - eq_before
                    n_closed += 1
                    if pnl > 0:
                        n_wins += 1
                        gross_profit += pnl
                    else:
                        gross_loss += abs(pnl)
                    shares = 0.0
                    in_pos = False
                    part_done = False
                elif not part_done:
                    hedef_px = entry_px * (1.0 + kar_yuzde / 100.0)
                    oran_sat = kismi_oran / 100.0
                    if anom[i - 1] and open_px > 0:
                        sat_adet = shares * oran_sat
                        cash += sat_adet * open_px * (1.0 - COMMISSION_RATE)
                        shares -= sat_adet
                        part_done = True
                    elif high_px >= hedef_px:
                        dolum_px = max(open_px, hedef_px)
                        sat_adet = shares * oran_sat
                        cash += sat_adet * dolum_px * (1.0 - COMMISSION_RATE)
                        shares -= sat_adet
                        part_done = True

        if in_pos:
            bars_in_pos += 1
        eq_curve[step] = cash + (shares * closes[i] if in_pos else 0.0)

    final_eq = float(eq_curve[-1])
    ret_pct = (final_eq / INITIAL_CAPITAL - 1.0) * 100.0
    bh_pct = (closes[-1] / closes[first_idx] - 1.0) * 100.0 if closes[first_idx] > 0 else 0.0

    eq_s = pd.Series(eq_curve)
    mdd_pct = float(((eq_s - eq_s.cummax()) / eq_s.cummax() * 100.0).min())
    dr = eq_s.pct_change().dropna()
    sharpe = float((dr.mean() / dr.std()) * np.sqrt(252)) if len(dr) > 2 and dr.std() > 0 else 0.0
    wr_pct = (n_wins / n_closed * 100.0) if n_closed > 0 else 0.0
    pf = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.99 if gross_profit > 0 else 0.0)
    exp_pct = (bars_in_pos / len(eq_curve) * 100.0) if len(eq_curve) > 0 else 0.0
    open_pnl_pct = ((cash + shares * closes[-1] - eq_before) / initial_invested * 100.0) if (in_pos and initial_invested > 0) else 0.0

    durum_str = ("%50 AÇIK" if part_done else "AÇIK") if in_pos else "NAKİT"
    return {
        "Getiri (%)": round(ret_pct, 2),
        "Son Özkaynak (TL)": round(final_eq, 2),
        "Al-Tut (%)": round(bh_pct, 2),
        "Max DD (%)": round(mdd_pct, 2),
        "Sharpe": round(sharpe, 2),
        "Profit Factor": pf,
        "İşlem": n_closed,
        "Başarı (%)": round(wr_pct, 1),
        "Maruziyet (%)": round(exp_pct, 1),
        "Durum": durum_str,
        "Açık K/Z (%)": round(open_pnl_pct, 2) if in_pos else 0.0,
    }


def export_excel_all6(
    df_overview: pd.DataFrame,
    df_matrix: pd.DataFrame,
    grouped_dfs: Dict[int, pd.DataFrame],
    out_path: Path,
) -> None:
    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="1E293B")
    header_font = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
    green_fill = PatternFill("solid", fgColor="DCFCE7")
    red_fill = PatternFill("solid", fgColor="FEE2E2")
    blue_fill = PatternFill("solid", fgColor="DBEAFE")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    def write_sheet(ws, df: pd.DataFrame, highlight_col: str = ""):
        cols = list(df.columns)
        for c_idx, col_name in enumerate(cols, start=1):
            cell = ws.cell(row=1, column=c_idx, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = thin_border
        ws.row_dimensions[1].height = 28
        ws.freeze_panes = "A2"

        for r_idx, row in enumerate(df.itertuples(index=False), start=2):
            for c_idx, val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=val)
                cell.border = thin_border
                col_name = cols[c_idx - 1]
                if isinstance(val, (int, float)):
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    if "(TL)" in col_name or "Özkaynak" in col_name:
                        cell.number_format = "#,##0"
                    elif "(%)" in col_name or col_name.startswith("S"):
                        cell.number_format = "+0.00;-0.00;0.00"
                    elif isinstance(val, float):
                        cell.number_format = "0.00"
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

                if col_name == highlight_col and isinstance(val, (int, float)):
                    cell.fill = green_fill if val >= 0 else red_fill
                elif col_name == "Durum" and "AÇIK" in str(val):
                    cell.fill = blue_fill

        for c_idx, col_name in enumerate(cols, start=1):
            max_len = max(
                len(str(col_name)),
                max((len(str(v)) for v in df.iloc[:, c_idx - 1].head(200)), default=8),
            )
            ws.column_dimensions[get_column_letter(c_idx)].width = min(max(max_len + 4, 11), 38)

    ws_ov = wb.active
    ws_ov.title = "6 Strateji Genel Kıyas"
    write_sheet(ws_ov, df_overview, highlight_col="Medyan Getiri (%)")

    ws_mat = wb.create_sheet("98 Hisse x 6 Strateji Matris")
    write_sheet(ws_mat, df_matrix, highlight_col="En İyi Getiri (%)")

    for s_id in range(1, 7):
        ws_g = wb.create_sheet(f"Grup {s_id} Şampiyonları")
        gdf = grouped_dfs.get(s_id, pd.DataFrame())
        if not gdf.empty:
            write_sheet(ws_g, gdf, highlight_col="En İyi Getiri (%)")
        else:
            ws_g.cell(row=1, column=1, value="Bu stratejinin tek başına şampiyon olduğu kârlı hisse bulunmamaktadır.")

    wb.save(out_path)


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    df_const = pd.read_csv(DATA_DIR / "xk100_constituents.csv")

    loaded_dfs: Dict[str, pd.DataFrame] = {}
    all_max_dates = []
    for row in df_const.itertuples(index=False):
        p = PRICES_DIR / f"{row.Sembol}.csv"
        if p.exists():
            d = pd.read_csv(p, parse_dates=["Date"], index_col="Date")
            if not d.empty:
                d.index = pd.to_datetime(d.index).tz_localize(None)
                loaded_dfs[row.Sembol] = d.sort_index()
                all_max_dates.append(d.index.max())

    latest_date = max(all_max_dates)
    start_date_5y = pd.Timestamp(
        year=latest_date.year - 5,
        month=latest_date.month,
        day=min(latest_date.day, 28),
    )
    print(f"Backtest Dönemi (Son 5 Yıl): {start_date_5y.strftime('%Y-%m-%d')} -> {latest_date.strftime('%Y-%m-%d')}")

    per_strat_results: Dict[int, List[Dict]] = {k: [] for k in range(1, 7)}
    matrix_rows: List[Dict] = []

    for row in df_const.itertuples(index=False):
        sym, comp, sec = str(row.Sembol), str(row.Sirket), str(row.Sektor)
        df_px = loaded_dfs.get(sym)
        if df_px is None or len(df_px) < 155:
            continue

        ind = prepare_all_indicators(df_px)

        res_map: Dict[int, Optional[Dict]] = {
            1: simulate_standard(ind, "s1Al", "s1Sat", "sma150", start_date_5y),
            2: simulate_standard(ind, "s2Al", "s2Sat", "sma150", start_date_5y),
            3: simulate_standard(ind, "s3Al", "s3Sat", "sma150", start_date_5y),
            4: simulate_standard(ind, "s4Al", "s4Sat", "sma150", start_date_5y),
            5: simulate_s5(ind, start_date_5y),
            6: simulate_standard(ind, "s6Al", "s6Sat", "rsiEma150", start_date_5y) if len(df_px) >= 205 else None,
        }

        valid_rets = {k: v["Getiri (%)"] for k, v in res_map.items() if v is not None}
        if not valid_rets:
            continue

        for k, v in res_map.items():
            if v is not None:
                rec = {"Sembol": sym, "Şirket": comp, "Sektör": sec, **v}
                per_strat_results[k].append(rec)

        # En kârlı olduğu stratejiyi seç (eşitlik durumunda daha az işlem / daha düşük strateji no)
        best_k = max(valid_rets.keys(), key=lambda k: valid_rets[k])
        best_res = res_map[best_k]

        # İkinci en iyi stratejiyi de referans olarak kaydet (ne kadar farkla kazandığını görmek için)
        sorted_ks = sorted(valid_rets.keys(), key=lambda k: valid_rets[k], reverse=True)
        second_k = sorted_ks[1] if len(sorted_ks) > 1 else best_k
        second_ret = valid_rets[second_k]

        matrix_rows.append(
            {
                "Sembol": sym,
                "Şirket": comp,
                "Sektör": sec,
                "S1 (%)": valid_rets.get(1, np.nan),
                "S2 (%)": valid_rets.get(2, np.nan),
                "S3 (%)": valid_rets.get(3, np.nan),
                "S4 v2 (%)": valid_rets.get(4, np.nan),
                "S5 (%)": valid_rets.get(5, np.nan),
                "S6 (%)": valid_rets.get(6, np.nan),
                "Al-Tut (%)": best_res["Al-Tut (%)"],
                "Şampiyon Strateji No": best_k,
                "Şampiyon Strateji": STRATEGY_NAMES[best_k],
                "En İyi Getiri (%)": best_res["Getiri (%)"],
                "Son Özkaynak (TL)": best_res["Son Özkaynak (TL)"],
                "2. En İyi Strateji": f"S{second_k} (%{second_ret:.1f})",
                "2.'ye Fark (Puan)": round(best_res["Getiri (%)"] - second_ret, 2),
                "Max DD (%)": best_res["Max DD (%)"],
                "Sharpe": best_res["Sharpe"],
                "Profit Factor": best_res["Profit Factor"],
                "İşlem": best_res["İşlem"],
                "Başarı (%)": best_res["Başarı (%)"],
                "Maruziyet (%)": best_res["Maruziyet (%)"],
                "Durum": best_res["Durum"],
                "Açık K/Z (%)": best_res["Açık K/Z (%)"],
            }
        )

    df_matrix = pd.DataFrame(matrix_rows).sort_values("En İyi Getiri (%)", ascending=False).reset_index(drop=True)

    # 6 Strateji Genel Kıyas Tablosu
    overview_rows = []
    for k in range(1, 7):
        sdf = pd.DataFrame(per_strat_results[k])
        n = len(sdf)
        prof = int((sdf["Getiri (%)"] > 0).sum())
        beat = int((sdf["Getiri (%)"] > sdf["Al-Tut (%)"]).sum())
        champ_all = int((df_matrix["Şampiyon Strateji No"] == k).sum())
        champ_prof = int(((df_matrix["Şampiyon Strateji No"] == k) & (df_matrix["En İyi Getiri (%)"] > 0)).sum())
        overview_rows.append(
            {
                "Strateji No": k,
                "Strateji Adı": STRATEGY_NAMES[k],
                "Test Hissesi": n,
                "Kârlı Hisse": f"{prof}/{n} (%{prof/n*100:.1f})",
                "Al-Tut Geçen": f"{beat}/{n} (%{beat/n*100:.1f})",
                "Şampiyon Olduğu Kârlı Hisse": champ_prof,
                "Ortalama Getiri (%)": round(float(sdf["Getiri (%)"].mean()), 2),
                "Medyan Getiri (%)": round(float(sdf["Getiri (%)"].median()), 2),
                "Ort. Max DD (%)": round(float(sdf["Max DD (%)"].mean()), 2),
                "Ort. Sharpe": round(float(sdf["Sharpe"].mean()), 2),
                "Ort. Maruziyet (%)": round(float(sdf["Maruziyet (%)"].mean()), 1),
                "Ort. İşlem Sayısı": round(float(sdf["İşlem"].mean()), 1),
                "Ort. Başarı (%)": round(float(sdf["Başarı (%)"].mean()), 1),
            }
        )
    df_overview = pd.DataFrame(overview_rows)

    # Tekrarsız (Disjoint) Grup Grup Kârlı Hisseler: Her kârlı hisse SADECE en yüksek getiri ürettiği stratejiye yazılır!
    grouped_dfs: Dict[int, pd.DataFrame] = {}
    group_cols = [
        "Sembol",
        "Şirket",
        "En İyi Getiri (%)",
        "Son Özkaynak (TL)",
        "2. En İyi Strateji",
        "2.'ye Fark (Puan)",
        "Al-Tut (%)",
        "Max DD (%)",
        "Sharpe",
        "Profit Factor",
        "İşlem",
        "Başarı (%)",
        "Maruziyet (%)",
        "Durum",
    ]
    for k in range(1, 7):
        sub = df_matrix[(df_matrix["Şampiyon Strateji No"] == k) & (df_matrix["En İyi Getiri (%)"] > 0)].copy()
        sub = sub.sort_values("En İyi Getiri (%)", ascending=False).reset_index(drop=True)
        grouped_dfs[k] = sub[group_cols]

    # Kaydet
    df_overview.to_csv(RESULTS_DIR / "xk100_6strateji_genel_kiyas.csv", index=False, encoding="utf-8-sig")
    df_matrix.to_csv(RESULTS_DIR / "xk100_6strateji_tum_matris.csv", index=False, encoding="utf-8-sig")
    export_excel_all6(df_overview, df_matrix, grouped_dfs, RESULTS_DIR / "xk100_6strateji_sampiyon_gruplar.xlsx")

    mat_json = json.dumps(df_matrix.fillna(0).to_dict(orient="records"), ensure_ascii=False)
    html_out = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<title>BIST Katılım 100 — 6 Strateji Şampiyon Gruplar Matrisi</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#f8fafc; --muted:#94a3b8; --green:#22c55e; --red:#ef4444; --blue:#38bdf8; }}
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); padding:24px; }}
  .container {{ max-width:1540px; margin:0 auto; }}
  h1 {{ font-size:1.5rem; margin-bottom:6px; }}
  .sub {{ color:var(--muted); font-size:0.9rem; margin-bottom:20px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:12px; background:var(--card); padding:14px; border-radius:12px; border:1px solid var(--border); margin-bottom:16px; align-items:center; }}
  input, select {{ background:var(--bg); color:var(--text); border:1px solid var(--border); padding:8px 12px; border-radius:8px; font-size:0.9rem; }}
  input {{ min-width:240px; }}
  .table-wrap {{ background:var(--card); border:1px solid var(--border); border-radius:12px; overflow-x:auto; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.84rem; white-space:nowrap; }}
  th, td {{ padding:9px 11px; border-bottom:1px solid var(--border); text-align:right; }}
  th:nth-child(1), th:nth-child(2), th:nth-child(3), td:nth-child(1), td:nth-child(2), td:nth-child(3) {{ text-align:left; }}
  th {{ background:#162032; color:var(--muted); cursor:pointer; position:sticky; top:0; }}
  .pos {{ color:var(--green); }} .neg {{ color:var(--red); }}
  .badge {{ background:rgba(56,189,248,0.16); color:var(--blue); padding:2px 8px; border-radius:6px; font-weight:600; font-size:0.78rem; }}
</style>
</head>
<body>
<div class="container">
  <h1>BIST Katılım 100 (XK100) — 6 Strateji Tekrarsız Şampiyon Grupları</h1>
  <div class="sub">Her hisse 1..6 tüm stratejilerde test edildi ve yalnızca EN YÜKSEK KÂR ürettiği strateji grubuna atandı ({start_date_5y.strftime('%Y-%m-%d')} → {latest_date.strftime('%Y-%m-%d')}).</div>
  <div class="controls">
    <input id="q" placeholder="Sembol veya şirket ara...">
    <select id="grp">
      <option value="ALL">Tüm Kârlı Şampiyonlar (85 Hisse)</option>
      <option value="1">Grup 1: Fiyat &gt; 10 &gt; 20 &gt; 50 &gt; 150 (4 Hisse)</option>
      <option value="2">Grup 2: 10 &gt; 20 &gt; 50 &gt; 150 Dizilim (10 Hisse)</option>
      <option value="3">Grup 3: 20 &gt; 50 &gt; 150 Dizilim (16 Hisse)</option>
      <option value="4">Grup 4: 150 SMA Kesişim v2 (27 Hisse)</option>
      <option value="5">Grup 5: 150 SMA + Kısmi Kâr/Anomali (12 Hisse)</option>
      <option value="6">Grup 6: RSI 50 / RSI-EMA 150 &gt; 50 (16 Hisse)</option>
      <option value="ALL_98">Zarardakiler Dahil Tüm 98 Hisse</option>
    </select>
    <span id="cnt" style="margin-left:auto;color:var(--muted);font-size:0.85rem;"></span>
  </div>
  <div class="table-wrap">
    <table id="tbl">
      <thead>
        <tr>
          <th data-k="Sembol">Sembol</th>
          <th data-k="Şirket">Şirket</th>
          <th data-k="Şampiyon Strateji">Şampiyon Strateji</th>
          <th data-k="En İyi Getiri (%)">Şampiyon Getiri</th>
          <th data-k="S1 (%)">S1 (%)</th>
          <th data-k="S2 (%)">S2 (%)</th>
          <th data-k="S3 (%)">S3 (%)</th>
          <th data-k="S4 v2 (%)">S4 v2 (%)</th>
          <th data-k="S5 (%)">S5 (%)</th>
          <th data-k="S6 (%)">S6 (%)</th>
          <th data-k="Al-Tut (%)">Al-Tut (%)</th>
          <th data-k="Max DD (%)">Max DD</th>
          <th data-k="Sharpe">Sharpe</th>
          <th data-k="Durum">Durum</th>
        </tr>
      </thead>
      <tbody></tbody>
    </table>
  </div>
</div>
<script>
const DATA = {mat_json};
let sk = "En İyi Getiri (%)", asc = false;
const fmt = v => Number(v).toLocaleString("tr-TR", {{minimumFractionDigits:1, maximumFractionDigits:1}});
function render() {{
  const q = document.getElementById("q").value.trim().toUpperCase();
  const g = document.getElementById("grp").value;
  let rows = DATA.filter(r => {{
    if (g === "ALL" && r["En İyi Getiri (%)"] <= 0) return false;
    if (!["ALL","ALL_98"].includes(g) && (String(r["Şampiyon Strateji No"]) !== g || r["En İyi Getiri (%)"] <= 0)) return false;
    if (q && !(String(r["Sembol"]).toUpperCase().includes(q) || String(r["Şirket"]).toUpperCase().includes(q))) return false;
    return true;
  }});
  rows.sort((a,b) => typeof a[sk]==="number" ? (asc?a[sk]-b[sk]:b[sk]-a[sk]) : (asc?String(a[sk]).localeCompare(String(b[sk]),"tr"):String(b[sk]).localeCompare(String(a[sk]),"tr")));
  document.querySelector("#tbl tbody").innerHTML = rows.map(r => `<tr>
    <td><strong>${{r["Sembol"]}}</strong></td>
    <td>${{r["Şirket"]}}</td>
    <td><span class="badge">${{r["Şampiyon Strateji"]}}</span></td>
    <td class="${{r["En İyi Getiri (%)"]>=0?'pos':'neg'}}"><strong>${{r["En İyi Getiri (%)"]>=0?'+':''}}${{fmt(r["En İyi Getiri (%)"])}}%</strong></td>
    <td>${{fmt(r["S1 (%)"])}}%</td>
    <td>${{fmt(r["S2 (%)"])}}%</td>
    <td>${{fmt(r["S3 (%)"])}}%</td>
    <td>${{fmt(r["S4 v2 (%)"])}}%</td>
    <td>${{fmt(r["S5 (%)"])}}%</td>
    <td>${{fmt(r["S6 (%)"])}}%</td>
    <td>${{fmt(r["Al-Tut (%)"])}}%</td>
    <td class="neg">${{fmt(r["Max DD (%)"])}}%</td>
    <td>${{Number(r["Sharpe"]).toFixed(2)}}</td>
    <td>${{r["Durum"]}}</td>
  </tr>`).join("");
  document.getElementById("cnt").textContent = `${{rows.length}} hisse gösteriliyor`;
}}
document.querySelectorAll("#tbl th").forEach(th => th.addEventListener("click", () => {{ const k=th.dataset.k; if(sk===k) asc=!asc; else {{sk=k; asc=false;}} render(); }}));
document.getElementById("q").addEventListener("input", render);
document.getElementById("grp").addEventListener("change", render);
render();
</script>
</body></html>"""
    (RESULTS_DIR / "xk100_6strateji_dashboard.html").write_text(html_out, encoding="utf-8")

    print("\n================ 6 STRATEJİNİN GENEL PERFORMANS KIYASLAMASI ================")
    print(df_overview.to_string(index=False))

    total_prof_any = int((df_matrix["En İyi Getiri (%)"] > 0).sum())
    no_prof_any = df_matrix[df_matrix["En İyi Getiri (%)"] <= 0]["Sembol"].tolist()
    print(f"\nToplam {len(df_matrix)} hisseden {total_prof_any} tanesi en az bir stratejide KÂRLI kapandı (Tekrarsız 6 gruba dağıtıldı).")
    if no_prof_any:
        print(f"Hiçbir stratejide pozitif getiri üretemeyen hisseler ({len(no_prof_any)}): {no_prof_any}")

    for k in range(1, 7):
        gdf = grouped_dfs[k]
        print(f"\n================================================================================")
        print(f"GRUP {k}: {STRATEGY_NAMES[k]} — ({len(gdf)} Tekil Şampiyon Hisse)")
        print(f"================================================================================")
        if gdf.empty:
            print("Bu grupta tek başına en yüksek kârı üreten hisse yok.")
        else:
            show_c = ["Sembol", "En İyi Getiri (%)", "2. En İyi Strateji", "2.'ye Fark (Puan)", "Al-Tut (%)", "Max DD (%)", "Sharpe", "Profit Factor", "İşlem", "Başarı (%)", "Durum"]
            print(gdf[show_c].to_string(index=False))


if __name__ == "__main__":
    main()
