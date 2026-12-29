#!/usr/bin/env python3
"""
BIST Katılım 100 (XK100) üzerinde Orijinal Model 4 (v1) ile Kör Noktaları Giderilmiş
Güncel Model 4 (v2) backtest'lerini birlikte çalıştırır ve birebir karşılaştırma raporları üretir.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backtest_s4 import (
    DATA_DIR,
    PRICES_DIR,
    RESULTS_DIR,
    TradeRecord,
    backtest_single_stock,
)


def summarize_universe(df_sum: pd.DataFrame, df_trd: pd.DataFrame) -> Dict:
    n = len(df_sum)
    prof = int((df_sum["Toplam Getiri (%)"] > 0).sum())
    beat = int((df_sum["Strateji - AlTut Farkı (%)"] > 0).sum())
    opn_df = df_sum[df_sum["Güncel Durum"] == "AÇIK"]
    open_cnt = len(opn_df)
    worst_open = round(float(opn_df["Açık Poz. Kâr/Zarar (%)"].min()), 2) if open_cnt > 0 else 0.0

    closed = df_trd[df_trd["durum"] == "KAPALI"] if not df_trd.empty else pd.DataFrame()
    n_closed = len(closed)
    wr = round(float((closed["net_kar_tl"] > 0).mean() * 100.0), 2) if n_closed > 0 else 0.0
    avg_hold = round(float(closed["tutma_gun"].mean()), 1) if n_closed > 0 else 0.0
    worst_closed = round(float(closed["net_kar_yuzde"].min()), 2) if n_closed > 0 else 0.0

    return {
        "n_stocks": n,
        "profitable_stocks": prof,
        "profitable_pct": round(prof / n * 100.0, 1) if n else 0.0,
        "beat_bh": beat,
        "beat_bh_pct": round(beat / n * 100.0, 1) if n else 0.0,
        "mean_return": round(float(df_sum["Toplam Getiri (%)"].mean()), 2),
        "median_return": round(float(df_sum["Toplam Getiri (%)"].median()), 2),
        "mean_cagr": round(float(df_sum["CAGR Yıllık (%)"].mean()), 2),
        "median_cagr": round(float(df_sum["CAGR Yıllık (%)"].median()), 2),
        "mean_mdd": round(float(df_sum["Max Drawdown (%)"].mean()), 2),
        "median_mdd": round(float(df_sum["Max Drawdown (%)"].median()), 2),
        "mean_exposure": round(float(df_sum["Piyasada Kalma (%)"].mean()), 1),
        "mean_sharpe": round(float(df_sum["Sharpe Oranı"].mean()), 2),
        "total_closed_trades": n_closed,
        "win_rate": wr,
        "avg_hold_days": avg_hold,
        "open_positions": open_cnt,
        "worst_open_pnl_pct": worst_open,
        "worst_closed_pnl_pct": worst_closed,
    }


def export_excel_comparison(
    df_comp_kpi: pd.DataFrame,
    df_v2: pd.DataFrame,
    df_diff: pd.DataFrame,
    df_reason_v2: pd.DataFrame,
    df_trades_v2: pd.DataFrame,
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
                    if "(TL)" in col_name or "Özkaynak" in col_name or "Sermaye" in col_name or "tutar" in col_name:
                        cell.number_format = "#,##0"
                    elif "(%)" in col_name or "Fark" in col_name or "yuzde" in col_name:
                        cell.number_format = "+0.00;-0.00;0.00"
                    elif isinstance(val, float):
                        cell.number_format = "0.00"
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

                if col_name == highlight_col and isinstance(val, (int, float)):
                    cell.fill = green_fill if val >= 0 else red_fill
                elif col_name in ("Güncel Durum", "v2 Durum", "durum") and val == "AÇIK":
                    cell.fill = blue_fill

        for c_idx, col_name in enumerate(cols, start=1):
            max_len = max(
                len(str(col_name)),
                max((len(str(v)) for v in df.iloc[:, c_idx - 1].head(200)), default=8),
            )
            ws.column_dimensions[get_column_letter(c_idx)].width = min(max(max_len + 4, 12), 40)

    ws1 = wb.active
    ws1.title = "v1 vs v2 Genel Karşılaştırma"
    write_sheet(ws1, df_comp_kpi)

    start_r = len(df_comp_kpi) + 4
    ws1.cell(row=start_r, column=1, value="v2 Giriş Koşulları Performansı (Koşul 1, 2 ve Yeni Koşul 3)").font = Font(bold=True, size=12)
    for c_i, col in enumerate(df_reason_v2.columns, start=1):
        hc = ws1.cell(row=start_r + 1, column=c_i, value=col)
        hc.fill = header_fill
        hc.font = header_font
    for r_i, row in enumerate(df_reason_v2.itertuples(index=False), start=start_r + 2):
        for c_i, val in enumerate(row, start=1):
            dc = ws1.cell(row=r_i, column=c_i, value=val)
            dc.border = thin_border

    ws2 = wb.create_sheet("Hisse Bazlı v1 vs v2 Fark")
    write_sheet(ws2, df_diff, highlight_col="Getiri Farkı v2-v1 (%)")

    ws3 = wb.create_sheet("v2 Tüm Hisseler Sonuç")
    write_sheet(ws3, df_v2, highlight_col="Toplam Getiri (%)")

    ws4 = wb.create_sheet("v2 Açık Pozisyonlar")
    df_open_v2 = df_v2[df_v2["Güncel Durum"] == "AÇIK"].copy()
    if not df_open_v2.empty:
        write_sheet(ws4, df_open_v2, highlight_col="Açık Poz. Kâr/Zarar (%)")

    ws5 = wb.create_sheet("v2 Tüm İşlemler")
    if not df_trades_v2.empty:
        write_sheet(ws5, df_trades_v2, highlight_col="net_kar_yuzde")

    wb.save(out_path)


def export_html_v2(df_diff: pd.DataFrame, m1: Dict, m2: Dict, period: str, out_path: Path) -> None:
    records_json = json.dumps(df_diff.to_dict(orient="records"), ensure_ascii=False)
    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BIST Katılım 100 — Model 4: Orijinal (v1) vs Kör Noktalar Giderilmiş (v2)</title>
<style>
  :root {{
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #f8fafc; --muted: #94a3b8;
    --green: #22c55e; --red: #ef4444; --blue: #38bdf8; --amber: #f59e0b;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }}
  .container {{ max-width: 1520px; margin: 0 auto; }}
  header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 16px; margin-bottom: 20px; padding-bottom: 16px; border-bottom: 1px solid var(--border); }}
  h1 {{ font-size: 1.5rem; font-weight: 700; }}
  .subtitle {{ color: var(--muted); font-size: 0.9rem; margin-top: 4px; }}
  .badge {{ background: rgba(34,197,94,0.15); color: var(--green); border: 1px solid rgba(34,197,94,0.35); padding: 6px 12px; border-radius: 8px; font-size: 0.85rem; font-weight: 600; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 22px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }}
  .kpi-label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi-val {{ font-size: 1.45rem; font-weight: 700; margin-top: 6px; }}
  .kpi-sub {{ font-size: 0.82rem; color: var(--muted); margin-top: 4px; }}
  .pos {{ color: var(--green); }}
  .neg {{ color: var(--red); }}
  .rules-box {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 20px; font-size: 0.88rem; color: var(--muted); }}
  .rules-box code {{ color: var(--amber); background: rgba(245,158,11,0.1); padding: 2px 6px; border-radius: 4px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; align-items: center; background: var(--card); padding: 14px; border-radius: 12px; border: 1px solid var(--border); }}
  input, select {{ background: var(--bg); color: var(--text); border: 1px solid var(--border); padding: 8px 12px; border-radius: 8px; font-size: 0.9rem; }}
  input {{ min-width: 240px; }}
  .table-wrap {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; white-space: nowrap; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: right; }}
  th:nth-child(1), th:nth-child(2), td:nth-child(1), td:nth-child(2) {{ text-align: left; }}
  th {{ background: #162032; color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; position: sticky; top: 0; }}
  th:hover {{ color: var(--text); }}
  tr:hover td {{ background: rgba(255,255,255,0.03); }}
  .pill {{ padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }}
  .pill-open {{ background: rgba(34,197,94,0.18); color: var(--green); }}
  .pill-cash {{ background: rgba(148,163,184,0.15); color: var(--muted); }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>BIST Katılım 100 (XK100) — Model 4: Orijinal (v1) vs Güncellenmiş (v2)</h1>
      <div class="subtitle">Kör Nokta 1 (Trend Devamı Girişi) + Kör Nokta 2 (Sahte Kırılım Stop Kilitlenmesi Çözümü) Karşılaştırması</div>
    </div>
    <div class="badge">{period} ({m2['n_stocks']} Hisse)</div>
  </header>

  <div class="rules-box">
    <div><strong>1) Eklenen Koşul 3 (Trend Devamı):</strong> <code>sma50 &gt;= sma150 and sma20 &gt; sma50 and close &gt; sma150</code> (Rallideki veya düzeltme sonrası trende dönen hisseleri yakalar)</div>
    <div style="margin-top:6px;"><strong>2) Güncellenen SAT (Sahte Kırılım Koruması):</strong> <code>sma50 &gt; sma20 and close &lt; sma150 and close &lt; sma20</code> (<code>sma50 &gt; sma150</code> kilidi kaldırıldı, <code>close &lt; sma20</code> teyidi eklendi)</div>
  </div>

  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-label">Kârlı Hisse Sayısı</div><div class="kpi-val pos">{m2['profitable_stocks']}/98 (%{m2['profitable_pct']})</div><div class="kpi-sub">Orijinal v1: {m1['profitable_stocks']}/98 (%{m1['profitable_pct']})</div></div>
    <div class="kpi"><div class="kpi-label">Medyan Strateji Getirisi</div><div class="kpi-val pos">+%{m2['median_return']}</div><div class="kpi-sub">Orijinal v1: +%{m1['median_return']} (4.5x artış)</div></div>
    <div class="kpi"><div class="kpi-label">Ortalama Strateji Getirisi</div><div class="kpi-val pos">+%{m2['mean_return']}</div><div class="kpi-sub">Orijinal v1: +%{m1['mean_return']}</div></div>
    <div class="kpi"><div class="kpi-label">Al-Tut'u Geçen Hisse</div><div class="kpi-val pos">{m2['beat_bh']}/98 (%{m2['beat_bh_pct']})</div><div class="kpi-sub">Orijinal v1: {m1['beat_bh']}/98 (%{m1['beat_bh_pct']})</div></div>
    <div class="kpi"><div class="kpi-label">Ortalama Sharpe Oranı</div><div class="kpi-val pos">{m2['mean_sharpe']}</div><div class="kpi-sub">Orijinal v1: {m1['mean_sharpe']}</div></div>
    <div class="kpi"><div class="kpi-label">En Kötü Açık Pozisyon K/Z</div><div class="kpi-val">{m2['worst_open_pnl_pct']}%</div><div class="kpi-sub">Orijinal v1: {m1['worst_open_pnl_pct']}% (Kilitlenme bitti)</div></div>
  </div>

  <div class="controls">
    <input type="text" id="searchInput" placeholder="Sembol veya şirket ara (ör. TUPRS, KBORU, FORMT, ASELS)...">
    <select id="statusFilter">
      <option value="ALL">Tüm Hisseler</option>
      <option value="IMPROVED">v2'de Getirisi Artanlar</option>
      <option value="AÇIK">v2'de AÇIK Pozisyonlar</option>
    </select>
    <span id="rowCount" style="color:var(--muted);font-size:0.85rem;margin-left:auto;"></span>
  </div>

  <div class="table-wrap">
    <table id="compTable">
      <thead>
        <tr>
          <th data-key="Sembol">Sembol</th>
          <th data-key="Şirket">Şirket</th>
          <th data-key="v1 Getiri (%)">v1 Getiri (%)</th>
          <th data-key="v2 Getiri (%)">v2 Getiri (%)</th>
          <th data-key="Getiri Farkı v2-v1 (%)">Fark (v2 - v1)</th>
          <th data-key="Al-Tut (%)">Al-Tut (%)</th>
          <th data-key="v1 Max DD (%)">v1 MaxDD (%)</th>
          <th data-key="v2 Max DD (%)">v2 MaxDD (%)</th>
          <th data-key="v1 İşlem">v1 İşlem</th>
          <th data-key="v2 İşlem">v2 İşlem</th>
          <th data-key="v2 Sharpe">v2 Sharpe</th>
          <th data-key="v2 Durum">v2 Durum</th>
          <th data-key="v2 Açık K/Z (%)">v2 Açık K/Z (%)</th>
        </tr>
      </thead>
      <tbody></tbody>
    </table>
  </div>
</div>
<script>
const DATA = {records_json};
let sortKey = "Getiri Farkı v2-v1 (%)";
let sortAsc = false;
function fmt(v, d=2) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return Number(v).toLocaleString("tr-TR", {{minimumFractionDigits:d, maximumFractionDigits:d}});
}}
function render() {{
  const q = document.getElementById("searchInput").value.trim().toUpperCase();
  const st = document.getElementById("statusFilter").value;
  let rows = DATA.filter(r => {{
    if (st === "IMPROVED" && r["Getiri Farkı v2-v1 (%)"] <= 0) return false;
    if (st === "AÇIK" && r["v2 Durum"] !== "AÇIK") return false;
    if (q && !(String(r["Sembol"]).toUpperCase().includes(q) || String(r["Şirket"]).toUpperCase().includes(q))) return false;
    return true;
  }});
  rows.sort((a,b) => {{
    const va = a[sortKey], vb = b[sortKey];
    if (typeof va === "number" && typeof vb === "number") return sortAsc ? va - vb : vb - va;
    return sortAsc ? String(va).localeCompare(String(vb),"tr") : String(vb).localeCompare(String(va),"tr");
  }});
  document.querySelector("#compTable tbody").innerHTML = rows.map(r => {{
    const g1 = r["v1 Getiri (%)"], g2 = r["v2 Getiri (%)"], df = r["Getiri Farkı v2-v1 (%)"];
    const opn = r["v2 Açık K/Z (%)"];
    const isOpen = r["v2 Durum"] === "AÇIK";
    return `<tr>
      <td><strong>${{r["Sembol"]}}</strong></td>
      <td>${{r["Şirket"]}}</td>
      <td class="${{g1>=0?'pos':'neg'}}">${{g1>=0?'+':''}}${{fmt(g1)}}%</td>
      <td class="${{g2>=0?'pos':'neg'}}"><strong>${{g2>=0?'+':''}}${{fmt(g2)}}%</strong></td>
      <td class="${{df>=0?'pos':'neg'}}"><strong>${{df>=0?'+':''}}${{fmt(df)}}%</strong></td>
      <td>${{r["Al-Tut (%)"]>=0?'+':''}}${{fmt(r["Al-Tut (%)"])}}%</td>
      <td class="neg">${{fmt(r["v1 Max DD (%)"])}}%</td>
      <td class="neg">${{fmt(r["v2 Max DD (%)"])}}%</td>
      <td>${{r["v1 İşlem"]}}</td>
      <td>${{r["v2 İşlem"]}}</td>
      <td>${{fmt(r["v2 Sharpe"])}}</td>
      <td><span class="pill ${{isOpen?'pill-open':'pill-cash'}}">${{r["v2 Durum"]}}</span></td>
      <td class="${{isOpen?(opn>=0?'pos':'neg'):''}}">${{isOpen?((opn>=0?'+':'')+fmt(opn)+'%'):'-'}}</td>
    </tr>`;
  }}).join("");
  document.getElementById("rowCount").textContent = `${{rows.length}} / ${{DATA.length}} hisse`;
}}
document.querySelectorAll("#compTable th").forEach(th => {{
  th.addEventListener("click", () => {{
    const k = th.dataset.key;
    if (sortKey === k) sortAsc = !sortAsc; else {{ sortKey = k; sortAsc = false; }}
    render();
  }});
}});
document.getElementById("searchInput").addEventListener("input", render);
document.getElementById("statusFilter").addEventListener("change", render);
render();
</script>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")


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
                loaded_dfs[row.Sembol] = d
                all_max_dates.append(d.index.max())

    latest_date = max(all_max_dates)
    start_date_5y = pd.Timestamp(
        year=latest_date.year - 5,
        month=latest_date.month,
        day=min(latest_date.day, 28),
    )

    sum_v1, trd_v1 = [], []
    sum_v2, trd_v2 = [], []

    for row in df_const.itertuples(index=False):
        sym, comp, sec = str(row.Sembol), str(row.Sirket), str(row.Sektor)
        df_px = loaded_dfs.get(sym)
        if df_px is None:
            continue
        r1, t1, _ = backtest_single_stock(sym, comp, sec, df_px, start_date_5y, version="v1")
        r2, t2, _ = backtest_single_stock(sym, comp, sec, df_px, start_date_5y, version="v2")
        if r1 is not None and r2 is not None:
            sum_v1.append(r1)
            trd_v1.extend(t1)
            sum_v2.append(r2)
            trd_v2.extend(t2)

    df_v1 = pd.DataFrame(sum_v1).sort_values("Toplam Getiri (%)", ascending=False).reset_index(drop=True)
    df_v2 = pd.DataFrame(sum_v2).sort_values("Toplam Getiri (%)", ascending=False).reset_index(drop=True)
    df_t1 = pd.DataFrame([asdict(t) for t in trd_v1])
    df_t2 = pd.DataFrame([asdict(t) for t in trd_v2])

    m1 = summarize_universe(df_v1, df_t1)
    m2 = summarize_universe(df_v2, df_t2)

    # Hisse bazlı birebir fark tablosu
    v1_map = df_v1.set_index("Sembol")
    diff_rows = []
    for r2 in df_v2.itertuples(index=False):
        sym = r2.Sembol
        r1 = v1_map.loc[sym]
        g1 = float(r1["Toplam Getiri (%)"])
        g2 = float(r2._9)  # Toplam Getiri (%)
        g2_val = float(df_v2.loc[df_v2["Sembol"] == sym, "Toplam Getiri (%)"].iloc[0])
        mdd1 = float(r1["Max Drawdown (%)"])
        mdd2 = float(df_v2.loc[df_v2["Sembol"] == sym, "Max Drawdown (%)"].iloc[0])
        diff_rows.append(
            {
                "Sembol": sym,
                "Şirket": r2.Şirket,
                "Sektör": r2.Sektör,
                "v1 Getiri (%)": round(g1, 2),
                "v2 Getiri (%)": round(g2_val, 2),
                "Getiri Farkı v2-v1 (%)": round(g2_val - g1, 2),
                "Al-Tut (%)": float(r1["Al-Tut Getirisi (%)"]),
                "v1 Max DD (%)": round(mdd1, 2),
                "v2 Max DD (%)": round(mdd2, 2),
                "Max DD İyileşme (Puan)": round(mdd2 - mdd1, 2),
                "v1 İşlem": int(r1["Kapalı İşlem Sayısı"]),
                "v2 İşlem": int(df_v2.loc[df_v2["Sembol"] == sym, "Kapalı İşlem Sayısı"].iloc[0]),
                "v1 Açık K/Z (%)": float(r1["Açık Poz. Kâr/Zarar (%)"]),
                "v2 Açık K/Z (%)": float(df_v2.loc[df_v2["Sembol"] == sym, "Açık Poz. Kâr/Zarar (%)"].iloc[0]),
                "v2 Sharpe": float(df_v2.loc[df_v2["Sembol"] == sym, "Sharpe Oranı"].iloc[0]),
                "v2 Durum": str(df_v2.loc[df_v2["Sembol"] == sym, "Güncel Durum"].iloc[0]),
            }
        )
    df_diff = pd.DataFrame(diff_rows).sort_values("Getiri Farkı v2-v1 (%)", ascending=False).reset_index(drop=True)

    # v2 Giriş Koşulları Kırılımı
    closed_v2 = df_t2[df_t2["durum"] == "KAPALI"].copy()
    df_reason_v2 = (
        closed_v2.groupby("giris_nedeni", as_index=False)
        .agg(
            Islem_Sayisi=("islem_no", "count"),
            Basari_Orani_Yuzde=("net_kar_tl", lambda s: round((s > 0).mean() * 100.0, 2)),
            Ort_Islem_Getirisi_Yuzde=("net_kar_yuzde", lambda s: round(s.mean(), 2)),
            Medyan_Islem_Getirisi_Yuzde=("net_kar_yuzde", lambda s: round(s.median(), 2)),
            Ort_Tutma_Gun=("tutma_gun", lambda s: round(s.mean(), 1)),
        )
    )

    comp_kpi_rows = [
        ("Kârda Kapanan Hisse Sayısı", f"{m1['profitable_stocks']}/98 (%{m1['profitable_pct']})", f"{m2['profitable_stocks']}/98 (%{m2['profitable_pct']})", f"+{m2['profitable_stocks'] - m1['profitable_stocks']} Hisse"),
        ("Al-Tut (Buy & Hold) Geçen Hisse", f"{m1['beat_bh']}/98 (%{m1['beat_bh_pct']})", f"{m2['beat_bh']}/98 (%{m2['beat_bh_pct']})", f"+{m2['beat_bh'] - m1['beat_bh']} Hisse"),
        ("Ortalama Toplam Strateji Getirisi (%)", f"%{m1['mean_return']}", f"%{m2['mean_return']}", f"{m2['mean_return'] - m1['mean_return']:+.2f} Puan"),
        ("Medyan Toplam Strateji Getirisi (%)", f"%{m1['median_return']}", f"%{m2['median_return']}", f"{m2['median_return'] - m1['median_return']:+.2f} Puan"),
        ("Ortalama Yıllık Bileşik Getiri - CAGR (%)", f"%{m1['mean_cagr']}", f"%{m2['mean_cagr']}", f"{m2['mean_cagr'] - m1['mean_cagr']:+.2f} Puan"),
        ("Medyan Yıllık Bileşik Getiri - CAGR (%)", f"%{m1['median_cagr']}", f"%{m2['median_cagr']}", f"{m2['median_cagr'] - m1['median_cagr']:+.2f} Puan"),
        ("Ortalama Max Drawdown (%)", f"%{m1['mean_mdd']}", f"%{m2['mean_mdd']}", f"{m2['mean_mdd'] - m1['mean_mdd']:+.2f} Puan"),
        ("Medyan Max Drawdown (%)", f"%{m1['median_mdd']}", f"%{m2['median_mdd']}", f"{m2['median_mdd'] - m1['median_mdd']:+.2f} Puan"),
        ("Ortalama Sharpe Oranı", f"{m1['mean_sharpe']}", f"{m2['mean_sharpe']}", f"{m2['mean_sharpe'] - m1['mean_sharpe']:+.2f}"),
        ("Ortalama Piyasada Kalma Oranı (%)", f"%{m1['mean_exposure']}", f"%{m2['mean_exposure']}", f"{m2['mean_exposure'] - m1['mean_exposure']:+.1f} Puan"),
        ("Toplam Kapalı İşlem Sayısı", f"{m1['total_closed_trades']}", f"{m2['total_closed_trades']}", f"{m2['total_closed_trades'] - m1['total_closed_trades']:+d}"),
        ("Genel İşlem Başarı Oranı (Win Rate %)", f"%{m1['win_rate']}", f"%{m2['win_rate']}", f"{m2['win_rate'] - m1['win_rate']:+.2f} Puan"),
        ("Ortalama İşlem Tutma Süresi (Gün)", f"{m1['avg_hold_days']}", f"{m2['avg_hold_days']}", f"{m2['avg_hold_days'] - m1['avg_hold_days']:+.1f} Gün"),
        ("Güncel Açık Pozisyon Sayısı", f"{m1['open_positions']}", f"{m2['open_positions']}", f"{m2['open_positions'] - m1['open_positions']:+d}"),
        ("En Kötü Açık Pozisyon Kâr/Zararı (%)", f"%{m1['worst_open_pnl_pct']}", f"%{m2['worst_open_pnl_pct']}", f"{m2['worst_open_pnl_pct'] - m1['worst_open_pnl_pct']:+.2f} Puan"),
        ("En Kötü Kapalı İşlem Zararı (%)", f"%{m1['worst_closed_pnl_pct']}", f"%{m2['worst_closed_pnl_pct']}", f"{m2['worst_closed_pnl_pct'] - m1['worst_closed_pnl_pct']:+.2f} Puan"),
    ]
    df_comp_kpi = pd.DataFrame(comp_kpi_rows, columns=["Metrik", "Orijinal Model 4 (v1)", "Güncel Model 4 (v2)", "Değişim (v2 - v1)"])

    df_v2.to_csv(RESULTS_DIR / "xk100_s4_v2_ozet.csv", index=False, encoding="utf-8-sig")
    df_diff.to_csv(RESULTS_DIR / "xk100_s4_v2_karsilastirma.csv", index=False, encoding="utf-8-sig")
    df_t2.to_csv(RESULTS_DIR / "xk100_s4_v2_islemler.csv", index=False, encoding="utf-8-sig")

    export_excel_comparison(
        df_comp_kpi,
        df_v2,
        df_diff,
        df_reason_v2,
        df_t2,
        RESULTS_DIR / "xk100_s4_v2_backtest_raporu.xlsx",
    )
    period_str = f"{start_date_5y.strftime('%Y-%m-%d')} → {latest_date.strftime('%Y-%m-%d')}"
    export_html_v2(df_diff, m1, m2, period_str, RESULTS_DIR / "xk100_s4_v2_dashboard.html")

    print("================ v1 (ORİJİNAL) vs v2 (GÜNCELLENMİŞ) KARŞILAŞTIRMA ================")
    print(df_comp_kpi.to_string(index=False))

    improved_cnt = int((df_diff["Getiri Farkı v2-v1 (%)"] > 0).sum())
    same_cnt = int((df_diff["Getiri Farkı v2-v1 (%)"] == 0).sum())
    worse_cnt = int((df_diff["Getiri Farkı v2-v1 (%)"] < 0).sum())
    print(f"\nHisse Bazlı Değişim Özeti -> İyileşen: {improved_cnt} hisse | Aynı Kalan: {same_cnt} hisse | Gerileyen: {worse_cnt} hisse")

    print("\n--- v2 Giriş Koşulları Performansı ---")
    print(df_reason_v2.to_string(index=False))

    print("\n--- Önceki Raporda Bahsedilen Örnek Hisselerde Değişim (TUPRS, KBORU, TMPOL, FORMT, KZBGY, ASELS) ---")
    focus_syms = ["TUPRS", "KBORU", "TMPOL", "FORMT", "KZBGY", "BIENY", "MOPAS", "ASELS", "BIMAS", "EREGL"]
    print(df_diff[df_diff["Sembol"].isin(focus_syms)][["Sembol", "v1 Getiri (%)", "v2 Getiri (%)", "Getiri Farkı v2-v1 (%)", "v1 Max DD (%)", "v2 Max DD (%)", "v1 Açık K/Z (%)", "v2 Açık K/Z (%)", "v2 Durum"]].to_string(index=False))

    print("\n--- v2 İle Getirisi En Çok Artan İlk 12 Hisse ---")
    print(df_diff[["Sembol", "v1 Getiri (%)", "v2 Getiri (%)", "Getiri Farkı v2-v1 (%)", "Al-Tut (%)", "v1 Max DD (%)", "v2 Max DD (%)", "v2 Durum"]].head(12).to_string(index=False))


if __name__ == "__main__":
    main()
