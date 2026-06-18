import streamlit as st
from zipfile import ZipFile, ZIP_DEFLATED
from collections import defaultdict, Counter
import io
import pandas as pd

st.set_page_config(page_title="GS1 DataMatrix / Chestny ZNAK Pro", layout="wide")

GS = b"\x1d"

st.title("GS1 DataMatrix / Честный ЗНАК Pro Tool")
st.caption("GTIN ayırma, seri filtreleme, sayma/doğrulama ve ZIP çıktı. GS/FNC1 karakterleri bytes olarak korunur.")

st.sidebar.header("Ayarlar")

mode = st.sidebar.radio("GTIN seçme modu", ["Otomatik GTIN bul", "Elle GTIN gir"], index=0)

manual_gtins_text = ""
if mode == "Elle GTIN gir":
    manual_gtins_text = st.sidebar.text_area(
        "GTIN numaraları",
        placeholder="04695660284417\n04695660284394\n0104695660284295",
    )

serial_filter_text = st.sidebar.text_area(
    "Seri numarası filtresi (opsiyonel)",
    placeholder="Her satıra bir seri yaz. Boşsa filtre uygulanmaz.",
)

limit_mode = st.sidebar.checkbox("GTIN başına adet limiti kullan", value=False)
limits_text = ""
if limit_mode:
    limits_text = st.sidebar.text_area(
        "GTIN adet limitleri",
        value="04695660284417=2250\n04695660284394=900\n04695660284301=900\n04695660284318=900\n04695660284295=1350\n04695660284400=2400",
    )

make_one_chestny_file = st.sidebar.checkbox("Çестный ЗНАК için tek TXT de üret", value=True)

uploaded_files = st.file_uploader(
    "TXT veya ZIP dosyalarını yükle",
    type=["txt", "zip"],
    accept_multiple_files=True,
)


def read_uploaded_file(uploaded):
    raw = uploaded.read()
    if uploaded.name.lower().endswith(".zip"):
        extracted = []
        with ZipFile(io.BytesIO(raw), "r") as z:
            for name in z.namelist():
                if name.endswith("/"):
                    continue
                if name.lower().endswith(".txt"):
                    extracted.append((name, z.read(name)))
        return extracted
    return [(uploaded.name, raw)]


def normalize_manual_gtin(gtin: str):
    gtin = gtin.strip().replace(" ", "")
    if not gtin:
        return None
    if len(gtin) == 14 and gtin.isdigit():
        return ("01" + gtin).encode("ascii")
    if len(gtin) == 16 and gtin.startswith("01") and gtin.isdigit():
        return gtin.encode("ascii")
    return None


def find_gtin_from_dm(dm: bytes):
    """
    Format: 01 + GTIN(14 hane) + 21 + SERIAL + GS + 91 + ... + GS + 92 + ...
    Dönen: prefix=b'01'+GTIN14, gtin14, start_index
    """
    start = dm.find(b"01")
    while start != -1:
        candidate_gtin = dm[start + 2:start + 16]
        ai21 = dm[start + 16:start + 18]
        if len(candidate_gtin) == 14 and candidate_gtin.isdigit() and ai21 == b"21":
            return b"01" + candidate_gtin, candidate_gtin, start
        start = dm.find(b"01", start + 1)
    return None, None, -1


def extract_serial(dm: bytes):
    auto_prefix, _, start = find_gtin_from_dm(dm)
    if not auto_prefix:
        return b""
    serial_start = start + 18
    serial_end = dm.find(GS, serial_start)
    if serial_end == -1:
        return dm[serial_start:]
    return dm[serial_start:serial_end]


def parse_limits(text):
    result = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        gtin, count = line.split("=", 1)
        prefix = normalize_manual_gtin(gtin)
        if not prefix:
            continue
        try:
            result[prefix] = int(count.strip())
        except ValueError:
            pass
    return result


