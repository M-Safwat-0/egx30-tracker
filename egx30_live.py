# egx30_live.py
"""
EGX30 Live-ish Tracker
- Scrapes EGX official EGX30 table (public page)
- Auto-refresh every 5 seconds (browser meta refresh)
- Stores recent ticks in st.session_state to draw intraday sparklines
- Use responsibly (rate-limit ~5s). If EGX blocks, switch to licensed feed.
"""

import time
from datetime import datetime
from collections import deque

import requests
from bs4 import BeautifulSoup
import pandas as pd
import altair as alt
import streamlit as st

# -----------------------
# Config
# -----------------------
REFRESH_SECONDS = 5            # تحديث كل 5 ثواني
MAX_POINTS_PER_SYMBOL = 200    # أقصى نقاط تاريخية نحفظها لكل سهم (تقليل استهلاك الذاكرة)
EGX30_PAGE = "https://www.egx.com.eg/ar/indices/egx30.aspx"  # صفحة EGX30 (العربية) - يمكن تعديلها إن لزم

# User-Agent لبروتوكول مهذب
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; EGX30-Tracker/1.0; +https://github.com/yourname)"
}

st.set_page_config(page_title="EGX30 Live Tracker", layout="wide")
st.title("📊 EGX30 — Live-ish Tracker")
st.markdown(f"**المصدر:** موقع البورصة المصرية (EGX). تحديث كل {REFRESH_SECONDS} ثانية. احترم شروط الاستخدام.")

# meta refresh to auto-reload the page every REFRESH_SECONDS (works on Streamlit Cloud / mobile)
st.markdown(f"""<meta http-equiv="refresh" content="{REFRESH_SECONDS}">""", unsafe_allow_html=True)

