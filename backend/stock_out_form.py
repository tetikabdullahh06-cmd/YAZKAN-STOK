"""Elle doldurulup çıktısı alınacak boş stok çıkış formu (Excel).

Form A4 yatay, tek sayfa genişliğine sığacak şekilde hazırlanır; altında ürün
kodları, personel, tezgâh ve takım tutucu listeleri referans sayfa olarak yer alır.
"""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.properties import PageSetupProperties

HEADERS = [
    ("SIRA", 5),
    ("TARİH", 11),
    ("ÜRÜN KODU", 14),
    ("ÜRÜN ADI", 30),
    ("KATEGORİ", 13),
    ("MARKA", 12),
    ("MİKTAR", 8),
    ("BİRİM", 7),
    ("PERSONEL ADI SOYADI", 20),
    ("TEZGÂH", 13),
    ("TAKIM TUTUCU", 15),
    ("ÇIKIŞ NEDENİ", 18),
    ("ÜRETİLEN PARÇA", 17),
    ("AÇIKLAMA / İMZA", 18),
]

EXIT_REASONS = (
    "İşleme için verilen,Aşınmadan dolayı yenileme,"
    "Kırılan yerine verilen,Manuel"
)


def _styles():
    thin = Side(style="thin", color="7A8699")
    return {
        "border": Border(left=thin, right=thin, top=thin, bottom=thin),
        "header_fill": PatternFill("solid", fgColor="1E3A5F"),
        "header_font": Font(name="Calibri", bold=True, color="FFFFFF", size=9),
        "cell_font": Font(name="Calibri", size=9),
        "center": Alignment(horizontal="center", vertical="center", wrap_text=True),
        "left": Alignment(horizontal="left", vertical="center", wrap_text=True),
    }