def validate_dm(dm: bytes, current_mode: str, manual_prefixes=None):
    errors = []
    auto_prefix, _, _ = find_gtin_from_dm(dm)
    if current_mode == "Elle GTIN gir":
        if not manual_prefixes or not any(dm.startswith(p) for p in manual_prefixes):
            errors.append("Elle girilen GTIN ile başlamıyor")
    else:
        if not auto_prefix:
            errors.append("GTIN otomatik okunamadı")
    if not auto_prefix:
        errors.append("AI 01 + GTIN + AI 21 yapısı bulunamadı")
    else:
        serial = extract_serial(dm)
        if not serial:
            errors.append("Seri numarası okunamadı")
    if GS not in dm:
        errors.append("GS/FNC1 karakteri yok")
    if b"91" not in dm:
        errors.append("AI 91 yok")
    if b"92" not in dm:
        errors.append("AI 92 yok")
    return errors


def safe_decode(b: bytes):
    return b.decode("utf-8", errors="replace")


def make_txt_content(rows):
    content = b"\n".join([r["dm"] for r in rows])
    if content:
        content += b"\n"
    return content


if not uploaded_files:
    st.info("Başlamak için TXT veya ZIP dosyası yükle.")
    st.stop()

manual_prefixes = []
if mode == "Elle GTIN gir":
    manual_prefixes = [normalize_manual_gtin(g) for g in manual_gtins_text.splitlines() if g.strip()]
    manual_prefixes = [p for p in manual_prefixes if p]
    if not manual_prefixes:
        st.warning("Elle GTIN modunda en az bir geçerli GTIN gir.")
        st.stop()

serial_filters = {s.strip().encode("utf-8") for s in serial_filter_text.splitlines() if s.strip()}
limits = parse_limits(limits_text) if limit_mode else {}

all_rows = []
raw_line_count = 0

for uploaded in uploaded_files:
    for source_name, data in read_uploaded_file(uploaded):
        lines = [line.strip(b"\r\n") for line in data.splitlines() if line.strip(b"\r\n")]
        raw_line_count += len(lines)
        for line_no, line in enumerate(lines, start=1):
            found_prefix = None
            found_pos = -1
            if mode == "Otomatik GTIN bul":
                auto_prefix, _, pos = find_gtin_from_dm(line)
                if auto_prefix:
                    found_prefix = auto_prefix
                    found_pos = pos
            else:
                for prefix in manual_prefixes:
                    pos = line.find(prefix)
                    if pos != -1:
                        found_prefix = prefix
                        found_pos = pos
                        break
            if not found_prefix or found_pos == -1:
                all_rows.append({"source": source_name, "line_no": line_no, "gtin": "", "serial": "", "dm": line, "status": "HATALI", "errors": "GTIN bulunamadı"})
                continue
            clean_dm = line[found_pos:]
            serial = extract_serial(clean_dm)
            if serial_filters and serial not in serial_filters:
                continue
            errors = validate_dm(clean_dm, mode, manual_prefixes)
            all_rows.append({"source": source_name, "line_no": line_no, "gtin": found_prefix.decode("ascii"), "serial": safe_decode(serial), "dm": clean_dm, "status": "OK" if not errors else "HATALI", "errors": ", ".join(errors)})

grouped = defaultdict(list)
for row in all_rows:
    if row["gtin"]:
        grouped[row["gtin"].encode("ascii")].append(row)

final_grouped = {}
limit_warnings = []
for gtin_b, rows in grouped.items():
    if limit_mode and gtin_b in limits:
        final_grouped[gtin_b] = rows[:limits[gtin_b]]
        if len(rows) < limits[gtin_b]:
            limit_warnings.append(f"{gtin_b.decode('ascii')}: hedef {limits[gtin_b]}, bulunan {len(rows)}")
    else:
        final_grouped[gtin_b] = rows

st.subheader("Özet")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Okunan ham satır", raw_line_count)
c2.metric("İşlenen kayıt", len(all_rows))
c3.metric("GTIN grup", len(final_grouped))
c4.metric("Çıktı kayıt", sum(len(v) for v in final_grouped.values()))

