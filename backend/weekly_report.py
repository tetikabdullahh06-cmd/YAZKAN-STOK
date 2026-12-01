"""Haftalık (kayan 8 gün) stok ve kullanım raporu — Excel çıktısı.

Rapor tek tuşla üretilir: tarih seçilmez, her basıldığında "bugün - 8 gün" ile
"bugün" arasındaki hareketler toplanır.
"""
from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

INK = "0F172A"
HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
SECTION_FILL = PatternFill("solid", fgColor="DCE6F1")
SUB_FILL = PatternFill("solid", fgColor="F4F6F9")
CRITICAL_FILL = PatternFill("solid", fgColor="FDE2E1")
EMPTY_FILL = PatternFill("solid", fgColor="FADBD8")
OK_FILL = PatternFill("solid", fgColor="E8F5E9")
THIN = Side(style="thin", color="9AA5B1")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _fmt_day(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%d.%m.%Y")
    except ValueError:
        return text[:10]


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _qty(value) -> float | int:
    number = _num(value)
    return int(number) if number == int(number) else round(number, 2)


def _header(sheet, row: int, headers: list[str]) -> int:
    for index, title in enumerate(headers, start=1):
        cell = sheet.cell(row=row, column=index, value=title)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    sheet.row_dimensions[row].height = 26
    return row + 1


def _section(sheet, row: int, title: str, columns: int, fill=SECTION_FILL) -> int:
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=columns)
    cell = sheet.cell(row=row, column=1, value=title)
    cell.font = Font(name="Calibri", size=11, bold=True, color="1F3A5F")
    cell.fill = fill
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for column in range(1, columns + 1):
        sheet.cell(row=row, column=column).border = BORDER
    sheet.row_dimensions[row].height = 22
    return row + 1


def _write_rows(sheet, row: int, rows: list[list], number_columns: tuple[int, ...] = ()) -> int:
    for values in rows:
        for index, value in enumerate(values, start=1):
            cell = sheet.cell(row=row, column=index, value=value)
            cell.font = Font(name="Calibri", size=10, color=INK)
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str) and len(str(value)) > 28)
            cell.border = BORDER
            if index in number_columns:
                cell.alignment = Alignment(horizontal="right", vertical="top")
        row += 1
    return row