def _sheet_form(wb, rows, st):
    ws = wb.active
    ws.title = "Stok Çıkış Formu"
    last_col = get_column_letter(len(HEADERS))

    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = "YAZKAN DÖKÜM — STOK ÇIKIŞ FORMU"
    ws["A1"].font = Font(name="Calibri", bold=True, size=15, color="0F2A44")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = "Bu form elle doldurulur; depodan verilen takımların kaydı için kullanılır."
    ws["A2"].font = Font(name="Calibri", italic=True, size=9, color="44546A")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")

    ws.merge_cells(f"A3:{last_col}3")
    ws["A3"] = ("Form No: ______________          Tarih: ______ / ______ / __________          "
                "Teslim Eden (Depo): ____________________          Teslim Alan: ____________________")
    ws["A3"].font = Font(name="Calibri", bold=True, size=9)
    ws["A3"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[3].height = 20

    header_row = 5
    for idx, (title, width) in enumerate(HEADERS, start=1):
        cell = ws.cell(row=header_row, column=idx, value=title)
        cell.fill = st["header_fill"]
        cell.font = st["header_font"]
        cell.alignment = st["center"]
        cell.border = st["border"]
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[header_row].height = 28

    for i in range(rows):
        row = header_row + 1 + i
        ws.row_dimensions[row].height = 19
        for idx in range(1, len(HEADERS) + 1):
            cell = ws.cell(row=row, column=idx, value=(i + 1) if idx == 1 else None)
            cell.font = st["cell_font"]
            cell.border = st["border"]
            cell.alignment = st["center"] if idx in (1, 2, 3, 7, 8, 10) else st["left"]

    dv = DataValidation(type="list", formula1=f'"{EXIT_REASONS}"', allow_blank=True)
    dv.error = "Listeden bir çıkış nedeni seçin"
    ws.add_data_validation(dv)
    dv.add(f"L{header_row + 1}:L{header_row + rows}")

    total_row = header_row + rows + 2
    ws.merge_cells(f"A{total_row}:{get_column_letter(6)}{total_row}")
    ws[f"A{total_row}"] = "TOPLAM KALEM: ________          TOPLAM ADET: ________"
    ws[f"A{total_row}"].font = Font(name="Calibri", bold=True, size=10)
    ws[f"A{total_row}"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[total_row].height = 22

    sign_row = total_row + 2
    signatures = [
        (f"A{sign_row}", f"D{sign_row}", "Teslim Eden (Depo Sorumlusu)\nAd Soyad / İmza"),
        (f"F{sign_row}", f"I{sign_row}", "Teslim Alan (Personel)\nAd Soyad / İmza"),
        (f"K{sign_row}", f"{last_col}{sign_row}", "Onaylayan (Usta / Şef)\nAd Soyad / İmza"),
    ]
    for start, end, label in signatures:
        ws.merge_cells(f"{start}:{end}")
        ws[start] = label
        ws[start].font = Font(name="Calibri", size=9, bold=True)
        ws[start].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[sign_row].height = 46

    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = 0.25
    ws.page_margins.right = 0.25
    ws.page_margins.top = 0.35
    ws.page_margins.bottom = 0.35
    ws.print_title_rows = f"{header_row}:{header_row}"
    ws.print_area = f"A1:{last_col}{sign_row}"
    ws.oddFooter.center.text = "Sayfa &P / &N"
    ws.oddFooter.center.size = 8
    return ws


def _sheet_products(wb, products, st):
    ws = wb.create_sheet("Ürün Kodları")
    heads = ["KOD", "ÜRÜN ADI", "KATEGORİ", "MARKA", "BİRİM", "MEVCUT STOK"]
    for idx, title in enumerate(heads, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = st["header_fill"]
        cell.font = st["header_font"]
        cell.alignment = st["center"]
        cell.border = st["border"]
    for i, p in enumerate(products, start=2):
        values = [p.get("code", ""), p.get("name", ""), p.get("category", ""), p.get("brand", ""),
                  p.get("unit", ""), p.get("current_stock", 0)]
        for idx, value in enumerate(values, start=1):
            cell = ws.cell(row=i, column=idx, value=value)
            cell.font = st["cell_font"]
            cell.border = st["border"]
            cell.alignment = st["left"] if idx in (2, 3, 4) else st["center"]
    for idx, width in enumerate([14, 42, 18, 16, 8, 12], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:F{max(1, len(products) + 1)}"
    ws.page_setup.orientation = "landscape"
    ws.print_title_rows = "1:1"
    return ws


def _sheet_people(wb, personnel, machines, st):
    ws = wb.create_sheet("Personel ve Tezgâhlar")
    for idx, title in enumerate(["PERSONEL", "BÖLÜM", "", "TEZGÂH KODU", "TEZGÂH ADI"], start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = st["header_fill"]
        cell.font = st["header_font"]
        cell.alignment = st["center"]
        cell.border = st["border"]
    total = max(len(personnel), len(machines), 1)
    for i in range(total):
        person = personnel[i] if i < len(personnel) else None
        machine = machines[i] if i < len(machines) else None
        row = i + 2
        values = [
            f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else "",
            (person or {}).get("department", ""),
            "",
            (machine or {}).get("code", ""),
            (machine or {}).get("name", ""),
        ]
        for idx, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=idx, value=value)
            cell.font = st["cell_font"]
            cell.border = st["border"]
    for idx, width in enumerate([26, 18, 3, 14, 26], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    return ws


def _sheet_holders(wb, toolholders, st):
    ws = wb.create_sheet("Takım Tutucular")
    for idx, title in enumerate(["KOD", "TUTUCU ADI", "MARKA", "MEVCUT STOK"], start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = st["header_fill"]
        cell.font = st["header_font"]
        cell.alignment = st["center"]
        cell.border = st["border"]
    for i, holder in enumerate(toolholders, start=2):
        values = [holder.get("code", ""), holder.get("name", ""), holder.get("brand", ""), holder.get("current_stock", 0)]
        for idx, value in enumerate(values, start=1):
            cell = ws.cell(row=i, column=idx, value=value)
            cell.font = st["cell_font"]
            cell.border = st["border"]
            cell.alignment = st["left"] if idx == 2 else st["center"]
    for idx, width in enumerate([16, 46, 18, 12], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:D{max(1, len(toolholders) + 1)}"
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:1"
    return ws


def build_stock_out_form(products, personnel, machines, toolholders, rows=30) -> io.BytesIO:
    """Boş stok çıkış formunu XLSX olarak üretir ve BytesIO döndürür."""
    st = _styles()
    wb = Workbook()
    _sheet_form(wb, rows, st)
    _sheet_products(wb, products, st)
    _sheet_people(wb, personnel, machines, st)
    _sheet_holders(wb, toolholders, st)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