summary = []
for gtin_b, rows in sorted(final_grouped.items()):
    ok_count = sum(1 for r in rows if r["status"] == "OK")
    bad_count = sum(1 for r in rows if r["status"] != "OK")
    unique_serials = len(set(r["serial"] for r in rows if r["serial"]))
    summary.append({"GTIN_PREFIX": gtin_b.decode("ascii"), "GTIN_14": gtin_b.decode("ascii")[2:], "Toplam": len(rows), "OK": ok_count, "Hatalı": bad_count, "Tekil Seri": unique_serials})

df_summary = pd.DataFrame(summary)
if not df_summary.empty:
    st.dataframe(df_summary, use_container_width=True)
else:
    st.warning("GTIN grubu oluşmadı.")

if limit_warnings:
    st.warning("Bazı limitler için yeterli kod bulunamadı:\n\n" + "\n".join(limit_warnings))

st.subheader("Seri / DataMatrix Kontrol")
all_output_rows = []
for rows in final_grouped.values():
    all_output_rows.extend(rows)

serial_counter = Counter((r["gtin"], r["serial"]) for r in all_output_rows if r["gtin"] and r["serial"])
duplicate_serials = [{"GTIN": gtin, "Serial": serial, "Adet": count} for (gtin, serial), count in serial_counter.items() if count > 1]
dm_counter = Counter(r["dm"] for r in all_output_rows)
duplicate_dm = sum(1 for _, count in dm_counter.items() if count > 1)

col_a, col_b = st.columns(2)
col_a.metric("Tekrarlı seri grubu", len(duplicate_serials))
col_b.metric("Tekrarlı DataMatrix grubu", duplicate_dm)

if duplicate_serials:
    st.dataframe(pd.DataFrame(duplicate_serials), use_container_width=True)

bad_rows = [{"source": r["source"], "line_no": r["line_no"], "gtin": r["gtin"], "serial": r["serial"], "errors": r["errors"], "dm_preview": safe_decode(r["dm"][:120])} for r in all_rows if r["status"] != "OK"]

with st.expander("Hatalı / kontrol gereken kayıtlar", expanded=False):
    if bad_rows:
        st.dataframe(pd.DataFrame(bad_rows), use_container_width=True)
    else:
        st.success("Hatalı kayıt bulunmadı.")

st.subheader("İndirilebilir Çıktılar")
output_zip = io.BytesIO()
with ZipFile(output_zip, "w", compression=ZIP_DEFLATED) as z:
    for gtin_b, rows in sorted(final_grouped.items()):
        filename = f"{gtin_b.decode('ascii')}.txt"
        z.writestr(filename, make_txt_content(rows))
    if make_one_chestny_file:
        all_content = b"\n".join([r["dm"] for r in all_output_rows])
        if all_content:
            all_content += b"\n"
        z.writestr("chestny_znak_upload_all.txt", all_content)
    if not df_summary.empty:
        z.writestr("rapor_ozet.csv", df_summary.to_csv(index=False))
    if bad_rows:
        z.writestr("hatalilar.csv", pd.DataFrame(bad_rows).to_csv(index=False))
    if duplicate_serials:
        z.writestr("tekrarli_seriler.csv", pd.DataFrame(duplicate_serials).to_csv(index=False))

st.download_button("Tüm TXT + raporları ZIP indir", data=output_zip.getvalue(), file_name="chestny_znak_gtin_pro_output.zip", mime="application/zip")

if final_grouped:
    st.markdown("### Tek tek GTIN TXT indir")
    for gtin_b, rows in sorted(final_grouped.items()):
        st.download_button(label=f"{gtin_b.decode('ascii')}.txt indir ({len(rows)} kod)", data=make_txt_content(rows), file_name=f"{gtin_b.decode('ascii')}.txt", mime="text/plain", key=f"download_{gtin_b.decode('ascii')}")

st.subheader("Önizleme")
if final_grouped:
    selected_gtin = st.selectbox("GTIN seç", [g.decode("ascii") for g in sorted(final_grouped.keys())])
    preview_count = st.slider("Önizleme adedi", min_value=1, max_value=50, value=10)
    preview_rows = final_grouped[selected_gtin.encode("ascii")][:preview_count]
    for r in preview_rows:
        st.code(safe_decode(r["dm"]))
else:
    st.info("Önizleme için GTIN grubu yok.")