# -----------------------
# Helper: fetch EGX30 table
# -----------------------
@st.cache_data(ttl=10, show_spinner=False)
def fetch_egx30_table():
    """
    يحاول جلب جدول EGX30 من صفحة EGX. يعيد DataFrame بالأعمدة الأساسية:
    ['symbol', 'last_price', 'change', 'pct_change', 'volume', 'time']
    """
    try:
        resp = requests.get(EGX30_PAGE, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        # محاولة إيجاد الجدول (نسخ قبول لعدة نسخ HTML)
        # نبحث عن جدول يحتوي كلمات "EGX30" أو نأخذ أول جدول كبير
        table = None

        # 1) حاول العثور على جدول مؤشر EGX30 بواسطة id/class
        table = soup.find("table", {"id": lambda x: x and "table" in x.lower()})
        if not table:
            # 2) بحث عام عن أي جدول كبير
            tables = soup.find_all("table")
            if tables:
                # اختر أول جدول يحتوي عدد أعمدة معقول (>3)
                for t in tables:
                    headers = [th.get_text(strip=True) for th in t.find_all("th")]
                    if len(headers) >= 4:
                        table = t
                        break
        if not table:
            st.error("لم أتمكن من العثور على جدول EGX30 في صفحة EGX. قد يكون التكوين مختلفًا.")
            return pd.DataFrame()

        # تحويل صفوف الجدول إلى DataFrame
        rows = []
        for tr in table.find_all("tr"):
            cols = [td.get_text(strip=True) for td in tr.find_all(["td","th"])]
            if not cols or len(cols) < 4:
                continue
            rows.append(cols)

        # نحاول تخمين الأعمدة
        df = pd.DataFrame(rows)
        # تنظيف: إزالة الصف الأول إذا كان عنوان
        # لو الصف الأول طويل يشبه رؤوس الأعمدة استخدمها كأسماء أعمدة
        first_row = df.iloc[0].tolist()
        # إذا احتوى على كلمات معروفة مثل 'رمز' أو 'السهم' أو 'Last' فاستخدمه كعناوين
        headers_candidates = " ".join(first_row).lower()
        if any(k in headers_candidates for k in ["symbol", "last", "السهم", "السعر", "الرمز"]):
            df.columns = df.iloc[0]
            df = df[1:].reset_index(drop=True)

        # محاولة تطبيع الأعمدة: لاحظ أن صفحات EGX قد تكون متغيرة، لذا هنا تحويل مرن
        colnames = [str(c).strip().lower() for c in df.columns]
        # ابحث عن أعمدة محتملة
        def find_col(name_options):
            for opt in name_options:
                for i, c in enumerate(colnames):
                    if opt in c:
                        return i
            return None

        idx_symbol = find_col(["symbol", "رمز", "الشركة", "code"])
        idx_last = find_col(["last", "السعر", "last price", "price"])
        idx_change = find_col(["change", "التغير", "diff"])
        idx_pct = find_col(["%","٪","percent","change %","نسبة"])
        idx_vol = find_col(["volume", "حجم", "qty", "quantity"])

        # Fallback: افتراض ترتيب شائع: [symbol, last, change, pct, volume]
        if idx_symbol is None:
            idx_symbol = 0
        if idx_last is None:
            idx_last = 1 if df.shape[1] > 1 else 0

        # Build normalized dataframe
        records = []
        for _, row in df.iterrows():
            try:
                symbol = row.iloc[idx_symbol].strip()
                last_price = row.iloc[idx_last].strip() if idx_last < len(row) else ""
                change = row.iloc[idx_change].strip() if (idx_change is not None and idx_change < len(row)) else ""
                pct = row.iloc[idx_pct].strip() if (idx_pct is not None and idx_pct < len(row)) else ""
                vol = row.iloc[idx_vol].strip() if (idx_vol is not None and idx_vol < len(row)) else ""
                records.append({
                    "symbol": symbol,
                    "last_price": last_price,
                    "change": change,
                    "pct_change": pct,
                    "volume": vol,
                    "time": datetime.utcnow().strftime("%H:%M:%S UTC")
                })
            except Exception:
                continue

        df_out = pd.DataFrame(records)
        return df_out

    except Exception as e:
        st.error(f"خطأ في جلب بيانات EGX: {e}")
        return pd.DataFrame()

# -----------------------
# Initialize session storage for price history
# -----------------------
if "history" not in st.session_state:
    st.session_state.history = {}  # { symbol: deque([(ts, price), ...]) }

# -----------------------
# Fetch current snapshot
# -----------------------
with st.spinner("جلب بيانات EGX30 ..."):
    snapshot_df = fetch_egx30_table()

if snapshot_df.empty:
    st.warning("لا توجد بيانات حالياً. تحقق من الصفحة الرسمية لموقع EGX أو حاول لاحقًا.")
    st.stop()

# Normalize numeric price (attempt)
def parse_price(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace(" ", "")
    # remove currency or other marks
    s = s.replace("EGP", "").replace("جنيه", "")
    try:
        return float(s)
    except:
        # try to extract number
        import re
        m = re.search(r"[-+]?[0-9]*\.?[0-9]+", s)
        if m:
            return float(m.group())
    return None

now = datetime.utcnow()

# Update history for each symbol
for _, row in snapshot_df.iterrows():
    symbol = row.get("symbol") or row.get(list(row.index)[0])
    last_price_raw = row.get("last_price", "")
    price = parse_price(last_price_raw)
    if symbol not in st.session_state.history:
        st.session_state.history[symbol] = deque(maxlen=MAX_POINTS_PER_SYMBOL)
    # append only if we have a numeric price
    if price is not None:
        st.session_state.history[symbol].append((now, price))

# -----------------------
# Layout: Table + Sparklines
# -----------------------
st.subheader(f"EGX30 — {len(snapshot_df)} أسهم (تحديث: {now.strftime('%H:%M:%S UTC')})")

# Prepare display dataframe
display_df = snapshot_df.copy()
display_df["last_price_num"] = display_df["last_price"].apply(parse_price)
# reorder columns if present
cols = ["symbol", "last_price", "last_price_num", "change", "pct_change", "volume", "time"]
display_cols = [c for c in cols if c in display_df.columns]
display_df = display_df[display_cols]

# Show summary KPIs (top-left)
col1, col2 = st.columns([1,3])
with col1:
    st.metric("أسهم", f"{len(display_df)}")
    st.metric("آخر تحديث (UTC)", now.strftime("%H:%M:%S"))

with col2:
    st.text("تنبيه: البيانات تعتمد على scraping الصفحة الرسمية؛ قد تختلف الدقة والتحديث حسب EGX.")

# Main table with sparkline columns
# We'll build a dataframe for altair from session history when user clicks a row or show mini charts inline
st.markdown("### جدول EGX30")
# Create a table with small sparkline placeholders (we'll render charts below)
st.dataframe(display_df[["symbol","last_price","change","pct_change","volume","time"]], use_container_width=True)

# Render small sparklines in a grid
st.markdown("### رسوم لحظية صغيرة (Sparkline) لكل سهم — آخر نقاط محفوظة")
symbols_to_show = list(display_df["symbol"].iloc[:30])  # up to 30
cols_per_row = 3
rows = [symbols_to_show[i:i+cols_per_row] for i in range(0, len(symbols_to_show), cols_per_row)]

for row_syms in rows:
    cols = st.columns(len(row_syms))
    for c, sym in zip(cols, row_syms):
        with c:
            st.markdown(f"**{sym}**")
            hist = st.session_state.history.get(sym, [])
            if len(hist) >= 2:
                df_hist = pd.DataFrame(hist, columns=["ts","price"])
                # Altair line chart (tiny)
                chart = (
                    alt.Chart(df_hist)
                    .mark_line(interpolate="monotone")
                    .encode(x=alt.X("ts:T", axis=None), y=alt.Y("price:Q", axis=None), tooltip=["ts:T", "price:Q"])
                    .properties(width=250, height=80)
                )
                st.altair_chart(chart, use_container_width=True)
                # last price
                st.write(f"آخر سعر: **{df_hist['price'].iloc[-1]:.3f}**")
            else:
                st.write("لا توجد بيانات كافية لعرض الرسم")

# Option to download CSV snapshot
csv = display_df.to_csv(index=False)
st.download_button("تحميل CSV لآخر لقطة", data=csv, file_name=f"egx30_snapshot_{now.strftime('%Y%m%d_%H%M%S')}.csv")

st.markdown("---")
st.caption("ملاحظة: لو رأيت بيانات غير مكتملة أو تغيّر في تنسيق صفحة EGX، قد يلزم تعديل موضع الجدول في الكود (BeautifulSoup selector). لا تتردد تطلب مني أعدل الكود ليناسب أي تغيّر في الصفحة.")