def _widths(sheet, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _print_ready(sheet) -> None:
    """Yatay A4, genişliğe sığdır — Excel'den yazdırınca tek sayfa genişliği."""
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = 0.3
    sheet.page_margins.right = 0.3
    sheet.page_margins.top = 0.4
    sheet.page_margins.bottom = 0.4


def build_weekly_report(data: dict) -> bytes:
    """data: period, products, movements, gloves, glove_movements, toolholders,
    toolholder_movements, scraps, machines, personnel."""
    period_from: date = data["period_from"]
    period_to: date = data["period_to"]
    period_text = f"{period_from.strftime('%d.%m.%Y')} – {period_to.strftime('%d.%m.%Y')}"

    products = data.get("products", [])
    movements = data.get("movements", [])
    glove_movements = data.get("glove_movements", [])
    toolholder_movements = data.get("toolholder_movements", [])
    scraps = data.get("scraps", [])

    stock_out = [m for m in movements if m.get("type") == "out"]
    stock_in = [m for m in movements if m.get("type") == "in"]
    glove_out = [g for g in glove_movements if g.get("type") == "out"]
    holder_out = [t for t in toolholder_movements if t.get("type") == "out"]

    empty_products = [p for p in products if _num(p.get("current_stock")) <= 0]
    critical_products = [
        p for p in products
        if 0 < _num(p.get("current_stock")) <= _num(p.get("min_stock"))
    ]
    healthy_products = [
        p for p in products
        if _num(p.get("current_stock")) > _num(p.get("min_stock"))
    ]

    wb = Workbook()

    # ---------------- ÖZET ----------------
    ws = wb.active
    ws.title = "ÖZET"
    ws.sheet_view.showGridLines = False
    _widths(ws, [34, 26, 26, 46])
    ws.merge_cells("A1:D1")
    title = ws.cell(row=1, column=1, value="YAZKAN DÖKÜM — HAFTALIK STOK VE KULLANIM RAPORU")
    title.font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    title.fill = HEAD_FILL
    title.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30
    ws.merge_cells("A2:D2")
    subtitle = ws.cell(row=2, column=1, value=f"Rapor dönemi: {period_text}  ·  Oluşturma: {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    subtitle.font = Font(name="Calibri", size=10, italic=True, color="334155")
    subtitle.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    row = 4
    row = _section(ws, row, "STOK DURUMU", 4)
    row = _header(ws, row, ["Grup", "Ürün sayısı", "Toplam stok", "Açıklama"])
    summary_rows = [
        ("Stokta olan ürünler", len(healthy_products), _qty(sum(_num(p.get("current_stock")) for p in healthy_products)), "Mevcut stok minimum seviyenin üzerinde"),
        ("Kritik stok", len(critical_products), _qty(sum(_num(p.get("current_stock")) for p in critical_products)), "Stok minimum seviyeye indi"),
        ("Stoğu bitenler", len(empty_products), 0, "Stok sıfır, kullanım için tedarik gerekli"),
        ("TOPLAM", len(products), _qty(sum(_num(p.get("current_stock")) for p in products)), "Tüm stok ürünleri"),
    ]
    start = row
    row = _write_rows(ws, row, [list(item) for item in summary_rows], number_columns=(2, 3))
    for offset in range(len(summary_rows)):
        fill = (OK_FILL, CRITICAL_FILL, EMPTY_FILL, SUB_FILL)[offset]
        for column in range(1, 5):
            ws.cell(row=start + offset, column=column).fill = fill
    ws.cell(row=start + len(summary_rows) - 1, column=1).font = Font(name="Calibri", size=10, bold=True, color=INK)

    row += 1
    row = _section(ws, row, "DÖNEM HAREKETLERİ", 4)
    row = _header(ws, row, ["Hareket", "Kayıt sayısı", "Toplam miktar", "Not"])
    movement_rows = [
        ("Ürün stok çıkışı (kullanım)", len(stock_out), _qty(sum(_num(m.get("quantity")) for m in stock_out)), "Personel / tezgâh bazlı detay aşağıda"),
        ("Ürün stok girişi", len(stock_in), _qty(sum(_num(m.get("quantity")) for m in stock_in)), "Satın alma / iade girişleri"),
        ("Eldiven kullanımı", len(glove_out), _qty(sum(_num(g.get("quantity")) for g in glove_out)), "Eldiven sekmesinde detaylı"),
        ("Takım tutucu çıkışı", len(holder_out), _qty(sum(_num(t.get("quantity")) for t in holder_out)), "Tezgâha bağlanan tutucular"),
        ("Kırılan / hurdaya ayrılan", len(scraps), _qty(sum(_num(s.get("quantity")) for s in scraps)), "Kırılan takım kartları"),
    ]
    row = _write_rows(ws, row, [list(item) for item in movement_rows], number_columns=(2, 3))

    row += 1
    row = _section(ws, row, "SAYFALAR", 4)
    row = _header(ws, row, ["Sayfa", "İçerik", "", ""])
    pages = [
        ("STOK DURUMU", "Tüm ürünler: stokta olan, kritik stok ve stoğu bitenler"),
        ("KULLANIM DETAYI", "Dönem içindeki her ürün çıkışı: tarih, personel, tezgâh, üretim"),
        ("PERSONEL BAZLI", "Personel × tezgâh × ürün toplamları"),
        ("TEZGAH BAZLI", "Tezgâh × ürün toplamları"),
        ("ÜRÜN BAZLI", "Ürün toplamları ve kalan stok"),
        ("ELDİVEN", "Dönem içindeki eldiven hareketleri"),
        ("TUTUCU HAREKETLERİ", "Dönem içindeki takım tutucu hareketleri"),
        ("KIRILAN - HURDA", "Dönem içinde hurdaya ayrılan takım ve tutucular"),
    ]
    for name, description in pages:
        ws.cell(row=row, column=1, value=name).font = Font(name="Calibri", size=10, bold=True, color=INK)
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=4)
        cell = ws.cell(row=row, column=2, value=description)
        cell.font = Font(name="Calibri", size=10, color=INK)
        for column in range(1, 5):
            ws.cell(row=row, column=column).border = BORDER
        row += 1

    # ---------------- STOK DURUMU ----------------
    ws = wb.create_sheet("STOK DURUMU")
    ws.sheet_view.showGridLines = False
    _widths(ws, [12, 46, 20, 18, 20, 10, 10, 10, 18])
    ws.merge_cells("A1:I1")
    cell = ws.cell(row=1, column=1, value=f"STOK DURUMU — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26

    headers = ["Kod", "Ürün", "Kategori", "Marka", "Konum", "Mevcut", "Min.", "Birim", "Durum"]
    row = 3
    for group_title, group_rows, fill, status in (
        ("STOKTA OLANLAR", healthy_products, OK_FILL, "Stokta"),
        ("KRİTİK STOK (minimum seviyede)", critical_products, CRITICAL_FILL, "Kritik"),
        ("STOĞU BİTENLER", empty_products, EMPTY_FILL, "Stok yok"),
    ):
        row = _section(ws, row, f"{group_title} — {len(group_rows)} ürün", len(headers), fill)
        row = _header(ws, row, headers)
        if not group_rows:
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(headers))
            empty = ws.cell(row=row, column=1, value="Bu grupta ürün yok.")
            empty.font = Font(name="Calibri", size=10, italic=True, color="64748B")
            empty.alignment = Alignment(horizontal="center", vertical="center")
            row += 2
            continue
        ordered = sorted(group_rows, key=lambda p: (_num(p.get("current_stock")), str(p.get("name", "")).casefold()))
        for product in ordered:
            values = [
                product.get("code", ""), product.get("name", ""), product.get("category", ""),
                product.get("brand", ""), product.get("location", ""),
                _qty(product.get("current_stock")), _qty(product.get("min_stock")),
                product.get("unit", "adet"), status,
            ]
            row = _write_rows(ws, row, [values], number_columns=(6, 7))
        row += 1

    # ---------------- KULLANIM DETAYI ----------------
    ws = wb.create_sheet("KULLANIM DETAYI")
    ws.sheet_view.showGridLines = False
    _widths(ws, [12, 22, 20, 14, 34, 26, 10, 24, 28])
    ws.merge_cells("A1:I1")
    cell = ws.cell(row=1, column=1, value=f"KULLANIM DETAYI — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Tarih", "Personel", "Tezgâh", "Ürün kodu", "Kullanılan ürün / uç", "Üretim / işlenen parça", "Miktar", "Çıkış nedeni", "Not"])
    if not stock_out:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=9)
        cell = ws.cell(row=row, column=1, value="Dönem içinde ürün stok çıkışı yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for movement in sorted(stock_out, key=lambda m: str(m.get("transaction_date") or m.get("created_at", ""))):
        values = [
            _fmt_day(movement.get("transaction_date") or movement.get("created_at")),
            movement.get("personnel_name", ""), movement.get("machine_name", ""),
            movement.get("product_code", ""), movement.get("product_name", ""),
            movement.get("production_product", ""), _qty(movement.get("quantity")),
            movement.get("movement_category") or movement.get("exit_reason") or "Üretimde kullanım",
            movement.get("note", ""),
        ]
        row = _write_rows(ws, row, [values], number_columns=(7,))
    ws.freeze_panes = "A4"

    # ---------------- PERSONEL BAZLI ----------------
    ws = wb.create_sheet("PERSONEL BAZLI")
    ws.sheet_view.showGridLines = False
    _widths(ws, [24, 20, 14, 34, 26, 10])
    ws.merge_cells("A1:F1")
    cell = ws.cell(row=1, column=1, value=f"PERSONEL BAZLI KULLANIM — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Personel", "Tezgâh", "Ürün kodu", "Kullanılan ürün / uç", "Üretim / işlenen parça", "Miktar"])
    aggregates: dict[tuple, float] = defaultdict(float)
    for movement in stock_out:
        key = (
            movement.get("personnel_name") or "Belirtilmemiş",
            movement.get("machine_name") or "-",
            movement.get("product_code", ""),
            movement.get("product_name", ""),
            movement.get("production_product") or "-",
        )
        aggregates[key] += _num(movement.get("quantity"))
    if not aggregates:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        cell = ws.cell(row=row, column=1, value="Dönem içinde personel kullanımı yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for (personnel, machine, code, product, production), total in sorted(aggregates.items(), key=lambda item: (item[0][0].casefold(), -item[1])):
        row = _write_rows(ws, row, [[personnel, machine, code, product, production, _qty(total)]], number_columns=(6,))
    ws.freeze_panes = "A4"

    # ---------------- TEZGAH BAZLI ----------------
    ws = wb.create_sheet("TEZGAH BAZLI")
    ws.sheet_view.showGridLines = False
    _widths(ws, [22, 14, 34, 26, 10])
    ws.merge_cells("A1:E1")
    cell = ws.cell(row=1, column=1, value=f"TEZGÂH BAZLI KULLANIM — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Tezgâh", "Ürün kodu", "Kullanılan ürün / uç", "Üretim / işlenen parça", "Miktar"])
    machine_aggregates: dict[tuple, float] = defaultdict(float)
    for movement in stock_out:
        key = (
            movement.get("machine_name") or "Belirtilmemiş",
            movement.get("product_code", ""),
            movement.get("product_name", ""),
            movement.get("production_product") or "-",
        )
        machine_aggregates[key] += _num(movement.get("quantity"))
    if not machine_aggregates:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        cell = ws.cell(row=row, column=1, value="Dönem içinde tezgâh kullanımı yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for (machine, code, product, production), total in sorted(machine_aggregates.items(), key=lambda item: (item[0][0].casefold(), -item[1])):
        row = _write_rows(ws, row, [[machine, code, product, production, _qty(total)]], number_columns=(5,))
    ws.freeze_panes = "A4"

    # ---------------- ÜRÜN BAZLI ----------------
    ws = wb.create_sheet("ÜRÜN BAZLI")
    ws.sheet_view.showGridLines = False
    _widths(ws, [14, 40, 18, 10, 10, 12, 12])
    ws.merge_cells("A1:G1")
    cell = ws.cell(row=1, column=1, value=f"ÜRÜN BAZLI KULLANIM — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Ürün kodu", "Kullanılan ürün / uç", "Marka", "Kullanım", "Kalan stok", "Min. stok", "Durum"])
    product_totals: dict[tuple, float] = defaultdict(float)
    for movement in stock_out:
        product_totals[(movement.get("product_code", ""), movement.get("product_name", ""))] += _num(movement.get("quantity"))
    stock_map = {(p.get("code", ""), p.get("name", "")): p for p in products}
    if not product_totals:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
        cell = ws.cell(row=row, column=1, value="Dönem içinde ürün kullanımı yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for (code, name), total in sorted(product_totals.items(), key=lambda item: -item[1]):
        product = stock_map.get((code, name), {})
        remaining = _num(product.get("current_stock"))
        minimum = _num(product.get("min_stock"))
        status = "Stok yok" if remaining <= 0 else ("Kritik" if remaining <= minimum else "Stokta")
        row = _write_rows(ws, row, [[code, name, product.get("brand", ""), _qty(total), _qty(remaining), _qty(minimum), status]], number_columns=(4, 5, 6))
    ws.freeze_panes = "A4"

    # ---------------- ELDİVEN ----------------
    ws = wb.create_sheet("ELDİVEN")
    ws.sheet_view.showGridLines = False
    _widths(ws, [12, 22, 34, 12, 18, 10, 12, 26])
    ws.merge_cells("A1:H1")
    cell = ws.cell(row=1, column=1, value=f"ELDİVEN HAREKETLERİ — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Tarih", "Personel", "Eldiven", "Beden", "Marka", "Miktar", "Tür", "Not"])
    if not glove_movements:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=8)
        cell = ws.cell(row=row, column=1, value="Dönem içinde eldiven hareketi yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for glove in sorted(glove_movements, key=lambda g: str(g.get("transaction_date") or g.get("created_at", ""))):
        values = [
            _fmt_day(glove.get("transaction_date") or glove.get("created_at")),
            glove.get("personnel_name", ""), glove.get("glove_name", ""), glove.get("size", ""),
            glove.get("brand", ""), _qty(glove.get("quantity")),
            "Çıkış" if glove.get("type") == "out" else "Giriş", glove.get("note", ""),
        ]
        row = _write_rows(ws, row, [values], number_columns=(6,))
    ws.freeze_panes = "A4"

    # ---------------- TUTUCU HAREKETLERİ ----------------
    ws = wb.create_sheet("TUTUCU HAREKETLERİ")
    ws.sheet_view.showGridLines = False
    _widths(ws, [12, 14, 38, 18, 20, 22, 10, 52])
    ws.merge_cells("A1:H1")
    cell = ws.cell(row=1, column=1, value=f"TAKIM TUTUCU HAREKETLERİ — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Tarih", "Tür", "Tutucu", "Marka", "Tezgâh", "Personel", "Miktar", "Not"])
    if not toolholder_movements:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=8)
        cell = ws.cell(row=row, column=1, value="Dönem içinde takım tutucu hareketi yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    type_labels = {"in": "Giriş", "out": "Çıkış", "scrap": "Hurda", "scrap_cancel": "Hurda iptal"}
    for movement in sorted(toolholder_movements, key=lambda t: str(t.get("created_at", ""))):
        values = [
            _fmt_day(movement.get("transaction_date") or movement.get("created_at")),
            type_labels.get(movement.get("type"), movement.get("type", "")),
            movement.get("name", ""), movement.get("brand", ""),
            movement.get("machine_code") or movement.get("machine_name", ""),
            movement.get("personnel_name", ""), _qty(movement.get("quantity")), movement.get("note", ""),
        ]
        row = _write_rows(ws, row, [values], number_columns=(7,))
    ws.freeze_panes = "A4"

    # ---------------- KIRILAN - HURDA ----------------
    ws = wb.create_sheet("KIRILAN - HURDA")
    ws.sheet_view.showGridLines = False
    _widths(ws, [12, 20, 34, 16, 20, 18, 10, 24, 20, 22])
    ws.merge_cells("A1:J1")
    cell = ws.cell(row=1, column=1, value=f"KIRILAN - HURDAYA AYRILANLAR — {period_text}")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = HEAD_FILL
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26
    row = 3
    row = _header(ws, row, ["Tarih", "Tutanak no", "Takım / tutucu", "Marka", "Tezgâh", "Operatör", "Miktar", "Hurda nedeni", "Uygunsuzluk kararı", "Kök neden"])
    if not scraps:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=10)
        cell = ws.cell(row=row, column=1, value="Dönem içinde hurdaya ayrılan kayıt yok.")
        cell.font = Font(name="Calibri", size=10, italic=True, color="64748B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        row += 1
    for scrap in sorted(scraps, key=lambda s: str(s.get("scrap_date") or s.get("created_at", ""))):
        reasons = scrap.get("break_reasons") or []
        reason_text = scrap.get("scrap_reason") or ("; ".join(str(r) for r in reasons if str(r).strip()) if reasons else "")
        values = [
            _fmt_day(scrap.get("scrap_date") or scrap.get("created_at")),
            scrap.get("record_no", ""),
            " / ".join(part for part in (str(scrap.get("name", "")).strip(), str(scrap.get("code", "")).strip()) if part),
            scrap.get("brand", ""),
            scrap.get("machine_code") or scrap.get("machine_name", ""),
            scrap.get("operator_name") or scrap.get("user_name", ""),
            _qty(scrap.get("quantity")), reason_text,
            scrap.get("disposition", ""), scrap.get("root_cause", ""),
        ]
        row = _write_rows(ws, row, [values], number_columns=(7,))
    ws.freeze_panes = "A4"

    for sheet in wb.worksheets:
        _print_ready(sheet)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
