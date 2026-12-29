from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# Türkçe kategori metinlerini büyük/küçük harf ve aksan farklarından bağımsız karşılaştır.
def _category_key(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(str.maketrans({"ı": "i"}))
    text = "".join(ch if ch.isalnum() else " " for ch in text)
    return " ".join(text.split())


import os
import asyncio
import io
import uuid
import base64
import mimetypes
import logging
import unicodedata
from urllib.parse import quote
from datetime import datetime, timezone, timedelta, date
from typing import Optional, List
from zoneinfo import ZoneInfo

import bcrypt
import jwt
import httpx
from fastapi import FastAPI, APIRouter, HTTPException, Request, Response, Depends, File, UploadFile
from fastapi.responses import StreamingResponse
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from pydantic import BaseModel, Field, EmailStr, field_validator
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.utils import get_column_letter
from openpyxl.styles import Alignment
from copy import copy
from PIL import Image as PILImage
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics
from reportlab.lib.utils import ImageReader
try:  # paket olarak (backend.server:app) veya doğrudan çalıştırma
    from .scrap_card_pdf import build_scrap_card_pdf, extra_groups, pdf_fonts
except ImportError:  # pragma: no cover
    from scrap_card_pdf import build_scrap_card_pdf, extra_groups, pdf_fonts
try:
    from .weekly_report import build_weekly_report
except ImportError:  # pragma: no cover
    from weekly_report import build_weekly_report
try:
    from .stock_out_form import build_stock_out_form
except ImportError:  # pragma: no cover
    from stock_out_form import build_stock_out_form
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

# ---------- Setup ----------
mongo_url = os.environ["MONGO_URL"]
# Sunucusuz ortamda her örnek kendi bağlantı havuzunu açar; küçük havuz ve kısa
# zaman aşımları Atlas'ın bağlantı sınırına takılıp isteklerin 60 sn asılı
# kalmasını engeller.
client = AsyncIOMotorClient(
    mongo_url,
    maxPoolSize=5,
    minPoolSize=0,
    serverSelectionTimeoutMS=8000,
    connectTimeoutMS=8000,
    socketTimeoutMS=50000,
)
db = client[os.environ["DB_NAME"]]

app = FastAPI(title="CNC Takımhane API")
# Hurda / Kullanım Dışı modülü sürüm işareti: 2026-08-21
SCRAP_MODULE_VERSION = "2026-08-21"
api = APIRouter(prefix="/api")

JWT_ALGORITHM = "HS256"
JWT_SECRET = os.environ["JWT_SECRET"]


# Uptime pingi icin hafif saglik kontrolu: veritabanina dokunmaz, bu yuzden
# Render free planindaki servisi uyandirip uyanik tutmak icin en hizli yoldur.
@api.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "yazkan-stok-api",
        "time": datetime.now(timezone.utc).isoformat(),
    }


EMAIL_BASE_URL = "https://integrations.emergentagent.com"
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
EMAIL_KEY = os.environ.get("EMAIL_KEY", "") or RESEND_API_KEY
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "CNC Takımhane")
OWNER_EMAIL = os.environ.get("OWNER_EMAIL", "")


async def send_email_resend(to_email: str, subject: str, html: str) -> bool:
    """Resend API ile e-posta gönderir. Test göndericisi hesap sahibine teslim eder;
    kayıtlı adres reddedilirse OWNER_EMAIL adresine tekrar dener."""
    if not RESEND_API_KEY or not to_email:
        return False
    recipients = [to_email]
    if OWNER_EMAIL and OWNER_EMAIL.lower() != to_email.lower():
        recipients.append(OWNER_EMAIL)
    payload = {"from": f"{EMAIL_FROM_NAME} <onboarding@resend.dev>",
               "subject": subject, "html": html}
    async with httpx.AsyncClient(timeout=20) as c:
        for rcpt in recipients:
            payload["to"] = [rcpt]
            try:
                r = await c.post("https://api.resend.com/emails",
                                 headers={"Authorization": f"Bearer {RESEND_API_KEY}",
                                          "Content-Type": "application/json"},
                                 json=payload)
                if r.status_code < 400:
                    return True
                logger.error(f"Resend {rcpt} -> {r.status_code} {r.text[:160]}")
            except Exception as e:
                logger.error(f"Resend {rcpt} hata: {e}")
    return False


logger = logging.getLogger("cnc")
logging.basicConfig(level=logging.INFO)


def now_utc():
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except Exception:
        return False


def create_access_token(user_id: str, email: str) -> str:
    payload = {"sub": user_id, "email": email, "type": "access",
               "exp": now_utc() + timedelta(hours=12)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def set_auth_cookie(response: Response, token: str):
    response.set_cookie("access_token", token, httponly=True, secure=True,
                        samesite="none", max_age=12 * 3600, path="/")


async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Yetkisiz erişim")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Geçersiz token")
        user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(status_code=401, detail="Kullanıcı bulunamadı")
        # role is re-read from DB every request (skill: re-derive privileged authz from source of truth)
        user["role"] = user.get("role") or "viewer"
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Oturum süresi doldu")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Geçersiz token")


async def require_admin(user=Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Bu işlem için yönetici yetkisi gerekli. Sadece görüntüleme yapabilirsiniz.")
    return user


def clean(doc: dict) -> dict:
    if doc and "_id" in doc:
        doc.pop("_id")
    return doc


def clean_break_reasons(values) -> List[str]:
    """Kırılan Takım Kartı formundaki numaralı sebep/uyarı/önlem satırlarını normalize eder."""
    return [str(item).strip() for item in (values or []) if str(item or "").strip()]


def scrap_card_backfill_update(doc: dict) -> dict:
    """Tek bir hurda kaydı için eksik kart alanlarını türetir; mevcut değerleri ezmez."""
    update = {}
    if not str(doc.get("tool_manufacturer") or "").strip():
        update["tool_manufacturer"] = str(doc.get("brand") or "").strip()
    if not str(doc.get("tool_name_code") or "").strip():
        update["tool_name_code"] = str(doc.get("name") or "").strip()
    if "part_no" not in doc:
        update["part_no"] = ""
    if not clean_break_reasons(doc.get("break_reasons")):
        candidates = [str(doc.get("scrap_reason") or "").strip(), str(doc.get("description") or "").strip()]
        update["break_reasons"] = [value for value in candidates if value]
    return update


async def backfill_scrap_card_fields() -> int:
    """Eski hurda kayıtlarını Kırılan Takım Kartı (T4.000) alanlarıyla uyumlu hale getirir."""
    projection = {"_id": 1, "brand": 1, "name": 1, "part_no": 1, "break_reasons": 1, "scrap_reason": 1, "description": 1, "tool_manufacturer": 1, "tool_name_code": 1}
    updated = 0
    async for doc in db.toolholder_scraps.find({}, projection):
        update = scrap_card_backfill_update(doc)
        if not update:
            continue
        await db.toolholder_scraps.update_one({"_id": doc["_id"]}, {"$set": update})
        updated += 1
    return updated


# ---------- Models ----------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    name: str = Field(min_length=1)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str
    new_password: str = Field(min_length=6)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6)


class ProductIn(BaseModel):
    code: Optional[str] = ""
    name: str
    category: str
    unit: str = "adet"
    min_stock: float = 0.0
    current_stock: float = 0.0
    location: Optional[str] = ""
    quality: Optional[str] = ""
    brand: Optional[str] = ""
    is_special: bool = False
    image_url: Optional[str] = ""
    image_url_2: Optional[str] = ""
    used_diamond_code: Optional[str] = ""
    diamond_image_url: Optional[str] = ""
    supplier_id: Optional[str] = ""
    supplier_name: Optional[str] = ""
    cutting_speed: Optional[str] = ""
    spindle_speed: Optional[str] = ""
    feed_rate: Optional[str] = ""


class QuickStockAdjustmentIn(BaseModel):
    quantity: float
    direction: str
    note: Optional[str] = ""


class ToolHolderIn_Model(BaseModel):
    name: str
    brand: Optional[str] = ""
    cutting_tool_code_name: Optional[str] = ""
    type: Optional[str] = ""
    length: Optional[str] = ""
    diameter: Optional[str] = ""
    min_stock: float = 0.0
    current_stock: float = 0.0
    location: Optional[str] = ""
    note: Optional[str] = ""
    image_url: Optional[str] = ""
    used_diamond_code: Optional[str] = ""
    diamond_image_url: Optional[str] = ""


class ToolHolderStockIn(BaseModel):
    quantity: float
    supplier: Optional[str] = ""
    supplier_id: Optional[str] = None
    note: Optional[str] = ""


class ToolHolderStockOut(BaseModel):
    quantity: float
    machine_id: str
    personnel_id: Optional[str] = None
    note: Optional[str] = ""


class GloveIn(BaseModel):
    name: str
    size: Optional[str] = ""
    brand: Optional[str] = ""
    unit: str = "çift"
    min_stock: float = 0.0
    current_stock: float = 0.0
    location: Optional[str] = ""
    note: Optional[str] = ""


class GloveStockIn(BaseModel):
    quantity: float
    supplier: Optional[str] = ""
    note: Optional[str] = ""
    transaction_date: Optional[str] = ""


class GloveStockOut(BaseModel):
    quantity: float
    personnel_id: str
    transaction_date: str
    note: Optional[str] = ""


class ToolHolderScrapIn(BaseModel):
    stock_type: Optional[str] = "holder"
    product_id: Optional[str] = ""
    tool_holder_id: Optional[str] = ""
    quantity: float
    scrap_reason: str
    description: Optional[str] = ""
    scrap_date: str
    location: Optional[str] = ""
    operator_personnel_id: Optional[str] = ""
    approver_personnel_id: Optional[str] = ""
    witness_personnel_id: Optional[str] = ""
    approved_by: Optional[str] = ""
    witness: Optional[str] = ""
    prepared_by: Optional[str] = "Abdullah Tetik"
    foreman_name: Optional[str] = "Celal"
    before_image_url: Optional[str] = ""
    after_image_url: Optional[str] = ""
    before_image_urls: List[str] = []
    after_image_urls: List[str] = []
    machine_id: Optional[str] = ""
    production_product: Optional[str] = ""
    root_cause: Optional[str] = ""
    corrective_action: Optional[str] = ""
    preventive_action: Optional[str] = ""
    disposition: Optional[str] = ""
    # Kırılan Takım Kartı (T4.000) formundaki alanlar
    tool_manufacturer: Optional[str] = ""
    tool_name_code: Optional[str] = ""
    part_no: Optional[str] = ""
    break_reasons: List[str] = []


class PersonnelIn(BaseModel):
    first_name: str
    last_name: str
    department: Optional[str] = ""
    image_url: Optional[str] = ""


class MachineIn(BaseModel):
    code: str
    name: str
    brand: Optional[str] = ""
    model: Optional[str] = ""
    type: Optional[str] = ""
    description: Optional[str] = ""


class StockInIn(BaseModel):
    product_id: str
    quantity: float
    supplier: Optional[str] = ""
    supplier_id: Optional[str] = None
    note: Optional[str] = ""
    transaction_date: Optional[str] = ""


class StockOutIn(BaseModel):
    product_id: str
    quantity: float
    personnel_id: str
    machine_id: str
    toolholder_id: Optional[str] = ""
    exit_reason: str = "İşleme için verilen"
    note: Optional[str] = ""
    transaction_date: Optional[str] = ""
    production_product: Optional[str] = ""


class SharpeningOutIn(BaseModel):
    product_id: str
    quantity: float
    helix_length: Optional[str] = ""
    diameter: Optional[str] = ""
    full_length: Optional[str] = ""
    process_type: str
    company: str
    sent_date: str
    note: Optional[str] = ""


class SharpeningInIn(BaseModel):
    record_id: str
    company: str
    waybill_number: str
    received_date: str
    quantity: Optional[float] = None
    target_product_id: Optional[str] = None
    return_helix_length: Optional[str] = ""
    return_diameter: Optional[str] = ""
    return_full_length: Optional[str] = ""
    note: Optional[str] = ""


class SharpeningUpdateIn(BaseModel):
    quantity: float
    helix_length: str = ""
    diameter: str = ""
    full_length: str = ""
    process_type: str
    company: str
    sent_date: str
    note: str = ""
    returned_quantity: float = 0
    return_company: str = ""
    waybill_number: str = ""
    received_date: str = ""
    return_note: str = ""
    return_product_id: Optional[str] = None
    return_helix_length: str = ""
    return_diameter: str = ""
    return_full_length: str = ""


class ToolTrialIn(BaseModel):
    comparison_name: str = ""
    trial_date: str
    part_name: str
    material: Optional[str] = ""
    hardness: Optional[str] = ""
    machine_id: Optional[str] = None
    operation_type: str = "Tornalama"
    product_id: Optional[str] = None
    product_brand: Optional[str] = ""
    product_code: Optional[str] = ""
    insert_grade: Optional[str] = ""
    tool_diameter: Optional[str] = ""
    quantity_used: float = 0
    price: float = 0
    spindle_speed: Optional[str] = ""
    cutting_speed: Optional[str] = ""
    feed_rate: Optional[str] = ""
    depth_of_cut: Optional[str] = ""
    drill_diameter: Optional[str] = ""
    feed_per_tooth: Optional[str] = ""
    runtime_minutes: float = 0
    parts_machined: float = 0
    wear_result: Optional[str] = ""
    result: Optional[str] = ""
    technical_comment: Optional[str] = ""
    coolant: Optional[str] = ""


class RecipeLineIn(BaseModel):
    kind: str
    reference_id: str
    quantity: float
    note: Optional[str] = ""
    pair_id: Optional[str] = ""
    tool_no: Optional[str] = ""
    machining_length: Optional[str] = ""
    tool_total_length: Optional[str] = ""
    cutting_speed: Optional[str] = ""
    spindle_speed: Optional[str] = ""
    feed_rate: Optional[str] = ""
    inner_cooling: Optional[str] = ""
    holder_type: Optional[str] = ""
    holder_length: Optional[str] = ""
    drill_helix_length: Optional[str] = ""
    insert_brand: Optional[str] = ""
    used_insert: Optional[str] = ""
    insert_quality: Optional[str] = ""
    tool_life: Optional[str] = ""
    special: Optional[str] = ""


class RecipeIn(BaseModel):
    name: str
    workpiece_name: str
    note: Optional[str] = ""
    document_no: Optional[str] = "T2.298"
    publication_date: Optional[str] = "2025-05-09"
    revision_no: Optional[str] = "00"
    revision_date: Optional[str] = ""
    machine_code: Optional[str] = ""
    machine_type: Optional[str] = ""
    operation_no: Optional[str] = "20"
    prepared_by: Optional[str] = ""
    approved_by: Optional[str] = ""
    lines: List[RecipeLineIn]


class RecipeBindIn(BaseModel):
    machine_id: str
    request_id: Optional[str] = None

    @field_validator("request_id")
    @classmethod
    def valid_request_id(cls, value):
        if value is not None and not value.strip():
            raise ValueError("request_id boş olamaz")
        return value


class RecipeReturnItemIn(BaseModel):
    line_id: str
    quantity: float = Field(gt=0, allow_inf_nan=False)
    condition: str
    note: str = ""

    @field_validator("quantity", mode="before")
    @classmethod
    def valid_quantity(cls, value):
        from decimal import Decimal, InvalidOperation
        try:
            number = Decimal(str(value))
            if not number.is_finite() or number <= 0 or number != number.quantize(Decimal("0.000001")):
                raise ValueError("Miktar sonlu, pozitif ve en fazla 6 ondalık basamaklı olmalı")
        except InvalidOperation:
            raise ValueError("Geçersiz miktar")
        return value

    @field_validator("condition")
    @classmethod
    def valid_condition(cls, value):
        if value not in {"healthy", "broken", "scrap"}:
            raise ValueError("Geçersiz iade durumu")
        return value


class RecipeReturnIn(BaseModel):
    request_id: str = Field(min_length=1)
    execution_id: Optional[str] = None
    return_date: str = Field(default_factory=lambda: date.today().isoformat())
    note: str = ""
    items: List[RecipeReturnItemIn]

    @field_validator("request_id")
    @classmethod
    def valid_request_id(cls, value):
        if not value.strip():
            raise ValueError("request_id boş olamaz")
        return value

    @field_validator("return_date")
    @classmethod
    def valid_return_date(cls, value):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise ValueError("İade tarihi YYYY-MM-DD biçiminde olmalı")
        if parsed.isoformat() != value:
            raise ValueError("İade tarihi YYYY-MM-DD biçiminde olmalı")
        return value


class SupplierIn(BaseModel):
    name: str
    contact_person: Optional[str] = ""
    phone: Optional[str] = ""
    email: Optional[str] = ""
    address: Optional[str] = ""
    note: Optional[str] = ""


class OrderItemIn(BaseModel):
    kind: str = "product"  # product | toolholder
    product_id: Optional[str] = None
    toolholder_id: Optional[str] = None
    product_code: Optional[str] = ""
    product_name: Optional[str] = ""
    category: Optional[str] = "Diğer"
    unit: Optional[str] = "adet"
    quantity: float


class OrderIn(BaseModel):
    supplier_id: Optional[str] = ""
    delivery_date: Optional[str] = None  # ISO date "YYYY-MM-DD"
    note: Optional[str] = ""
    items: List[OrderItemIn]


class ReceiveItemIn(BaseModel):
    kind: str = "product"
    item_id: Optional[str] = None
    product_id: Optional[str] = None
    quantity: float


class ReceiveIn(BaseModel):
    items: List[ReceiveItemIn]
    supplier_id: Optional[str] = None


# ---------- Sample Data ----------
SAMPLE_PRODUCTS = [
    {"code": "YZK00001", "name": "Kesici Uç CNMG 120408", "category": "Kesici Uç", "unit": "adet", "min_stock": 20, "current_stock": 45, "location": "Raf A-1", "quality": "TiAlN", "brand": "Sandvik"},
    {"code": "YZK00002", "name": "Kesici Uç DNMG 150608", "category": "Kesici Uç", "unit": "adet", "min_stock": 15, "current_stock": 8, "location": "Raf A-2", "quality": "TiN", "brand": "Kennametal"},
    {"code": "YZK00003", "name": "HSS Matkap Ucu Ø8mm", "category": "Matkap", "unit": "adet", "min_stock": 25, "current_stock": 60, "location": "Raf B-1", "quality": "HSS", "brand": "Bosch"},
    {"code": "YZK00004", "name": "Karbür Matkap Ucu Ø10mm", "category": "Matkap", "unit": "adet", "min_stock": 10, "current_stock": 4, "location": "Raf B-2", "quality": "Karbür", "brand": "Guhring"},
    {"code": "YZK00005", "name": "Kater DCLNR 2525M-12", "category": "Kater", "unit": "adet", "min_stock": 3, "current_stock": 7, "location": "Dolap C", "quality": "", "brand": "Iscar"},
    {"code": "YZK00006", "name": "ER32 Pens Seti", "category": "Apparat", "unit": "set", "min_stock": 2, "current_stock": 3, "location": "Dolap D", "quality": "", "brand": "Regofix"},
    {"code": "YZK00007", "name": "Kumpas 0-150mm Dijital", "category": "Ölçüm Aleti", "unit": "adet", "min_stock": 5, "current_stock": 12, "location": "Dolap E", "quality": "", "brand": "Mitutoyo"},
    {"code": "YZK00008", "name": "Mikrometre 0-25mm", "category": "Ölçüm Aleti", "unit": "adet", "min_stock": 4, "current_stock": 2, "location": "Dolap E", "quality": "", "brand": "Mitutoyo"},
]

SAMPLE_PERSONNEL = [
    {"first_name": "Ahmet", "last_name": "Yılmaz", "department": "CNC Tornacı"},
    {"first_name": "Mehmet", "last_name": "Kaya", "department": "CNC Dik İşlemeci"},
    {"first_name": "Ali", "last_name": "Demir", "department": "CNC Tornacı"},
    {"first_name": "Ayşe", "last_name": "Öztürk", "department": "Üretim Mühendisi"},
    {"first_name": "Mustafa", "last_name": "Şahin", "department": "Taşlamacı"},
]

SAMPLE_MACHINES = [
    {"code": "T-01", "name": "Torna 01", "brand": "Mazak", "model": "Quick Turn 250", "type": "CNC Torna", "description": ""},
    {"code": "T-02", "name": "Torna 02", "brand": "Doosan", "model": "Puma 2600", "type": "CNC Torna", "description": ""},
    {"code": "F-01", "name": "Freze 01", "brand": "Haas", "model": "VF-2", "type": "CNC Freze / Dik İşleme", "description": "3 Eksen"},
    {"code": "F-02", "name": "Freze 02", "brand": "DMG Mori", "model": "DMU 50", "type": "CNC Freze / Dik İşleme", "description": "5 Eksen"},
]


@app.on_event("startup")
async def startup():
    """Başlangıç görevleri en fazla 20 sn sürebilir; veritabanı yavaşsa istekler asılı kalmasın."""
    try:
        await asyncio.wait_for(_startup_tasks(), timeout=20)
    except Exception as exc:  # pragma: no cover - savunma amaçlı
        logger.warning("Başlangıç görevleri tamamlanamadı: %s", exc)


async def _startup_tasks():
    await db.users.create_index("email", unique=True)
    await db.products.create_index("code", unique=True)
    # Drop obsolete unique index on personnel.reg_no if it exists (schema simplified — user removed sicil no)
    try:
        await db.personnel.drop_index("reg_no_1")
    except Exception:
        pass
    await db.machines.create_index("code", unique=True)
    await db.movements.create_index("created_at")
    await db.toolholder_movements.create_index("created_at")
    await db.sharpening_records.create_index("created_at")
    await db.sharpening_records.create_index("status")
    await db.tool_trials.create_index("trial_date")
    await db.tool_trials.create_index("comparison_name")
    await db.recipes.create_index("status")

    admin_email = os.environ.get("ADMIN_EMAIL", "").lower()
    admin_pw = os.environ.get("ADMIN_PASSWORD", "")
    admin_name = os.environ.get("ADMIN_NAME", "Admin")
    # Migration: any existing user without a role becomes 'viewer' (fail-safe: least privilege)
    await db.users.update_many({"role": {"$exists": False}}, {"$set": {"role": "viewer"}})
    # Migration: add optional diamond fields to legacy tool-holder cards without overwriting values.
    await db.toolholders.update_many(
        {"used_diamond_code": {"$exists": False}},
        {"$set": {"used_diamond_code": "", "diamond_image_url": ""}},
    )
    # Migration: add the new diamond-code fields to legacy product cards without overwriting existing values.
    await db.products.update_many(
        {"used_diamond_code": {"$exists": False}},
        {"$set": {"used_diamond_code": "", "diamond_image_url": ""}},
    )
    # Eski hurda kayıtları Kırılan Takım Kartı (T4.000) alanlarıyla uyumlanır (idempotent).
    try:
        await backfill_scrap_card_fields()
    except Exception as exc:
        logger.warning("Hurda kartı alanları güncellenemedi: %s", exc)
    if admin_email and admin_pw:
        existing = await db.users.find_one({"email": admin_email})
        if not existing:
            await db.users.insert_one({
                "id": new_id(), "email": admin_email, "name": admin_name,
                "password_hash": hash_password(admin_pw),
                "role": "admin",
                "created_at": now_utc().isoformat(),
            })
            logger.info(f"Admin seeded: {admin_email}")
        else:
            # Kullanıcı bir kez oluşturulduktan sonra şifresi ASLA ortam değişkeninden
            # geri yazılmaz; aksi hâlde her soğuk başlangıçta kullanıcının kendi
            # belirlediği şifre silinip eski ADMIN_PASSWORD'e dönülüyordu.
            update = {}
            if existing.get("role") != "admin":
                update["role"] = "admin"
            if not existing.get("password_hash"):
                update["password_hash"] = hash_password(admin_pw)
            if update:
                await db.users.update_one({"email": admin_email}, {"$set": update})

    if await db.products.count_documents({}) == 0:
        # Guard: only auto-seed sample data if never seeded before. After wipe-all
        # (or manual seed flag insert) sample data will NOT return on restart.
        seeded_marker = await db.settings.find_one({"key": "sample_seeded"})
        if not seeded_marker:
            for p in SAMPLE_PRODUCTS:
                await db.products.insert_one({**p, "id": new_id(), "created_at": now_utc().isoformat()})
            if await db.personnel.count_documents({}) == 0:
                for p in SAMPLE_PERSONNEL:
                    await db.personnel.insert_one({**p, "id": new_id(), "created_at": now_utc().isoformat()})
            if await db.machines.count_documents({}) == 0:
                for m in SAMPLE_MACHINES:
                    await db.machines.insert_one({**m, "id": new_id(), "created_at": now_utc().isoformat()})
            await db.settings.update_one({"key": "sample_seeded"},
                                         {"$set": {"key": "sample_seeded", "value": True,
                                                   "at": now_utc().isoformat()}},
                                         upsert=True)

    # Apply the supplied common image to all existing Parmak Freze products.
    parmak_image_path = ROOT_DIR / "assets" / "parmakfreze.jpg"
    if parmak_image_path.exists():
        image_data = base64.b64encode(parmak_image_path.read_bytes()).decode("ascii")
        image_url = f"data:image/jpeg;base64,{image_data}"
        matching = await db.products.find({}).to_list(5000)
        # Kategori alanı önceliklidir; boşluk/büyük-küçük harf farklarını tolere et.
        matched_ids = []
        for product in matching:
            category = _category_key(product.get("category", ""))
            searchable = _category_key(" ".join(str(product.get(k, "")) for k in ("name", "category", "brand")))
            if "parmak freze" in category or "parmak freze" in searchable:
                matched_ids.append(product["id"])
        if matched_ids:
            await db.products.update_many({"id": {"$in": matched_ids}}, {"$set": {"image_url": image_url}})
            logger.info(f"Parmak Freze görseli uygulandı: {len(matched_ids)} ürün")

    # Karbür Matkap kategorisindeki tüm ürünlere ortak görseli uygula.
    carbide_image_path = ROOT_DIR / "assets" / "karbur.jpg"
    if carbide_image_path.exists():
        carbide_data = base64.b64encode(carbide_image_path.read_bytes()).decode("ascii")
        carbide_url = f"data:image/jpeg;base64,{carbide_data}"
        carbide_products = await db.products.find({}).to_list(5000)
        carbide_ids = [
            product["id"] for product in carbide_products
            if "karbur matkap" in _category_key(product.get("category", ""))
        ]
        if carbide_ids:
            await db.products.update_many({"id": {"$in": carbide_ids}}, {"$set": {"image_url": carbide_url}})
            logger.info(f"Karbür Matkap görseli uygulandı: {len(carbide_ids)} ürün")

    # Kılavuz kategorisindeki tüm ürünlere ortak görseli uygula.
    guide_image_path = ROOT_DIR / "assets" / "kilavuz.jpg"
    if guide_image_path.exists():
        guide_data = base64.b64encode(guide_image_path.read_bytes()).decode("ascii")
        guide_url = f"data:image/jpeg;base64,{guide_data}"
        guide_products = await db.products.find({}).to_list(5000)
        guide_ids = [
            product["id"] for product in guide_products
            if "kilavuz" in _category_key(product.get("category", ""))
        ]
        if guide_ids:
            await db.products.update_many({"id": {"$in": guide_ids}}, {"$set": {"image_url": guide_url}})
            logger.info(f"Kılavuz görseli uygulandı: {len(guide_ids)} ürün")


@app.on_event("shutdown")
async def shutdown():
    client.close()


async def send_critical_stock_email(product: dict):
    if not EMAIL_KEY or not OWNER_EMAIL:
        return
    subject = f"[Kritik Stok] {product['name']} minimum seviyenin altına düştü"
    html = f"""
    <table width="100%" style="font-family: Arial, sans-serif; background:#0f172a; color:#f8fafc; padding:24px; border-radius:12px;">
      <tr><td>
        <h2 style="color:#f87171; margin:0 0 12px 0;">Kritik Stok Uyarısı</h2>
        <p style="color:#cbd5e1; font-size:14px;">Aşağıdaki ürün minimum stok seviyesinin altına düştü.</p>
        <table style="width:100%; border-collapse:collapse; background:#1e293b; border-radius:8px; margin-top:16px;">
          <tr><td style="padding:12px; color:#94a3b8;">Ürün Kodu</td><td style="padding:12px; font-weight:bold;">{product['code']}</td></tr>
          <tr><td style="padding:12px; color:#94a3b8;">Ürün Adı</td><td style="padding:12px; font-weight:bold;">{product['name']}</td></tr>
          <tr><td style="padding:12px; color:#94a3b8;">Kategori</td><td style="padding:12px;">{product['category']}</td></tr>
          <tr><td style="padding:12px; color:#94a3b8;">Mevcut Stok</td><td style="padding:12px; color:#f87171; font-weight:bold;">{product['current_stock']} {product['unit']}</td></tr>
          <tr><td style="padding:12px; color:#94a3b8;">Minimum Stok</td><td style="padding:12px;">{product['min_stock']} {product['unit']}</td></tr>
        </table>
        <p style="color:#94a3b8; font-size:12px; margin-top:24px;">CNC Takımhane Stok Takip Sistemi</p>
      </td></tr>
    </table>
    """
    if not await send_email_resend(OWNER_EMAIL, subject, html):
        logger.error("Kritik stok e-posta gönderilemedi")


# ---------- Auth ----------
@api.post("/auth/register")
async def register(body: RegisterIn, response: Response):
    email = body.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Bu e-posta zaten kayıtlı")
    uid = new_id()
    # Newly registered users are viewers by default — only admin (seeded via env) can mutate data.
    await db.users.insert_one({
        "id": uid, "email": email, "name": body.name,
        "password_hash": hash_password(body.password),
        "role": "viewer",
        "created_at": now_utc().isoformat(),
    })
    token = create_access_token(uid, email)
    set_auth_cookie(response, token)
    return {"user": {"id": uid, "email": email, "name": body.name, "role": "viewer"}, "access_token": token}


@api.post("/auth/login")
async def login(body: LoginIn, response: Response):
    email = body.email.lower()
    user = await db.users.find_one({"email": email})
    if not user or not verify_password(body.password, user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="E-posta veya şifre hatalı")
    token = create_access_token(user["id"], email)
    set_auth_cookie(response, token)
    role = user.get("role") or "viewer"
    return {"user": {"id": user["id"], "email": email, "name": user["name"], "role": role},
            "access_token": token}


@api.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie("access_token", path="/")
    return {"ok": True}


# ---------- Password reset ----------
import secrets, hashlib


def _hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


async def send_password_reset_email(to_email: str, reset_url: str, user_name: str):
    if not RESEND_API_KEY:
        logger.warning("RESEND_API_KEY not configured — cannot send password reset")
        return False
    subject = "Yazkan Döküm Takımhane — Şifre Sıfırlama"
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width:560px; margin:0 auto; background:#0f172a; color:#f8fafc; padding:32px; border-radius:12px;">
      <h2 style="color:#60a5fa; margin:0 0 8px 0;">Şifre Sıfırlama</h2>
      <p style="color:#cbd5e1; font-size:14px;">Merhaba <strong>{user_name}</strong>,</p>
      <p style="color:#cbd5e1; font-size:14px;">Yazkan Döküm Takımhane sisteminde şifre sıfırlama talebinde bulundunuz. Yeni bir şifre belirlemek için aşağıdaki bağlantıya tıklayın:</p>
      <p style="margin:28px 0;">
        <a href="{reset_url}" style="display:inline-block; padding:14px 24px; background:#2563eb; color:#fff; text-decoration:none; border-radius:8px; font-weight:bold;">Şifreyi Sıfırla</a>
      </p>
      <p style="color:#94a3b8; font-size:12px;">Bu bağlantı 1 saat içinde geçerliliğini yitirir. Talep sizin tarafınızdan yapılmadıysa bu e-postayı yok sayabilirsiniz.</p>
      <p style="color:#64748b; font-size:11px; margin-top:24px; word-break:break-all;">Bağlantı çalışmıyorsa: {reset_url}</p>
    </div>
    """
    payload = {"from": f"{EMAIL_FROM_NAME} <onboarding@resend.dev>", "to": [to_email], "subject": subject, "html": html}
    # Resend test göndericisi yalnızca hesap sahibinin adresine teslim edebiliyor;
    # kayıtlı adres reddedilirse yönetici adresine (OWNER_EMAIL) tekrar denenir.
    recipients = [to_email]
    if OWNER_EMAIL and OWNER_EMAIL.lower() != to_email.lower():
        recipients.append(OWNER_EMAIL)

    async with httpx.AsyncClient(timeout=15) as c:
        for rcpt in recipients:
            payload["to"] = [rcpt]
            try:
                r = await c.post("https://api.resend.com/emails",
                     headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
                     json=payload)
                if r.status_code < 400:
                    logger.info(f"Password reset email sent to {rcpt}")
                    return True
                logger.error(f"Password reset email to {rcpt} failed: {r.status_code} {r.text[:200]}")
            except Exception as e:
                logger.error(f"Password reset email to {rcpt} failed: {e}")
    return False


@api.post("/auth/forgot-password")
async def forgot_password(body: ForgotPasswordIn):
    email = body.email.lower()
    user = await db.users.find_one({"email": email})
    # Always return the same response — don't leak whether the email exists
    if user:
        raw_token = secrets.token_urlsafe(32)
        await db.password_resets.insert_one({
            "id": new_id(),
            "user_id": user["id"],
            "email": email,
            "token_hash": _hash_token(raw_token),
            "expires_at": (now_utc() + timedelta(hours=1)).isoformat(),
            "used": False,
            "created_at": now_utc().isoformat(),
        })
        app_url = os.environ.get("APP_URL", "").rstrip("/")
        reset_url = f"{app_url}/sifre-sifirla?token={raw_token}"
        await send_password_reset_email(email, reset_url, user.get("name", email))
    return {"ok": True, "message": "Eğer bu e-posta sistemde kayıtlıysa, şifre sıfırlama bağlantısı gönderildi."}


@api.post("/auth/reset-password")
async def reset_password(body: ResetPasswordIn):
    if not body.token:
        raise HTTPException(status_code=400, detail="Token gerekli")
    token_hash = _hash_token(body.token)
    rec = await db.password_resets.find_one({"token_hash": token_hash, "used": False})
    if not rec:
        raise HTTPException(status_code=400, detail="Geçersiz veya kullanılmış bağlantı")
    try:
        expires = datetime.fromisoformat(rec["expires_at"])
    except Exception:
        raise HTTPException(status_code=400, detail="Bağlantı geçersiz")
    if now_utc() > expires:
        raise HTTPException(status_code=400, detail="Bağlantının süresi dolmuş, tekrar talep edin")
    user = await db.users.find_one({"id": rec["user_id"]})
    if not user:
        raise HTTPException(status_code=400, detail="Kullanıcı bulunamadı")
    await db.users.update_one({"id": user["id"]},
                              {"$set": {"password_hash": hash_password(body.new_password)}})
    await db.password_resets.update_one({"id": rec["id"]},
                                        {"$set": {"used": True, "used_at": now_utc().isoformat()}})
    return {"ok": True, "message": "Şifreniz güncellendi. Yeni şifrenizle giriş yapabilirsiniz."}


@api.get("/auth/me")
async def me(user=Depends(get_current_user)):
    return user


@api.post("/auth/change-password")
async def change_password(body: ChangePasswordIn, user=Depends(get_current_user)):
    """Giriş yapmış kullanıcı kendi şifresini değiştirir."""
    current = await db.users.find_one({"id": user["id"]})
    if not current or not verify_password(body.current_password, current.get("password_hash", "")):
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı")
    if body.current_password == body.new_password:
        raise HTTPException(status_code=400, detail="Yeni şifre eskisiyle aynı olamaz")
    await db.users.update_one({"id": user["id"]},
                              {"$set": {"password_hash": hash_password(body.new_password)}})
    return {"ok": True, "message": "Şifreniz güncellendi"}


class AdminResetPasswordIn(BaseModel):
    user_id: str
    new_password: str = Field(min_length=6)


@api.get("/admin/users")
async def admin_list_users(user=Depends(require_admin)):
    return await db.users.find(
        {}, {"_id": 0, "password_hash": 0}
    ).sort("name", 1).to_list(1000)

@api.post("/admin/users/reset-password")
async def admin_reset_user_password(body: AdminResetPasswordIn, user=Depends(require_admin)):
    target = await db.users.find_one({"id": body.user_id})
    if not target:
        raise HTTPException(status_code=404, detail="Kullanıcı bulunamadı")
    if target.get("role") == "admin" and target.get("id") != user.get("id"):
        raise HTTPException(status_code=403, detail="Başka bir yöneticinin şifresi bu ekrandan değiştirilemez")
    await db.users.update_one(
        {"id": body.user_id},
        {"$set": {"password_hash": hash_password(body.new_password)}}
    )
    return {"ok": True, "message": "Kullanıcı şifresi güncellendi"}

# ---------- Critical (define BEFORE /products/{pid} routes) ----------
@api.get("/products/critical")
async def critical_products(user=Depends(get_current_user)):
    docs = await db.products.find({}, {"_id": 0}).to_list(2000)
    return [d for d in docs if d.get("current_stock", 0) <= d.get("min_stock", 0)]


async def _next_product_code() -> str:
    import re
    docs = await db.products.find({"code": {"$regex": r"^YZK\d+$"}}, {"code": 1}).to_list(50000)
    max_n = 0
    for d in docs:
        m = re.match(r"^YZK(\d+)$", d.get("code", ""))
        if m:
            n = int(m.group(1))
            if n > max_n:
                max_n = n
    return f"YZK{max_n + 1:05d}"


# ---------- Image upload ----------
@api.post("/images/upload")
async def upload_image(file: UploadFile = File(...), user=Depends(require_admin)):
    allowed = {"image/jpeg", "image/png", "image/webp"}
    content_type = file.content_type or mimetypes.guess_type(file.filename or "")[0] or ""
    if content_type not in allowed:
        raise HTTPException(status_code=400, detail="Sadece JPG, PNG veya WEBP görsel yükleyebilirsiniz")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Görsel boyutu en fazla 5 MB olabilir")
    encoded = base64.b64encode(content).decode("ascii")
    return {"image_url": f"data:{content_type};base64,{encoded}", "filename": file.filename or "gorsel"}


# ---------- Kategori görselleri (Ürünler sayfası kategori kartları) ----------
@api.get("/category-images")
async def list_category_images(user=Depends(get_current_user)):
    docs = await db.category_images.find({}, {"_id": 0}).to_list(300)
    return {"items": [{"category": d.get("category", ""), "image_url": d.get("image_url", "")}
                      for d in docs if d.get("image_url")]}


@api.post("/category-images")
async def save_category_image(body: dict, user=Depends(require_admin)):
    category = str(body.get("category") or "").strip()
    image_url = str(body.get("image_url") or "").strip()
    if not category:
        raise HTTPException(status_code=400, detail="Kategori adı gerekli")
    if not image_url.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Geçersiz görsel verisi")
    if len(image_url) > 1_400_000:
        raise HTTPException(status_code=400, detail="Görsel çok büyük. Lütfen daha küçük bir görsel seçin")
    await db.category_images.update_one(
        {"category": category},
        {"$set": {"category": category, "image_url": image_url,
                  "updated_at": now_utc().isoformat(), "updated_by": user.get("email", "")}},
        upsert=True,
    )
    return {"ok": True, "category": category}


@api.delete("/category-images")
async def delete_category_image(category: str, user=Depends(require_admin)):
    result = await db.category_images.delete_one({"category": category.strip()})
    return {"ok": True, "deleted": result.deleted_count}


# ---------- Kategoriler (Ürünler sayfası kategori grupları) ----------
def _clean_category_name(value) -> str:
    return " ".join(str(value or "").split())


# ---------- Takım tutucu tipleri (Takım Tutucular sayfası slot görselleri) ----------
@api.get("/toolholder-type-images")
async def list_toolholder_type_images(user=Depends(get_current_user)):
    docs = await db.toolholder_type_images.find({}, {"_id": 0}).to_list(500)
    return {"items": [{"type_key": d.get("type_key", ""), "type_name": d.get("type_name", ""),
                       "image_url": d.get("image_url", "")} for d in docs if d.get("image_url")]}


@api.post("/toolholder-type-images")
async def save_toolholder_type_image(body: dict, user=Depends(require_admin)):
    type_key = str(body.get("type_key") or "").strip()
    type_name = str(body.get("type_name") or "").strip()
    image_url = str(body.get("image_url") or "").strip()
    if not type_key:
        raise HTTPException(status_code=400, detail="Tip bilgisi gerekli")
    if not image_url.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Geçersiz görsel verisi")
    if len(image_url) > 1_400_000:
        raise HTTPException(status_code=400, detail="Görsel çok büyük. Lütfen daha küçük bir görsel seçin")
    await db.toolholder_type_images.update_one(
        {"type_key": type_key},
        {"$set": {"type_key": type_key, "type_name": type_name, "image_url": image_url,
                  "updated_at": now_utc().isoformat(), "updated_by": user.get("email", "")}},
        upsert=True,
    )
    return {"ok": True, "type_key": type_key}


@api.delete("/toolholder-type-images")
async def delete_toolholder_type_image(type_key: str, user=Depends(require_admin)):
    result = await db.toolholder_type_images.delete_one({"type_key": type_key.strip()})
    return {"ok": True, "deleted": result.deleted_count}


@api.get("/categories")
async def list_categories(user=Depends(get_current_user)):
    docs = await db.categories.find({}, {"_id": 0, "name": 1}).to_list(500)
    names = {_clean_category_name(d.get("name")) for d in docs}
    names.discard("")
    return {"items": sorted(names, key=lambda s: s.casefold())}


@api.post("/categories")
async def add_category(body: dict, user=Depends(require_admin)):
    name = _clean_category_name(body.get("name"))
    if not name:
        raise HTTPException(status_code=400, detail="Kategori adı gerekli")
    if len(name) > 60:
        raise HTTPException(status_code=400, detail="Kategori adı en fazla 60 karakter olabilir")
    docs = await db.categories.find({}, {"_id": 0, "name": 1}).to_list(500)
    for d in docs:
        if _clean_category_name(d.get("name")).casefold() == name.casefold():
            return {"ok": True, "name": _clean_category_name(d.get("name")), "created": False}
    await db.categories.insert_one({
        "name": name,
        "created_at": now_utc().isoformat(),
        "created_by": user.get("email", ""),
    })
    return {"ok": True, "name": name, "created": True}


@api.delete("/categories")
async def delete_category(name: str, user=Depends(require_admin)):
    name = _clean_category_name(name)
    if not name:
        raise HTTPException(status_code=400, detail="Kategori adı gerekli")
    used = await db.products.count_documents({"category": name})
    if used:
        raise HTTPException(status_code=400, detail=f"Bu kategoride {used} ürün var. Önce ürünlerin kategorisini değiştirin.")
    result = await db.categories.delete_many({"name": name})
    await db.category_images.delete_one({"category": name})
    return {"ok": True, "deleted": result.deleted_count}


# ---------- Products ----------
@api.post("/products/apply-category-image")
async def apply_category_image(body: dict, user=Depends(require_admin)):
    category_key = _category_key(body.get("category", ""))
    asset_map = {
        "kilavuz": ("kilavuz", "kilavuz.jpg"),
        "t line matkap": ("t line matkap", "tline.jpg"),
    }
    if category_key not in asset_map:
        raise HTTPException(status_code=400, detail="Desteklenmeyen kategori görseli")
    category_match, asset_name = asset_map[category_key]
    image_path = ROOT_DIR / "assets" / asset_name
    if not image_path.exists():
        raise HTTPException(status_code=500, detail="Kılavuz görseli sunucuda bulunamadı")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    image_url = f"data:image/jpeg;base64,{encoded}"
    products = await db.products.find({}, {"id": 1, "category": 1, "image_url": 1}).to_list(5000)
    ids = [
        p.get("id") for p in products
        if p.get("id")
        and category_match in _category_key(p.get("category", ""))
        and not p.get("image_url")
    ]
    if ids:
        result = await db.products.update_many({"id": {"$in": ids}}, {"$set": {"image_url": image_url}})
        return {"ok": True, "updated": result.modified_count, "matched": len(ids)}
    return {"ok": True, "updated": 0, "matched": 0}


# ---------- Ürün görsel önizlemeleri ----------
IMAGE_THUMB_PAIRS = (("image_url", "thumb"), ("image_url_2", "thumb_2"), ("diamond_image_url", "diamond_thumb"))


def _thumb_data_url(value: str, size: int = 128, quality: int = 68) -> str:
    """data:image/... değerinden 128 px JPEG önizleme üretir. Üretilemezse boş döner."""
    text = str(value or "")
    if not text.startswith("data:image/"):
        return ""
    try:
        _, b64 = text.split(",", 1)
        raw = base64.b64decode(b64)
        with PILImage.open(io.BytesIO(raw)) as img:
            img = img.convert("RGB")
            img.thumbnail((size, size))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=quality, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    except Exception:
        return ""


def _attach_thumbs(data: dict, only: set | None = None) -> dict:
    """Görsel alanları yazılırken önizlemelerini de aynı kayıtta üretir."""
    for src, dst in IMAGE_THUMB_PAIRS:
        if only is not None and src not in only:
            continue
        if src in data:
            data[dst] = _thumb_data_url(data.get(src) or "")
    return data


@api.get("/products")
async def list_products(user=Depends(get_current_user)):
    # Görsel kategori migration'ları startup sırasında bir kez çalışır.
    # Listeleme endpoint'inde tekrar tekrar dosya okuyup toplu update yapmak,
    # her sayfa açılışını gereksiz yere yavaşlatır; bu sıcak yolda yalnızca okuma yapıyoruz.
    # Liste yükü küçük kalsın: tam görseller yerine 128 px önizlemeler döner.
    # Tam görsel yalnızca düzenleme ekranında ve Excel'e aktarımda istenir.
    products = await db.products.find(
        {}, {"_id": 0, "image_url": 0, "image_url_2": 0, "diamond_image_url": 0}
    ).sort("code", 1).to_list(2000)
    sharpening_totals = {}
    open_records = await db.sharpening_records.find({"status": {"$in": ["sent", "partial"]}}, {"_id": 0, "product_id": 1, "quantity": 1, "returned_quantity": 1, "remaining_quantity": 1}).to_list(5000)
    for record in open_records:
        remaining = record.get("remaining_quantity")
        if remaining is None:
            remaining = float(record.get("quantity", 0)) - float(record.get("returned_quantity", 0))
        if float(remaining or 0) > 0:
            product_id = record.get("product_id")
            sharpening_totals[product_id] = sharpening_totals.get(product_id, 0) + float(remaining)
    for product in products:
        product["in_sharpening"] = round(sharpening_totals.get(product.get("id"), 0), 6)
        product["image_url"] = product.pop("thumb", "") or ""
        product["image_url_2"] = product.pop("thumb_2", "") or ""
        product["diamond_image_url"] = product.pop("diamond_thumb", "") or ""
    # Güvenlik ağı: önizlemesi üretilmemiş eski kayıtlarda küçük görsel doğrudan kullanılır.
    missing = [p.get("id") for p in products if not p.get("image_url")]
    if missing:
        fallback = await db.products.find(
            {"id": {"$in": missing[:200]}, "thumb": {"$in": [None, ""]},
             "image_url": {"$nin": [None, ""]},
             "$expr": {"$lt": [{"$strLenCP": "$image_url"}, 45000]}},
            {"_id": 0, "id": 1, "image_url": 1, "image_url_2": 1},
        ).to_list(200)
        fallback_map = {row["id"]: row for row in fallback}
        for product in products:
            row = fallback_map.get(product.get("id"))
            if not row:
                continue
            if not product.get("image_url"):
                product["image_url"] = row.get("image_url") or ""
            if not product.get("image_url_2"):
                product["image_url_2"] = row.get("image_url_2") or ""
    return products


@api.get("/products-images")
async def product_full_images(ids: str = "", user=Depends(get_current_user)):
    """Excel'e resimli aktarım için toplu tam görsel (en fazla 60 ürün)."""
    id_list = [item for item in ids.split(",") if item.strip()][:60]
    if not id_list:
        return {"items": []}
    docs = await db.products.find(
        {"id": {"$in": id_list}},
        {"_id": 0, "id": 1, "image_url": 1, "image_url_2": 1, "diamond_image_url": 1},
    ).to_list(60)
    return {"items": docs}


@api.get("/products/{pid}/images")
async def product_images(pid: str, user=Depends(get_current_user)):
    doc = await db.products.find_one(
        {"id": pid}, {"_id": 0, "image_url": 1, "image_url_2": 1, "diamond_image_url": 1}
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    return {key: doc.get(key, "") or "" for key in ("image_url", "image_url_2", "diamond_image_url")}


@api.post("/products")
async def create_product(body: ProductIn, user=Depends(require_admin)):
    data = body.model_dump()
    code = (data.get("code") or "").strip()
    if not code:
        code = await _next_product_code()
    if await db.products.find_one({"code": code}):
        raise HTTPException(status_code=400, detail="Bu ürün kodu zaten mevcut")
    data["code"] = code
    _attach_thumbs(data)
    doc = {**data, "id": new_id(), "created_at": now_utc().isoformat()}
    await db.products.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/products/{pid}")
async def update_product(pid: str, body: ProductIn, user=Depends(require_admin)):
    existing = await db.products.find_one({"id": pid})
    if not existing:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    # Yalnızca gönderilen alanlar güncellenir; gönderilmeyen (ör. büyük görseller) korunur.
    data = body.model_dump(exclude_unset=True)
    code = (data.get("code") or existing["code"]).strip()
    if code != existing["code"] and await db.products.find_one({"code": code}):
        raise HTTPException(status_code=400, detail="Bu ürün kodu zaten mevcut")
    data["code"] = code
    _attach_thumbs(data, only=set(data.keys()))
    await db.products.update_one({"id": pid}, {"$set": data})
    return await db.products.find_one({"id": pid}, {"_id": 0})


@api.post("/products/{pid}/cutting-data")
async def save_product_cutting_data(pid: str, body: dict, user=Depends(require_admin)):
    """Reçete satırında girilen kesme hızı / devir / ilerleme, ürün kartında boşsa doldurulur.

    Ürün kartında dolu olan değer asla ezilmez; yalnızca eksik alanlar tamamlanır.
    """
    product = await db.products.find_one({"id": pid}, {"_id": 0})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    updates = {}
    for key in ("cutting_speed", "spindle_speed", "feed_rate"):
        value = str(body.get(key) or "").strip()
        if not value:
            continue
        if str(product.get(key) or "").strip():
            continue
        updates[key] = value
    if updates:
        updates["updated_at"] = now_utc().isoformat()
        await db.products.update_one({"id": pid}, {"$set": updates})
        updates.pop("updated_at", None)
    return {"ok": True, "updated": updates, "product_id": pid}


@api.post("/products/{pid}/quick-stock")
async def quick_stock_adjustment(pid: str, body: QuickStockAdjustmentIn, user=Depends(require_admin)):
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    if body.direction not in {"in", "out"}:
        raise HTTPException(status_code=400, detail="Geçersiz stok yönü")
    product = await db.products.find_one({"id": pid})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    current = float(product.get("current_stock", 0))
    delta = body.quantity if body.direction == "in" else -body.quantity
    new_stock = round(current + delta, 6)
    movement = {
        "id": new_id(), "type": "quick_in" if body.direction == "in" else "quick_out",
        "product_id": product["id"], "product_code": product.get("code", ""),
        "product_name": product.get("name", ""), "quantity": body.quantity,
        "unit_price": 0, "total": 0, "note": body.note or "Ürünler sayfası hızlı stok işlemi",
        "user_id": user["id"], "user_name": user["name"], "created_at": now_utc().isoformat(),
        "stock_before": current, "stock_after": new_stock, "stock_went_negative": new_stock < 0,
    }
    await db.products.update_one({"id": pid}, {"$set": {"current_stock": new_stock}})
    await db.movements.insert_one(movement)
    return {"ok": True, "new_stock": new_stock, "previous_stock": current, "negative": new_stock < 0, "movement": clean(movement)}


@api.delete("/products/{pid}")
async def delete_product(pid: str, user=Depends(require_admin)):
    r = await db.products.delete_one({"id": pid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    return {"ok": True}


# ---------- Personnel ----------
@api.get("/personnel")
async def list_personnel(user=Depends(get_current_user)):
    return await db.personnel.find({}, {"_id": 0}).sort("first_name", 1).to_list(2000)


@api.post("/personnel")
async def create_personnel(body: PersonnelIn, user=Depends(require_admin)):
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat()}
    await db.personnel.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/personnel/{pid}")
async def update_personnel(pid: str, body: PersonnelIn, user=Depends(require_admin)):
    existing = await db.personnel.find_one({"id": pid})
    if not existing:
        raise HTTPException(status_code=404, detail="Personel bulunamadı")
    await db.personnel.update_one({"id": pid}, {"$set": body.model_dump()})
    return await db.personnel.find_one({"id": pid}, {"_id": 0})


@api.delete("/personnel/{pid}")
async def delete_personnel(pid: str, user=Depends(require_admin)):
    r = await db.personnel.delete_one({"id": pid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Personel bulunamadı")
    return {"ok": True}


@api.get("/personnel/import/template")
async def personnel_import_template(user=Depends(get_current_user)):
    wb = Workbook(); ws = wb.active; ws.title = "Personel"
    ws.append(["first_name", "last_name", "department", "image_url"])
    ws.append(["Örnek", "Personel", "CNC Tornacı", ""])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="personel_sablonu.xlsx"'})


@api.post("/personnel/import")
async def personnel_import(file: UploadFile = File(...), commit: bool = False, user=Depends(require_admin)):
    if not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Sadece .xlsx dosyası yükleyin")
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(await file.read()), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Excel dosyası okunamadı")
    rows = list(wb.active.iter_rows(values_only=True))
    if len(rows) < 2: raise HTTPException(status_code=400, detail="Dosyada veri yok")
    header = [str(c).strip().lower() if c else "" for c in rows[0]]; idx = {h: i for i, h in enumerate(header) if h}
    if "first_name" not in idx or "last_name" not in idx: raise HTTPException(status_code=400, detail="first_name ve last_name zorunludur")
    def get(row, key):
        i = idx.get(key); return "" if i is None or i >= len(row) or row[i] is None else str(row[i]).strip()
    preview = []
    for row_num, row in enumerate(rows[1:], 2):
        first, last = get(row, "first_name"), get(row, "last_name")
        if not first or not last: preview.append({"row": row_num, "action": "skip", "error": "Ad ve soyad zorunludur"}); continue
        d = {"first_name": first, "last_name": last, "department": get(row, "department"), "image_url": get(row, "image_url")}
        existing = await db.personnel.find_one({"first_name": first, "last_name": last})
        preview.append({"row": row_num, "action": "update" if existing else "create", "data": d})
    if not commit: return {"committed": False, "preview": preview}
    created = updated = 0
    for item in preview:
        if item["action"] == "skip": continue
        d = item["data"]
        if item["action"] == "create": await db.personnel.insert_one({**d, "id": new_id(), "created_at": now_utc().isoformat()}); created += 1
        else: await db.personnel.update_one({"first_name": d["first_name"], "last_name": d["last_name"]}, {"$set": d}); updated += 1
    return {"committed": True, "created": created, "updated": updated, "preview": preview}


# ---------- Machines ----------
@api.get("/machines")
async def list_machines(user=Depends(get_current_user)):
    return await db.machines.find({}, {"_id": 0}).sort("code", 1).to_list(2000)


@api.post("/machines")
async def create_machine(body: MachineIn, user=Depends(require_admin)):
    if await db.machines.find_one({"code": body.code}):
        raise HTTPException(status_code=400, detail="Bu tezgah kodu zaten mevcut")
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat()}
    await db.machines.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/machines/{mid}")
async def update_machine(mid: str, body: MachineIn, user=Depends(require_admin)):
    existing = await db.machines.find_one({"id": mid})
    if not existing:
        raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
    if body.code != existing["code"] and await db.machines.find_one({"code": body.code}):
        raise HTTPException(status_code=400, detail="Bu tezgah kodu zaten mevcut")
    await db.machines.update_one({"id": mid}, {"$set": body.model_dump()})
    return await db.machines.find_one({"id": mid}, {"_id": 0})


@api.delete("/machines/{mid}")
async def delete_machine(mid: str, user=Depends(require_admin)):
    r = await db.machines.delete_one({"id": mid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
    return {"ok": True}


# ---------- Stock movements ----------
@api.post("/stock/in")
async def stock_in(body: StockInIn, user=Depends(require_admin)):
    product = await db.products.find_one({"id": body.product_id})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    new_stock = product["current_stock"] + body.quantity
    await db.products.update_one({"id": body.product_id}, {"$set": {"current_stock": new_stock}})
    movement = {
        "id": new_id(), "type": "in", "product_id": product["id"],
        "product_code": product["code"], "product_name": product["name"],
        "quantity": body.quantity, "unit_price": 0, "total": 0,
        "supplier": body.supplier or "", "supplier_id": body.supplier_id or "", "note": body.note or "",
        "user_id": user["id"], "user_name": user["name"],
        "created_at": now_utc().isoformat(),
        "transaction_date": body.transaction_date or now_utc().date().isoformat(),
    }
    await db.movements.insert_one(movement)
    return {"ok": True, "new_stock": new_stock, "movement": clean(movement)}


@api.post("/stock/out")
async def stock_out(body: StockOutIn, user=Depends(require_admin)):
    product = await db.products.find_one({"id": body.product_id})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    # Stok yetersizse çıkış engellenmez: bakiye eksiye düşer ve yanlış sayılan stok görünür olur.
    previous_stock = float(product.get("current_stock") or 0)
    personnel = await db.personnel.find_one({"id": body.personnel_id})
    if not personnel:
        raise HTTPException(status_code=404, detail="Personel bulunamadı")
    machine = await db.machines.find_one({"id": body.machine_id})
    if not machine:
        raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
    toolholder = None
    if body.toolholder_id:
        toolholder = await db.toolholders.find_one({"id": body.toolholder_id})
        if not toolholder:
            raise HTTPException(status_code=404, detail="Takım tutucu bulunamadı")
    new_stock = round(previous_stock - body.quantity, 6)
    await db.products.update_one({"id": body.product_id}, {"$set": {"current_stock": new_stock}})
    movement = {
        "id": new_id(), "type": "out", "product_id": product["id"],
        "product_code": product["code"], "product_name": product["name"],
        "quantity": body.quantity, "unit_price": 0, "total": 0,
        "personnel_id": personnel["id"],
        "personnel_name": f"{personnel['first_name']} {personnel['last_name']}",
        "machine_id": machine["id"], "machine_code": machine.get("code", ""), "machine_name": machine["name"],
        "toolholder_id": toolholder.get("id", "") if toolholder else "",
        "toolholder_code": toolholder.get("code", "") if toolholder else "",
        "toolholder_name": toolholder.get("name", "") if toolholder else "",
        "toolholder_brand": toolholder.get("brand", "") if toolholder else "",
        "exit_reason": body.exit_reason.strip() or "İşleme için verilen",
        "movement_purpose": body.exit_reason.strip() or "İşleme için verilen",
        "note": body.note or "",
        "production_product": body.production_product or "",
        "user_id": user["id"], "user_name": user["name"],
        "created_at": now_utc().isoformat(),
        "transaction_date": body.transaction_date or now_utc().date().isoformat(),
        "stock_before": previous_stock, "stock_after": new_stock,
        "stock_went_negative": new_stock < 0,
    }
    await db.movements.insert_one(movement)
    critical = new_stock <= product["min_stock"]
    # Kritik stok e-postası kullanıcı isteği üzerine devre dışı — bilgi sadece Ana Panel'de görünür.
    return {
        "ok": True,
        "new_stock": new_stock,
        "previous_stock": previous_stock,
        "negative": new_stock < 0,
        "shortage": max(0, round(-new_stock, 6)),
        "movement": clean(movement),
        "critical": critical,
    }


@api.get("/stock/out/form-excel")
async def stock_out_form_excel(rows: int = 30, user=Depends(get_current_user)):
    """Elle doldurulup çıktısı alınacak boş stok çıkış formu (A4 yatay)."""
    rows = max(5, min(int(rows or 30), 60))
    products, personnel, machines, toolholders = await asyncio.gather(
        # Atlas M0'da büyük dokümanlarda sunucu tarafı sıralama bellek sınırına takılıyor;
        # küçük projeksiyonla çekip Python tarafında sıralıyoruz.
        db.products.find({}, {"_id": 0, "code": 1, "name": 1, "category": 1, "brand": 1, "unit": 1, "current_stock": 1}).to_list(5000),
        db.personnel.find({}, {"_id": 0, "first_name": 1, "last_name": 1, "department": 1}).sort("first_name", 1).to_list(2000),
        db.machines.find({}, {"_id": 0, "code": 1, "name": 1}).sort("code", 1).to_list(2000),
        db.toolholders.find({}, {"_id": 0, "code": 1, "name": 1, "brand": 1, "current_stock": 1}).sort("code", 1).to_list(2000),
    )
    products.sort(key=lambda p: (str(p.get("category") or ""), str(p.get("code") or "")))
    buf = build_stock_out_form(products, personnel, machines, toolholders, rows=rows)
    fname = f"stok-cikis-formu-{now_utc().date().isoformat()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@api.get("/movements")
async def list_movements(
    user=Depends(get_current_user),
    type: Optional[str] = None,
    product_id: Optional[str] = None,
    personnel_id: Optional[str] = None,
    machine_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = 500,
):
    q = {}
    if type:
        q["type"] = type
    if product_id:
        q["product_id"] = product_id
    if personnel_id:
        q["personnel_id"] = personnel_id
    if machine_id:
        q["machine_id"] = machine_id
    if date_from or date_to:
        date_query = {}
        if date_from:
            date_query["$gte"] = date_from
        if date_to:
            date_query["$lte"] = date_to
        q["$or"] = [
            {"transaction_date": date_query},
            {"transaction_date": {"$exists": False}, "created_at": {"$gte": date_from or "", "$lte": (date_to + "T23:59:59") if date_to else "9999-12-31T23:59:59"}},
        ]
    # Filtreleme yapılmadan önce yeterli sayıda hareket alıyoruz; aksi halde
    # mükerrer satır ilk limit içinde kalıp bileme filtresine ulaşamayabilir.
    movements = await db.movements.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)

    # Sipariş sonradan tamamen kapatılmışsa önceki kısmi teslim hareketleri de
    # kullanıcıya kısmi görünmemeli; kapalı siparişin tüm girişleri tam teslimdir.
    order_ids = list({m.get("order_id") for m in movements if m.get("order_id")})
    if order_ids:
        closed_orders = await db.orders.find({"id": {"$in": order_ids}, "status": "closed"}, {"_id": 0, "id": 1}).to_list(len(order_ids))
        closed_ids = {o["id"] for o in closed_orders}
        for movement in movements:
            if movement.get("order_id") in closed_ids:
                movement["delivery_status"] = "full"
                movement["note"] = f"Sipariş #{movement['order_id'][:8]} tam teslim alındı"

    # Bileme giden/gelen kayıtları yalnızca Bileme sayfasında ve genel raporlarda
    # gösterilir. Hareketler sayfası yalnızca gerçek movements kayıtlarını listeler;
    # böylece bileme kaydı ile normal stok çıkışı ikinci kez görünmez.
    return movements[:limit]


# ---------- Sharpening / Bileme ----------
@api.get("/sharpening/records")
async def list_sharpening_records(user=Depends(get_current_user), status: Optional[str] = None):
    q = {}
    if status in {"sent", "partial", "returned"}:
        q["status"] = status
    return await db.sharpening_records.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)


@api.post("/sharpening/out")
async def sharpening_out(body: SharpeningOutIn, user=Depends(require_admin)):
    product = await db.products.find_one({"id": body.product_id})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    if body.quantity > product.get("current_stock", 0):
        raise HTTPException(status_code=400, detail="Yetersiz stok")
    if body.process_type not in {"alın bileme", "tam bileme"}:
        raise HTTPException(status_code=400, detail="Geçersiz bileme işlemi")
    company = body.company.strip()
    if not company:
        raise HTTPException(status_code=400, detail="Bileme firması zorunludur")
    new_stock = product.get("current_stock", 0) - body.quantity
    record = {
        "id": new_id(), "status": "sent", "product_id": product["id"],
        "product_code": product.get("code", ""), "product_name": product.get("name", ""),
        "unit": product.get("unit", "adet"), "quantity": body.quantity,
        "remaining_quantity": body.quantity, "returned_quantity": 0,
        "helix_length": body.helix_length or "", "diameter": body.diameter or "",
        "full_length": body.full_length or "", "process_type": body.process_type,
        "company": company, "sent_date": body.sent_date, "note": body.note or "",
        "sent_by": user.get("name", ""), "created_at": now_utc().isoformat(),
    }
    await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": new_stock}})
    await db.sharpening_records.insert_one(record)
    # Bilemeye gidiş zaten stoktan düşen işlemdir; ayrıca /stock/out çağrılmaz.
    await db.movements.insert_one({
        "id": new_id(), "type": "out", "movement_category": "Bilemeye Giden",
        "movement_purpose": "Bilemeye gitti", "sharpening_record_id": record["id"],
        "sharpening_movement_kind": "out", "product_id": product["id"],
        "product_code": product.get("code", ""), "product_name": product.get("name", ""),
        "quantity": body.quantity, "transaction_date": body.sent_date,
        "created_at": record["created_at"], "supplier": company, "destination": company,
        "note": body.note or "", "user_name": user.get("name", ""),
        "process_type": body.process_type, "helix_length": body.helix_length or "",
        "diameter": body.diameter or "", "full_length": body.full_length or "",
    })
    return {"ok": True, "new_stock": new_stock, "record": clean(record)}


@api.post("/sharpening/in")
async def sharpening_in(body: SharpeningInIn, user=Depends(require_admin)):
    record = await db.sharpening_records.find_one({"id": body.record_id})
    if not record:
        raise HTTPException(status_code=404, detail="Bileme kaydı bulunamadı")
    remaining = float(record.get("remaining_quantity", record.get("quantity", 0)))
    if record.get("status") == "returned" or remaining <= 0:
        raise HTTPException(status_code=400, detail="Bu kayıt tamamen stoğa alınmış")
    if not body.company.strip() or not body.waybill_number.strip():
        raise HTTPException(status_code=400, detail="Firma ve irsaliye numarası zorunludur")
    qty = remaining if body.quantity is None else body.quantity
    if qty <= 0 or qty > remaining:
        raise HTTPException(status_code=400, detail="Gelen miktar kalan miktar aralığında olmalıdır")
    return_product_id = body.target_product_id or record.get("return_product_id") or record["product_id"]
    return_product = await db.products.find_one({"id": return_product_id})
    if not return_product:
        raise HTTPException(status_code=404, detail="Stoğa alınacak ürün kartı bulunamadı")
    previous_return_product_id = record.get("return_product_id")
    if previous_return_product_id and previous_return_product_id != return_product_id and float(record.get("returned_quantity", 0)) > 0:
        raise HTTPException(status_code=400, detail="Daha önce stoğa alınmış kaydın ürün kartı değiştirilemez")
    left = round(remaining - qty, 6)
    new_status = "returned" if left <= 0 else "partial"
    new_stock = round(float(return_product.get("current_stock", 0)) + qty, 6)
    update = {
        "remaining_quantity": left, "returned_quantity": float(record.get("returned_quantity", 0)) + qty,
        "status": new_status, "return_product_id": return_product_id,
        "return_product_code": return_product.get("code", ""), "return_product_name": return_product.get("name", ""),
        "return_helix_length": body.return_helix_length or record.get("return_helix_length", "") or record.get("helix_length", ""),
        "return_diameter": body.return_diameter or record.get("return_diameter", "") or record.get("diameter", ""),
        "return_full_length": body.return_full_length or record.get("return_full_length", "") or record.get("full_length", ""),
        "return_company": body.company.strip(), "waybill_number": body.waybill_number.strip(), "received_date": body.received_date,
        "received_by": user.get("name", ""), "return_note": body.note or "", "updated_at": now_utc().isoformat(),
    }
    await db.products.update_one({"id": return_product_id}, {"$set": {"current_stock": new_stock}})
    await db.sharpening_records.update_one({"id": record["id"]}, {"$set": update})
    # Stoğa dönüş için ayrıca stok girişi yapılmaz; yukarıdaki stok güncellemesi
    # işlemin tek stok etkisidir. Yalnızca geçmiş hareketi kayda alıyoruz.
    await db.movements.insert_one({
        "id": new_id(), "type": "in", "movement_category": "Bilemeden Gelen",
        "movement_purpose": "Bilemeden geldi", "sharpening_record_id": record["id"],
        "sharpening_movement_kind": "in", "product_id": return_product_id,
        "product_code": return_product.get("code", ""), "product_name": return_product.get("name", ""),
        "quantity": qty, "transaction_date": body.received_date,
        "created_at": now_utc().isoformat(), "supplier": body.company.strip(),
        "destination": body.company.strip(), "note": f"İrsaliye: {body.waybill_number.strip()}",
        "user_name": user.get("name", ""), "process_type": record.get("process_type", ""),
        "helix_length": body.return_helix_length or record.get("helix_length", ""),
        "diameter": body.return_diameter or record.get("diameter", ""),
        "full_length": body.return_full_length or record.get("full_length", ""),
    })
    updated = await db.sharpening_records.find_one({"id": record["id"]}, {"_id": 0})
    return {"ok": True, "new_stock": new_stock, "record": updated}


@api.put("/sharpening/records/{record_id}")
async def update_sharpening_record(record_id: str, body: SharpeningUpdateIn, user=Depends(require_admin)):
    record = await db.sharpening_records.find_one({"id": record_id})
    if not record:
        raise HTTPException(status_code=404, detail="Bileme kaydı bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    if body.process_type not in {"alın bileme", "tam bileme"}:
        raise HTTPException(status_code=400, detail="Geçersiz bileme işlemi")
    if not body.company.strip():
        raise HTTPException(status_code=400, detail="Bileme firması zorunludur")
    returned = float(body.returned_quantity or 0)
    if returned < 0 or returned > body.quantity:
        raise HTTPException(status_code=400, detail="Stoğa dönen miktar, gönderilen miktar aralığında olmalıdır")
    product = await db.products.find_one({"id": record["product_id"]})
    if not product:
        raise HTTPException(status_code=404, detail="Bağlı ürün bulunamadı")
    old_quantity = float(record.get("quantity", 0))
    old_returned = float(record.get("returned_quantity", 0))
    old_return_product_id = record.get("return_product_id") or record["product_id"]
    new_return_product_id = body.return_product_id or old_return_product_id
    return_product = await db.products.find_one({"id": new_return_product_id})
    if not return_product:
        raise HTTPException(status_code=404, detail="Stoğa alınacak ürün kartı bulunamadı")
    if old_returned > 0 and new_return_product_id != old_return_product_id:
        raise HTTPException(status_code=400, detail="Daha önce stoğa alınmış kaydın ürün kartı değiştirilemez")
    original_stock = round(float(product.get("current_stock", 0)) - (body.quantity - old_quantity), 6)
    if original_stock < 0:
        raise HTTPException(status_code=400, detail="Bu düzeltme stok miktarını eksiye düşürüyor")
    if new_return_product_id == record["product_id"]:
        original_stock = round(original_stock + returned - old_returned, 6)
        if original_stock < 0:
            raise HTTPException(status_code=400, detail="Bu düzeltme stok miktarını eksiye düşürüyor")
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": original_stock}})
    else:
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": original_stock}})
        target_stock = round(float(return_product.get("current_stock", 0)) + returned, 6)
        await db.products.update_one({"id": return_product["id"]}, {"$set": {"current_stock": target_stock}})
    remaining = round(body.quantity - returned, 6)
    status = "returned" if remaining <= 0 else ("partial" if returned > 0 else "sent")
    update = {
        "quantity": body.quantity, "remaining_quantity": remaining, "returned_quantity": returned,
        "helix_length": body.helix_length or "", "diameter": body.diameter or "", "full_length": body.full_length or "",
        "process_type": body.process_type, "company": body.company.strip(), "sent_date": body.sent_date,
        "note": body.note or "", "status": status, "return_product_id": new_return_product_id,
        "return_product_code": return_product.get("code", ""), "return_product_name": return_product.get("name", ""),
        "return_helix_length": body.return_helix_length or record.get("return_helix_length", "") or body.helix_length or "",
        "return_diameter": body.return_diameter or record.get("return_diameter", "") or body.diameter or "",
        "return_full_length": body.return_full_length or record.get("return_full_length", "") or body.full_length or "",
        "return_company": body.return_company.strip(), "waybill_number": body.waybill_number.strip(), "received_date": body.received_date,
        "return_note": body.return_note or "", "updated_at": now_utc().isoformat(),
    }
    await db.sharpening_records.update_one({"id": record_id}, {"$set": update})
    updated = await db.sharpening_records.find_one({"id": record_id}, {"_id": 0})
    return {"ok": True, "new_stock": original_stock, "record": updated}


@api.delete("/sharpening/records/{record_id}")
async def delete_sharpening_record(record_id: str, user=Depends(require_admin)):
    record = await db.sharpening_records.find_one({"id": record_id})
    if not record:
        raise HTTPException(status_code=404, detail="Bileme kaydı bulunamadı")
    product = await db.products.find_one({"id": record["product_id"]})
    if not product:
        raise HTTPException(status_code=404, detail="Bağlı ürün bulunamadı")
    returned = float(record.get("returned_quantity", 0))
    restore = float(record.get("quantity", 0)) - returned
    return_product_id = record.get("return_product_id") or record["product_id"]
    if return_product_id == record["product_id"]:
        new_stock = round(float(product.get("current_stock", 0)) + restore, 6)
        if new_stock < 0:
            raise HTTPException(status_code=400, detail="Kayıt silinemiyor; stok dengesi eksiye düşüyor")
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": new_stock}})
    else:
        new_original_stock = round(float(product.get("current_stock", 0)) + restore, 6)
        return_product = await db.products.find_one({"id": return_product_id})
        if not return_product:
            raise HTTPException(status_code=404, detail="Stoğa alınan ürün kartı bulunamadı")
        new_return_stock = round(float(return_product.get("current_stock", 0)) - returned, 6)
        if new_return_stock < 0:
            raise HTTPException(status_code=400, detail="Kayıt silinemiyor; stoğa alınan kartta yeterli miktar yok")
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": new_original_stock}})
        await db.products.update_one({"id": return_product_id}, {"$set": {"current_stock": new_return_stock}})
        new_stock = new_original_stock
    await db.sharpening_records.delete_one({"id": record_id})
    return {"ok": True, "new_stock": new_stock}


# ---------- Tool trials / Kesici takım denemeleri ----------
@api.get("/tool-trials")
async def list_tool_trials(user=Depends(get_current_user), comparison_name: Optional[str] = None):
    q = {"comparison_name": comparison_name} if comparison_name else {}
    return await db.tool_trials.find(q, {"_id": 0}).sort("trial_date", -1).to_list(5000)


@api.post("/tool-trials")
async def create_tool_trial(body: ToolTrialIn, user=Depends(require_admin)):
    if not body.part_name.strip():
        raise HTTPException(status_code=400, detail="İşlenen ürün/parça adı zorunludur")
    if body.operation_type not in {"Tornalama", "Frezeleme", "Delme", "Diş açma", "Diğer"}:
        raise HTTPException(status_code=400, detail="Geçersiz iş türü")
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat(), "created_by": user.get("name", "")}
    if body.machine_id:
        machine = await db.machines.find_one({"id": body.machine_id})
        if not machine:
            raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
        doc["machine_name"] = machine.get("name", "")
    await db.tool_trials.insert_one(doc)
    return clean(doc)


@api.delete("/tool-trials/{tid}")
async def delete_tool_trial(tid: str, user=Depends(require_admin)):
    r = await db.tool_trials.delete_one({"id": tid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Deneme kaydı bulunamadı")
    return {"ok": True}


@api.get("/tool-trials/compare")
async def compare_tool_trials(user=Depends(get_current_user), comparison_name: str = ""):
    q = {"comparison_name": comparison_name} if comparison_name else {}
    rows = await db.tool_trials.find(q, {"_id": 0}).sort("parts_machined", -1).to_list(5000)
    return {"comparison_name": comparison_name, "count": len(rows), "rows": rows}


# ---------- Machining recipes / İşleme reçeteleri ----------
@api.get("/recipes")
async def list_recipes(user=Depends(get_current_user)):
    return await db.recipes.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)


async def _recipe_fields(body: RecipeIn):
    """Resolve stock labels and serialize draft fields without changing stock."""
    if not body.name.strip() or not body.workpiece_name.strip():
        raise HTTPException(status_code=400, detail="Reçete adı ve işlenecek ürün zorunludur")
    if not body.lines:
        raise HTTPException(status_code=400, detail="Reçeteye en az bir takım veya tutucu ekleyin")
    lines = []
    for line in body.lines:
        if line.kind not in {"product", "toolholder"} or line.quantity <= 0:
            raise HTTPException(status_code=400, detail="Geçersiz reçete satırı")
        collection = db.products if line.kind == "product" else db.toolholders
        item = await collection.find_one({"id": line.reference_id})
        if not item:
            raise HTTPException(status_code=404, detail="Reçete satırındaki stok kaydı bulunamadı")
        line_fields = {key: value if value is not None else "" for key, value in line.model_dump().items()}
        line_fields.update({"reference_id": item["id"], "name": item.get("name", ""), "code": item.get("code", ""), "brand": item.get("brand") or ""})
        lines.append(line_fields)
    fields = {key: value if value is not None else "" for key, value in body.model_dump(exclude={"lines"}).items()}
    for key in ("document_no", "publication_date", "revision_no", "operation_no"):
        fields[key] = fields[key] or RecipeIn.model_fields[key].default
    fields.update({"name": body.name.strip(), "workpiece_name": body.workpiece_name.strip(), "lines": lines})
    return fields


def _recipe_has_execution(recipe):
    return bool(recipe.get("status") in {"bound", "returned"} or recipe.get("bound_at") or
                recipe.get("return_history") or recipe.get("bind_operation") or recipe.get("execution_snapshot"))


def _recipe_execution_no(recipe):
    return recipe.get("execution_no") or (1 if _recipe_has_execution(recipe) else 0)


def _recipe_execution_id(recipe):
    if recipe.get("execution_id"):
        return recipe["execution_id"]
    if not _recipe_has_execution(recipe):
        return None
    request_id = (recipe.get("bind_operation") or {}).get("request_id") or f"bind:{recipe['id']}"
    return _recipe_operation_id(recipe["id"], "bind", request_id)


def _recipe_snapshot(recipe):
    """Copy only the reusable card, never mutable execution/return journal state."""
    from copy import deepcopy
    return deepcopy({"id": recipe["id"], **{key: recipe[key] for key in RecipeIn.model_fields if key in recipe}})


def _recipe_bound_machine(recipe):
    # machine_code is also an editable F-165 card field. Keep its bound value
    # separately so later card edits cannot change return/archive attribution.
    return {f"execution_machine_{key}": recipe.get(f"execution_machine_{key}", recipe.get(f"machine_{key}", ""))
            for key in ("id", "name", "code")}


def _recipe_execution(recipe):
    from copy import deepcopy
    if not _recipe_has_execution(recipe):
        return None
    snapshot = deepcopy(recipe.get("execution_snapshot") or _recipe_snapshot(recipe))
    machine = _recipe_bound_machine(recipe)
    snapshot.update({"execution_id": _recipe_execution_id(recipe), "execution_no": _recipe_execution_no(recipe),
                     "status": recipe.get("status", "bound"),
                     **{f"machine_{key}": machine[f"execution_machine_{key}"] for key in ("id", "name", "code")},
                     **{key: recipe.get(key) for key in ("bound_at", "bound_by", "returned_at")}})
    return snapshot


def _recipe_completed_operation(recipe, operation_type, request_id, payload_hash):
    """Resolve exact receipts across the active and all closed executions."""
    for cycle in [recipe, *recipe.get("execution_history", [])]:
        events = ([("bind", cycle["bind_operation"])] if cycle.get("bind_operation") else [])
        events += [("return", event) for event in cycle.get("return_history", [])]
        for event_type, event in events:
            if event.get("request_id") == request_id:
                if event_type != operation_type or event.get("body_hash") != payload_hash:
                    raise HTTPException(status_code=409, detail="request_id farklı içerikle kullanılmış")
                return event
    return None


@api.post("/recipes")
async def create_recipe(body: RecipeIn, user=Depends(require_admin)):
    fields = await _recipe_fields(body)
    doc = {"id": new_id(), **fields, "status": "draft", "created_at": now_utc().isoformat(), "created_by": user.get("name", "")}
    await db.recipes.insert_one(doc)
    return clean(doc)


@api.put("/recipes/{rid}")
async def update_recipe(rid: str, body: RecipeIn, user=Depends(require_admin)):
    recipe = await db.recipes.find_one({"id": rid})
    if not recipe:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı")
    if recipe.get("pending_operation"):
        raise HTTPException(status_code=409, detail="Reçetede tamamlanmayı bekleyen işlem var")
    fields = await _recipe_fields(body)
    # Capture a legacy execution in the same CAS that replaces its template.
    # Editing never changes stock, return quantities, receipts or stock markers.
    execution_fields = {}
    if _recipe_has_execution(recipe) and not recipe.get("execution_snapshot"):
        execution_fields = {"execution_snapshot": _recipe_snapshot(recipe),
                            "execution_id": _recipe_execution_id(recipe), "execution_no": _recipe_execution_no(recipe),
                            **_recipe_bound_machine(recipe)}
    revision = recipe.get("recipe_revision", 0)
    query = {"id": rid, "status": recipe.get("status", "draft"), "pending_operation": None,
             "recipe_revision": revision if "recipe_revision" in recipe else {"$exists": False}}
    result = await db.recipes.update_one(query, {"$set": {**fields, **execution_fields, "recipe_revision": revision + 1, "updated_at": now_utc().isoformat(), "updated_by": user.get("name", "")}})
    if not result.matched_count:
        raise HTTPException(status_code=409, detail="Reçete başka bir işlem tarafından değiştirildi")
    updated = await db.recipes.find_one({"id": rid}, {"_id": 0})
    return clean(updated)


@api.delete("/recipes/{rid}")
async def delete_recipe(rid: str, user=Depends(require_admin)):
    recipe = await db.recipes.find_one({"id": rid})
    if not recipe:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı")
    if recipe.get("pending_operation"):
        raise HTTPException(status_code=409, detail="Reçetede tamamlanmayı bekleyen işlem var")
    if _recipe_has_execution(recipe) or recipe.get("execution_history"):
        raise HTTPException(status_code=400, detail="Tezgâha bağlanmış reçete silinemez")
    query = {"id": rid, "status": recipe.get("status", "draft"), "pending_operation": None,
             "recipe_revision": recipe.get("recipe_revision", 0) if "recipe_revision" in recipe else {"$exists": False}}
    result = await db.recipes.delete_one(query)
    if result.deleted_count == 0:
        raise HTTPException(status_code=409, detail="Reçete başka bir işlem tarafından değiştirildi")
    return {"ok": True}


@api.post("/recipes/{rid}/bind")
async def bind_recipe(rid: str, body: RecipeBindIn, user=Depends(require_admin)):
    from copy import deepcopy
    recipe = await db.recipes.find_one({"id": rid})
    if not recipe:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı")
    next_no = _recipe_execution_no(recipe) + 1
    # No-token clients have a stable per-cycle fallback, preserving cycle 1's
    # original bind:<rid> marker. Explicit request IDs remain the retry contract.
    default_request_id = f"bind:{rid}" if next_no == 1 else f"bind:{rid}:{next_no}"
    if (recipe.get("pending_operation") or {}).get("type") == "bind":
        default_request_id = recipe["pending_operation"]["request_id"]
    elif recipe.get("status") == "bound":
        default_request_id = (recipe.get("bind_operation") or {}).get("request_id") or f"bind:{rid}"
    request_id = body.request_id or default_request_id
    original = body.model_dump(exclude_unset=True)
    payload_hash = _recipe_payload_hash(original)
    pending, completed = _recipe_existing_operation(recipe, "bind", request_id, payload_hash)
    if completed:
        return {"ok": True, "recipe": clean(recipe), "movements": completed["movements"], "duplicate": True}
    if pending:
        return await _recipe_run_operation(rid, pending)
    closed = recipe.get("status") == "returned" and all(line["outstanding_quantity"] == 0 for line in _recipe_return_lines(recipe))
    first_use = recipe.get("status") == "draft" and not _recipe_has_execution(recipe) and not recipe.get("execution_history")
    if not first_use and not closed:
        raise HTTPException(status_code=409, detail="Reçetenin önceki bağlama çevrimindeki tüm takımlar iade edilmeli")
    machine = await db.machines.find_one({"id": body.machine_id})
    if not machine:
        raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
    if not recipe.get("lines"):
        raise HTTPException(status_code=400, detail="Reçete satırı bulunamadı")
    from decimal import Decimal
    aggregates, movements, stocks = {}, [], []
    operation_id = _recipe_operation_id(rid, "bind", request_id)
    now = now_utc().isoformat()
    snapshot = _recipe_snapshot(recipe)
    execution = {**snapshot, "execution_id": operation_id, "execution_no": next_no}
    for index, line in enumerate(snapshot["lines"]):
        quantity = _recipe_decimal(line.get("quantity", 0), positive=True)
        if line.get("kind") not in {"product", "toolholder"}:
            raise HTTPException(status_code=400, detail="Geçersiz reçete satırı")
        collection = db.products if line.get("kind") == "product" else db.toolholders
        item = await collection.find_one({"id": line.get("reference_id")})
        if not item:
            raise HTTPException(status_code=404, detail=f"Stok kaydı bulunamadı: {line.get('name', '')}")
        key = (line["kind"], item["id"])
        aggregate = aggregates.setdefault(key, {"quantity": Decimal(0), "item": item})
        aggregate["quantity"] += quantity
        movement = _recipe_movement(execution, line, str(index), float(quantity), machine, user, now,
                                    _recipe_operation_id(operation_id, "line", str(index)), "recipe_bind")
        movement["request_id"] = request_id
        movements.append(movement)
    for (kind, reference_id), aggregate in aggregates.items():
        if aggregate["quantity"] > _recipe_decimal(aggregate["item"].get("current_stock", 0)):
            raise HTTPException(status_code=400, detail=f"Yetersiz stok: {aggregate['item'].get('name', '')}")
        stocks.append({"kind": kind, "reference_id": reference_id, "delta": -float(aggregate["quantity"]),
                       "marker": _recipe_operation_id(operation_id, kind, reference_id)})
    history = deepcopy(recipe.get("execution_history", []))
    if closed:
        archived = {**_recipe_execution(recipe), "execution_snapshot": deepcopy(recipe.get("execution_snapshot") or _recipe_snapshot(recipe)),
                    "return_totals": deepcopy(recipe.get("return_totals", {})),
                    "return_history": deepcopy(recipe.get("return_history", [])),
                    "bind_operation": deepcopy(recipe.get("bind_operation"))}
        if not any(cycle.get("execution_id") == archived["execution_id"] for cycle in history):
            history.append(archived)
    completed = {"id": operation_id, "execution_id": operation_id, "execution_no": next_no,
                 "request_id": request_id, "body": original, "body_hash": payload_hash, "movements": movements}
    final = {"status": "bound", "machine_id": machine["id"], "machine_name": machine.get("name", ""),
             **{f"execution_machine_{key}": machine.get(key, "") for key in ("id", "name", "code")},
             "bound_at": now, "bound_by": user.get("name", ""), "bind_operation": completed,
             "execution_snapshot": snapshot, "execution_id": operation_id, "execution_no": next_no,
             "execution_history": history, "return_totals": {}, "return_history": [], "returned_at": None}
    pending = {"id": operation_id, "type": "bind", "request_id": request_id, "body": original,
               "body_hash": payload_hash, "stocks": stocks, "movements": movements, "scraps": [], "final": final}
    pending = await _recipe_claim_operation(recipe, pending)
    return await _recipe_run_operation(rid, pending)


def _recipe_payload_hash(body):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _recipe_operation_id(recipe_id, operation_type, request_id):
    return _recipe_payload_hash([recipe_id, operation_type, request_id])


def _recipe_decimal(value, positive=False):
    from decimal import Decimal, InvalidOperation
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or (positive and number <= 0) or number != number.quantize(Decimal("0.000001")):
            raise ValueError()
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Miktar sonlu, pozitif ve en fazla 6 ondalık basamaklı olmalı")


def _recipe_existing_operation(recipe, operation_type, request_id, payload_hash):
    """A pending operation blocks every different request, including completed replays."""
    pending = recipe.get("pending_operation")
    if pending:
        if pending["type"] != operation_type or pending["request_id"] != request_id or pending["body_hash"] != payload_hash:
            raise HTTPException(status_code=409, detail="Başka veya farklı içerikli bir işlem tamamlanmayı bekliyor")
        return pending, None
    return None, _recipe_completed_operation(recipe, operation_type, request_id, payload_hash)


async def _recipe_claim_operation(recipe, pending):
    """Standalone-safe CAS: persist the complete immutable plan before any stock write."""
    revision = recipe.get("recipe_revision", 0)
    pending["revision"] = revision + 1
    query = {"id": recipe["id"], "status": recipe["status"], "pending_operation": None,
             "recipe_revision": revision if "recipe_revision" in recipe else {"$exists": False}}
    result = await db.recipes.update_one(query, {"$set": {"pending_operation": pending, "recipe_revision": revision + 1}})
    if result.matched_count:
        return pending
    current = await db.recipes.find_one({"id": recipe["id"]})
    if not current:
        raise HTTPException(status_code=409, detail="Reçete başka bir işlem tarafından değiştirildi")
    existing, completed = _recipe_existing_operation(current, pending["type"], pending["request_id"], pending["body_hash"])
    if existing:
        return existing
    if completed:
        # Another worker finished this exact request. Replay its immutable plan;
        # stock markers and unique Mongo _id upserts make the replay harmless.
        return pending
    raise HTTPException(status_code=409, detail="Reçete başka bir işlem tarafından değiştirildi; yeniden deneyin")


def _recipe_return_lines(recipe):
    from decimal import Decimal
    totals = recipe.get("return_totals", {})
    result = []
    snapshot = recipe.get("execution_snapshot") or recipe
    for index, line in enumerate(snapshot.get("lines", [])):
        line_id = str(index)
        sent = _recipe_decimal(line.get("quantity", 0))
        received = totals.get(line_id, {})
        quantities = {condition: _recipe_decimal(received.get(condition, 0)) for condition in ("healthy", "broken", "scrap")}
        outstanding = sent - sum(quantities.values(), Decimal(0))
        result.append({"line_id": line_id, "kind": line.get("kind", ""), "reference_id": line.get("reference_id", ""),
                       "name": line.get("name", ""), "code": line.get("code", ""), "brand": line.get("brand", ""),
                       "sent_quantity": float(sent), "healthy_quantity": float(quantities["healthy"]),
                       "broken_quantity": float(quantities["broken"]), "scrap_quantity": float(quantities["scrap"]),
                       "outstanding_quantity": float(outstanding)})
    return result


@api.get("/recipes/{rid}/returns")
async def get_recipe_returns(rid: str, user=Depends(get_current_user)):
    recipe = await db.recipes.find_one({"id": rid}, {"_id": 0})
    if not recipe:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı")
    pending = recipe.get("pending_operation")
    return {"recipe": recipe, "lines": _recipe_return_lines(recipe), "history": recipe.get("return_history", []),
            "execution": _recipe_execution(recipe), "execution_id": _recipe_execution_id(recipe),
            "execution_no": _recipe_execution_no(recipe), "execution_history": recipe.get("execution_history", []),
            "pending_operation": {key: pending[key] for key in ("type", "request_id", "body")} if pending else None}


def _recipe_movement(recipe, line, line_id, quantity, machine, user, now, movement_id, movement_type):
    return {"id": movement_id, "type": movement_type, "source": "recipe_bind" if movement_type == "recipe_bind" else "recipe_return",
            "recipe_id": recipe["id"], "recipe_name": recipe.get("name", ""), "recipe_line_id": line_id,
            "execution_id": _recipe_execution_id(recipe), "execution_no": _recipe_execution_no(recipe),
            "kind": line["kind"], "reference_id": line["reference_id"], "product_id": line["reference_id"] if line["kind"] == "product" else "",
            "tool_holder_id": line["reference_id"] if line["kind"] == "toolholder" else "",
            "product_code": line.get("code", ""), "product_name": line.get("name", ""), "name": line.get("name", ""),
            "code": line.get("code", ""), "brand": line.get("brand", ""), "quantity": quantity,
            "machine_id": machine.get("id", ""), "machine_name": machine.get("name", ""), "machine_code": machine.get("code", ""),
            "production_product": recipe.get("workpiece_name", ""), "user_id": user.get("id", ""), "user_name": user.get("name", ""), "created_at": now}


@api.post("/recipes/{rid}/returns")
async def return_recipe_items(rid: str, body: RecipeReturnIn, user=Depends(require_admin)):
    from copy import deepcopy
    from decimal import Decimal
    recipe = await db.recipes.find_one({"id": rid})
    if not recipe:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı")
    original = body.model_dump(exclude_unset=True)
    payload_hash = _recipe_payload_hash(original)
    pending, completed = _recipe_existing_operation(recipe, "return", body.request_id, payload_hash)
    if completed:
        return {"ok": True, "recipe": clean(recipe), "return": completed, "duplicate": True}
    if pending:
        return await _recipe_run_operation(rid, pending)
    if recipe.get("status") != "bound":
        raise HTTPException(status_code=409, detail="Yalnızca tezgâha bağlı reçeteden iade yapılabilir")
    execution_id, execution_no = _recipe_execution_id(recipe), _recipe_execution_no(recipe)
    if (body.execution_id is not None and body.execution_id != execution_id) or (execution_no >= 2 and not body.execution_id):
        raise HTTPException(status_code=409, detail="İade çevrimi değişti; güncel execution_id ile yeniden yükleyin")
    if not body.items:
        raise HTTPException(status_code=400, detail="En az bir iade satırı seçin")
    available = {line["line_id"]: line for line in _recipe_return_lines(recipe)}
    seen, selected, stocks, movements, scraps = set(), [], [], [], []
    totals = deepcopy(recipe.get("return_totals", {}))
    operation_id = _recipe_operation_id(rid, "return", body.request_id)
    now = now_utc().isoformat()
    execution = _recipe_execution(recipe)
    machine = {key: execution.get(f"machine_{key}", "") for key in ("id", "name", "code")}
    healthy, discarded = Decimal(0), Decimal(0)
    # Validate and fully plan every selected line before claiming the journal.
    for requested in body.items:
        if requested.line_id in seen or requested.line_id not in available:
            raise HTTPException(status_code=400, detail="Geçersiz veya yinelenen reçete satırı")
        seen.add(requested.line_id)
        line = available[requested.line_id]
        quantity = _recipe_decimal(requested.quantity, positive=True)
        if requested.condition not in {"healthy", "broken", "scrap"} or line["kind"] not in {"product", "toolholder"}:
            raise HTTPException(status_code=400, detail="Geçersiz iade durumu veya stok türü")
        if quantity > _recipe_decimal(line["outstanding_quantity"]):
            raise HTTPException(status_code=400, detail="İade miktarı bekleyen miktarı aşamaz")
        collection = db.products if line["kind"] == "product" else db.toolholders
        item = await collection.find_one({"id": line["reference_id"]})
        if not item:
            raise HTTPException(status_code=404, detail="İade satırındaki stok kaydı bulunamadı")
        receipt = {**line, "quantity": float(quantity), "condition": requested.condition, "note": requested.note}
        selected.append(receipt)
        line_totals = totals.setdefault(requested.line_id, {"healthy": 0, "broken": 0, "scrap": 0})
        line_totals[requested.condition] = float(_recipe_decimal(line_totals.get(requested.condition, 0)) + quantity)
        movement_id = _recipe_operation_id(operation_id, "line", requested.line_id)
        movement = _recipe_movement(execution, line, requested.line_id, float(quantity), machine, user, now, movement_id,
                                    "recipe_return" if requested.condition == "healthy" else "recipe_scrap")
        movement.update({"return_id": operation_id, "request_id": body.request_id, "condition": requested.condition,
                         "note": requested.note or body.note, "transaction_date": body.return_date, "date": body.return_date,
                         "stock_delta": float(quantity) if requested.condition == "healthy" else 0})
        movements.append(movement)
        if requested.condition == "healthy":
            healthy += quantity
            stocks.append({"kind": line["kind"], "reference_id": line["reference_id"], "delta": float(quantity), "marker": movement_id})
        else:
            discarded += quantity
            scrap_id = _recipe_operation_id(operation_id, "scrap", requested.line_id)
            reason = "Kırıldı" if requested.condition == "broken" else "Hurda / Kullanım dışı"
            # Deterministic numeric reference avoids a non-atomic counter allocation
            # and survives a crash before scrap insertion (same PDF prefix/format).
            scrap = {**movement, "id": scrap_id, "record_no": f"YAZKANİŞLEME{int(scrap_id[:15], 16):018d}",
                     "stock_type": "product" if line["kind"] == "product" else "holder", "stock_already_deducted": True,
                     "qty": float(quantity), "unit": item.get("unit") or "adet", "scrap_reason": reason, "reason": reason,
                     "scrap_date": body.return_date, "description": requested.note or body.note, "location": item.get("location", ""),
                     "holder_type": item.get("type", item.get("category", "")), "length": item.get("length", ""),
                     "diameter": item.get("diameter", ""), "cutting_tool_code_name": item.get("cutting_tool_code_name", item.get("code", "")),
                     "operator_name": user.get("name", ""), "prepared_by": "Abdullah Tetik", "foreman_name": "Celal",
                     "approved_by": "", "witness": "", "before_image_urls": [], "after_image_urls": []}
            scraps.append(scrap)
    event = {"id": operation_id, "request_id": body.request_id, "body": original, "body_hash": payload_hash,
             "execution_id": execution_id, "execution_no": execution_no,
             "recipe_id": rid, "recipe_name": execution.get("name", ""), "workpiece_name": execution.get("workpiece_name", ""),
             "date": body.return_date, "return_date": body.return_date,
             "note": body.note, "machine_id": machine["id"], "machine_name": machine["name"], "machine_code": machine["code"],
             "items": selected, "healthy_quantity": float(healthy), "scrap_quantity": float(discarded),
             "broken_quantity": float(sum((_recipe_decimal(item["quantity"]) for item in selected if item["condition"] == "broken"), Decimal(0))),
             "user_id": user.get("id", ""), "user_name": user.get("name", ""), "created_at": now}
    all_returned = all(line["outstanding_quantity"] == 0 for line in _recipe_return_lines({**recipe, "return_totals": totals}))
    final = {"return_totals": totals, "return_history": recipe.get("return_history", []) + [event],
             "status": "returned" if all_returned else "bound", "updated_at": now}
    if all_returned:
        final["returned_at"] = now
    pending = {"id": operation_id, "type": "return", "request_id": body.request_id, "body": original,
               "body_hash": payload_hash, "stocks": stocks, "movements": movements, "scraps": scraps, "event": event, "final": final}
    pending = await _recipe_claim_operation(recipe, pending)
    return await _recipe_run_operation(rid, pending)


async def _recipe_run_operation(rid, pending):
    """Repeatable journal replay; failures intentionally retain the plan and applied markers.

    No transactions/replica set required. Same-operation workers may overlap, but
    each delta+marker is one atomic document update and each log uses Mongo's
    unique _id. Different operations cannot claim until the final recipe CAS.
    """
    recipe = await db.recipes.find_one({"id": rid}, {"_id": 0})
    if not recipe:
        raise HTTPException(status_code=409, detail="İşlem sonlandırılamadı")
    completed = _recipe_completed_operation(recipe, pending["type"], pending["request_id"], pending["body_hash"])
    if completed:
        response = {"ok": True, "recipe": recipe, "duplicate": True}
        response["movements" if pending["type"] == "bind" else "return"] = completed["movements"] if pending["type"] == "bind" else completed
        return response
    for stock in pending["stocks"]:
        collection = db.products if stock["kind"] == "product" else db.toolholders
        query = {"id": stock["reference_id"], "recipe_stock_operations": {"$ne": stock["marker"]}}
        if stock["delta"] < 0:
            query["current_stock"] = {"$gte": -stock["delta"]}
        result = await collection.update_one(query, {"$inc": {"current_stock": stock["delta"]},
                                                      "$addToSet": {"recipe_stock_operations": stock["marker"]}})
        if not result.matched_count:
            item = await collection.find_one({"id": stock["reference_id"]})
            if not item or stock["marker"] not in item.get("recipe_stock_operations", []):
                raise HTTPException(status_code=409, detail="Stok işlemi tamamlanamadı; bekleyen işlem korunuyor")
    for movement in pending["movements"]:
        await db.recipe_movements.update_one({"_id": movement["id"]}, {"$setOnInsert": movement}, upsert=True)
        normal = {**movement, "id": _recipe_operation_id(movement["id"], "normal", "movement"),
                  "type": "out" if pending["type"] == "bind" else ("in" if movement.get("condition") == "healthy" else "recipe_scrap"),
                  "reason": "recipe_bind" if pending["type"] == "bind" else "recipe_return"}
        collection = db.movements if movement["kind"] == "product" else db.toolholder_movements
        await collection.update_one({"_id": normal["id"]}, {"$setOnInsert": normal}, upsert=True)
    for scrap in pending["scraps"]:
        await db.toolholder_scraps.update_one({"_id": scrap["id"]}, {"$setOnInsert": scrap}, upsert=True)
    result = await db.recipes.update_one({"id": rid, "recipe_revision": pending["revision"], "pending_operation.id": pending["id"],
                                         "pending_operation.body_hash": pending["body_hash"]},
                                        {"$set": {**pending["final"], "recipe_revision": pending["revision"] + 1}, "$unset": {"pending_operation": ""}})
    recipe = await db.recipes.find_one({"id": rid}, {"_id": 0})
    if not recipe:
        raise HTTPException(status_code=409, detail="İşlem sonlandırılamadı")
    completed = _recipe_completed_operation(recipe, pending["type"], pending["request_id"], pending["body_hash"])
    if not completed:
        raise HTTPException(status_code=409, detail="İşlem sonlandırılamadı; bekleyen işlem korunuyor")
    response = {"ok": True, "recipe": recipe, "duplicate": not bool(result.matched_count)}
    if pending["type"] == "bind":
        response["movements"] = completed["movements"]
    else:
        response["return"] = completed
    return response


@api.get("/recipe-movements")
async def list_recipe_movements(user=Depends(get_current_user), recipe_id: Optional[str] = None):
    q = {"recipe_id": recipe_id} if recipe_id else {}
    return await db.recipe_movements.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)


# ---------- Dashboard ----------
@api.get("/dashboard")
async def dashboard(user=Depends(get_current_user)):
    product_projection = {"_id": 0, "id": 1, "code": 1, "name": 1, "location": 1, "unit": 1, "current_stock": 1, "min_stock": 1}
    movement_projection = {"_id": 0, "id": 1, "created_at": 1, "type": 1, "product_name": 1, "product_code": 1, "quantity": 1, "total": 1, "personnel_name": 1, "machine_name": 1}
    holder_projection = {"_id": 0, "current_stock": 1}
    month_start = now_utc().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    products, toolholders, month_movements, recent, personnel_list, machine_list = await asyncio.gather(
        db.products.find({}, product_projection).to_list(10000),
        db.toolholders.find({}, holder_projection).to_list(10000),
        db.movements.find({"type": "out", "created_at": {"$gte": month_start.isoformat()}}, movement_projection).to_list(5000),
        db.movements.find({}, movement_projection).sort("created_at", -1).to_list(10),
        db.personnel.find({}, {"_id": 0, "id": 1, "first_name": 1, "last_name": 1, "department": 1}).sort("first_name", 1).to_list(2000),
        db.machines.find({}, {"_id": 0, "id": 1, "code": 1, "name": 1, "brand": 1, "model": 1}).sort("code", 1).to_list(2000),
    )
    total_products = len(products)
    critical = [p for p in products if float(p.get("current_stock", 0) or 0) <= float(p.get("min_stock", 0) or 0)]
    critical_count = len(critical)
    out_of_stock = [p for p in products if float(p.get("current_stock", 0) or 0) <= 0]
    month_total = sum(m.get("total", 0) for m in month_movements)

    # Ürün adedinin yanında gösterilen toplam stok miktarı (adet)
    total_product_stock = sum(float(p.get("current_stock", 0) or 0) for p in products)
    total_holder_stock = sum(float(h.get("current_stock", 0) or 0) for h in toolholders)
    total_stock = total_product_stock + total_holder_stock
    stocked_products = sum(1 for p in products if float(p.get("current_stock", 0) or 0) > 0)

    p_totals, m_totals = {}, {}
    for mv in month_movements:
        pn = mv.get("personnel_name", "-")
        mn = mv.get("machine_name", "-")
        p_totals[pn] = p_totals.get(pn, 0) + mv.get("quantity", 0)
        m_totals[mn] = m_totals.get(mn, 0) + mv.get("quantity", 0)
    top_personnel = sorted(p_totals.items(), key=lambda x: -x[1])[:5]
    top_machines = sorted(m_totals.items(), key=lambda x: -x[1])[:5]

    personnel_totals = {name: round(qty, 2) for name, qty in p_totals.items()}
    machine_totals = {name: round(qty, 2) for name, qty in m_totals.items()}
    for person in personnel_list:
        person["name"] = f"{person.get('first_name', '')} {person.get('last_name', '')}".strip()
        person["qty"] = personnel_totals.get(person["name"], 0)
    for machine in machine_list:
        machine["qty"] = machine_totals.get(machine.get("name", ""), 0)

    return {
        "total_products": total_products,
        "total_stock": round(total_stock, 2),
        "total_product_stock": round(total_product_stock, 2),
        "total_holder_stock": round(total_holder_stock, 2),
        "stocked_products": stocked_products,
        "critical_count": critical_count,
        "month_total_cost": 0,
        "critical_products": critical[:10],
        "out_of_stock_products": out_of_stock,
        "top_personnel": [{"name": n, "qty": round(q, 2)} for n, q in top_personnel],
        "top_machines": [{"name": n, "qty": round(q, 2)} for n, q in top_machines],
        "personnel_list": personnel_list,
        "machine_list": machine_list,
        "recent_movements": recent,
    }


@api.get("/dashboard/machines")
async def dashboard_machines(user=Depends(get_current_user)):
    """Şu an tezgâhlara bağlı reçeteler: hangi parça işleniyor, hangi takımlar takılı.

    Salt okunur: hiçbir stok/hareket kaydı oluşturmaz veya değiştirmez.
    """
    recipes, machines = await asyncio.gather(
        db.recipes.find({"status": "bound"}, {"_id": 0}).sort("bound_at", -1).to_list(500),
        db.machines.find({}, {"_id": 0, "id": 1, "code": 1, "name": 1, "type": 1}).to_list(2000),
    )
    machine_info = {m.get("id"): m for m in machines}

    rows = []
    total_tools = 0
    total_holders = 0
    for recipe in recipes:
        machine_id = recipe.get("execution_machine_id") or recipe.get("machine_id") or ""
        machine = machine_info.get(machine_id, {})
        snapshot = recipe.get("execution_snapshot") or {}
        lines = snapshot.get("lines") or recipe.get("lines") or []

        # Aynı takım birden fazla satırda geçebilir: ad + kod + türe göre topla.
        grouped = {}
        order = []
        for index, line in enumerate(lines):
            kind = line.get("kind") or "product"
            name = (line.get("name") or "").strip()
            code = (line.get("code") or "").strip()
            key = (kind, code or name, name)
            if key not in grouped:
                grouped[key] = {"kind": kind, "name": name, "code": code, "quantity": 0.0,
                                "tool_no": line.get("tool_no") or "", "order": index}
                order.append(key)
            try:
                grouped[key]["quantity"] += float(line.get("quantity") or 0)
            except (TypeError, ValueError):
                grouped[key]["quantity"] += 0
        tools = [grouped[k] for k in order]
        for tool in tools:
            tool["quantity"] = round(tool["quantity"], 3)
        product_tools = [t for t in tools if t["kind"] == "product"]
        holder_tools = [t for t in tools if t["kind"] == "toolholder"]
        total_tools += len(product_tools)
        total_holders += len(holder_tools)

        rows.append({
            "recipe_id": recipe.get("id", ""),
            "recipe_name": recipe.get("name", ""),
            "workpiece_name": recipe.get("workpiece_name", ""),
            "operation_no": recipe.get("operation_no", ""),
            "execution_no": recipe.get("execution_no", 1),
            "bound_at": recipe.get("bound_at"),
            "bound_by": recipe.get("bound_by", ""),
            "machine_id": machine_id,
            "machine_code": machine.get("code") or recipe.get("execution_machine_code") or "",
            "machine_name": machine.get("name") or recipe.get("execution_machine_name") or recipe.get("machine_name", ""),
            "machine_type": machine.get("type") or "",
            "tool_count": len(product_tools),
            "toolholder_count": len(holder_tools),
            "tools": tools,
        })

    return {
        "items": rows,
        "summary": {
            "active_machines": len({r["machine_id"] or r["machine_name"] for r in rows}),
            "bound_recipes": len(rows),
            "tools": total_tools,
            "toolholders": total_holders,
        },
    }


# ---------- Consumption detail reports ----------
@api.get("/reports/consumption-detail")
async def consumption_detail(user=Depends(get_current_user), personnel_id: Optional[str] = None, machine_id: Optional[str] = None):
    if not personnel_id and not machine_id:
        raise HTTPException(status_code=400, detail="Personel veya tezgâh seçilmelidir")
    movement_filter = {"type": "out"}
    if personnel_id:
        movement_filter["personnel_id"] = personnel_id
    if machine_id:
        movement_filter["machine_id"] = machine_id
    rows = await db.movements.find(movement_filter, {"_id": 0}).sort("created_at", -1).to_list(50000)
    machine_ids = {row.get("machine_id") for row in rows if row.get("machine_id")}
    machine_docs = await db.machines.find({"id": {"$in": list(machine_ids)}}, {"_id": 0, "id": 1, "code": 1, "name": 1}).to_list(2000) if machine_ids else []
    machine_map = {m.get("id"): m for m in machine_docs}
    for row in rows:
        machine = machine_map.get(row.get("machine_id"), {})
        row["machine_code"] = row.get("machine_code") or machine.get("code", "")
        row["machine_name"] = row.get("machine_name") or machine.get("name", "-")
    totals = {}
    for row in rows:
        transaction_date = row.get("transaction_date") or (row.get("created_at", "")[:10] if row.get("created_at") else "-")
        key = (transaction_date, row.get("product_id", ""), row.get("product_code", ""), row.get("product_name", "-"), row.get("machine_id", ""), row.get("machine_code", ""), row.get("machine_name", "-"), row.get("production_product", "") or "-")
        item = totals.setdefault(key, {"transaction_date": key[0], "personnel_name": row.get("personnel_name", "-"), "product_id": key[1], "product_code": key[2], "product_name": key[3], "machine_id": key[4], "machine_code": key[5], "machine_name": key[6], "production_product": key[7], "quantity": 0, "movement_count": 0})
        item["quantity"] += float(row.get("quantity", 0) or 0)
        item["movement_count"] += 1
    return {"rows": list(totals.values()), "movements": rows}


# ---------- Reports (Excel) ----------
def _date_query(date_from, date_to):
    q = {}
    if date_from or date_to:
        transaction_query = {}
        if date_from:
            transaction_query["$gte"] = date_from
        if date_to:
            transaction_query["$lte"] = date_to
        q["$or"] = [
            {"transaction_date": transaction_query},
            {"transaction_date": {"$exists": False}, "created_at": {"$gte": date_from or "", "$lte": (date_to + "T23:59:59") if date_to else "9999-12-31T23:59:59"}},
        ]
    return q


@api.get("/reports/summary")
async def report_summary(user=Depends(get_current_user),
                        date_from: Optional[str] = None, date_to: Optional[str] = None):
    q = _date_query(date_from, date_to)
    movements = await db.movements.find(q, {"_id": 0}).to_list(20000)

    by_product, by_personnel, by_machine = {}, {}, {}
    detail_map = {}
    for m in movements:
        if m.get("type") != "out":
            continue
        pk = m.get("product_name", "-")
        by_product.setdefault(pk, {"qty": 0, "total": 0, "code": m.get("product_code", "")})
        by_product[pk]["qty"] += m.get("quantity", 0)
        by_product[pk]["total"] += m.get("total", 0)
        per = m.get("personnel_name", "-")
        by_personnel.setdefault(per, {"qty": 0, "total": 0})
        by_personnel[per]["qty"] += m.get("quantity", 0)
        by_personnel[per]["total"] += m.get("total", 0)
        mc = m.get("machine_name", "-")
        by_machine.setdefault(mc, {"qty": 0, "total": 0})
        by_machine[mc]["qty"] += m.get("quantity", 0)
        by_machine[mc]["total"] += m.get("total", 0)
        detail_key = (per, mc, m.get("product_name", "-"), m.get("production_product", "-") or "-")
        detail_map.setdefault(detail_key, {"personnel": per, "machine": mc, "tool": m.get("product_name", "-"), "code": m.get("product_code", ""), "production_product": m.get("production_product", "-") or "-", "qty": 0})
        detail_map[detail_key]["qty"] += m.get("quantity", 0)

    return {
        "by_product": [{"name": k, **v} for k, v in by_product.items()],
        "by_personnel": [{"name": k, **v} for k, v in by_personnel.items()],
        "by_machine": [{"name": k, **v} for k, v in by_machine.items()],
        "details": list(detail_map.values()),
        "count": len(movements),
    }


@api.get("/reports/excel")
async def report_excel(user=Depends(get_current_user),
                       date_from: Optional[str] = None, date_to: Optional[str] = None):
    q = _date_query(date_from, date_to)
    movements = await db.movements.find(q, {"_id": 0}).sort("created_at", -1).to_list(50000)
    # Bilemeye gönderilen kayıtlar ayrı koleksiyonda tutulduğu için raporun
    # Hareketler sayfasına açıklayıcı bir hareket satırı olarak eklenir.
    sharpening_records = await db.sharpening_records.find(q, {"_id": 0}).sort("created_at", -1).to_list(50000)
    def _same_sharpening_movement(sr, m):
        if m.get("type") != "out":
            return False
        if sr.get("id") and m.get("sharpening_record_id") == sr.get("id"):
            return True
        if m.get("product_id") != sr.get("product_id"):
            return False
        try:
            if float(m.get("quantity", 0)) != float(sr.get("quantity", 0)):
                return False
        except (TypeError, ValueError):
            return False
        sent_day = str(sr.get("sent_date", ""))[:10]
        movement_day = str(m.get("transaction_date") or m.get("created_at", ""))[:10]
        if not sent_day or sent_day != movement_day:
            return False
        # Eski sürümlerde bileme önce normal stok çıkışı, sonra bileme kaydı olarak
        # tutulmuş olabilir. Önce kesin kayıt bağı ve işlem zamanı kontrol edilir;
        # eski kayıtlarda zaman bağı yoksa aynı gün/miktar ve boş üretim alanı
        # bileme için oluşturulmuş stok çıkışını tekilleştirmek için kullanılır.
        try:
            created_a = datetime.fromisoformat(str(sr.get("created_at", "")).replace("Z", "+00:00"))
            created_b = datetime.fromisoformat(str(m.get("created_at", "")).replace("Z", "+00:00"))
            if created_a.tzinfo is None:
                created_a = created_a.replace(tzinfo=timezone.utc)
            if created_b.tzinfo is None:
                created_b = created_b.replace(tzinfo=timezone.utc)
            if abs((created_a - created_b).total_seconds()) <= 15 * 60:
                return True
        except (TypeError, ValueError, OverflowError):
            pass
        note = f"{m.get('note', '')} {m.get('production_product', '')}".casefold()
        return "bileme" in note or (not m.get("production_product") and not m.get("note"))

    for sr in sharpening_records:
        if any(_same_sharpening_movement(sr, m) for m in movements):
            continue
        movements.append({
            "created_at": sr.get("created_at", ""),
            "transaction_date": sr.get("sent_date", ""),
            "type": "out",
            "product_code": sr.get("product_code", ""),
            "product_name": sr.get("product_name", ""),
            "quantity": sr.get("quantity", 0),
            "personnel_name": sr.get("sent_by", ""),
            "machine_name": "",
            "production_product": "",
            "supplier": sr.get("company", ""),
            "note": sr.get("note", ""),
            "user_name": sr.get("sent_by", ""),
            "sharpening_record_id": sr.get("id", ""),
            "movement_purpose": "Bilemeye gitti",
            "destination": sr.get("company", ""),
            "process_type": sr.get("process_type", ""),
            "helix_length": sr.get("helix_length", ""),
            "diameter": sr.get("diameter", ""),
            "full_length": sr.get("full_length", ""),
        })

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Hareketler"
    ws1.append(["Tarih", "Tip", "İşlem / Amaç", "Çıkış Nedeni", "Çıkış / Hedef", "Bileme İşlemi", "Ürün Kodu", "Ürün Adı", "Miktar",
                "Personel", "Tezgah", "Üretim / İşlenen Ürün", "Helis", "Çap", "Tam Boy", "Tedarikçi", "Not", "Kullanıcı"])
    for m in movements:
        ws1.append([
            m.get("transaction_date") or m.get("created_at", "")[:19].replace("T", " "),
            "GİRİŞ" if m.get("type") == "in" else "ÇIKIŞ",
            m.get("movement_category") or m.get("exit_reason") or ("Bilemeden Gelen" if m.get("sharpening_movement_kind") == "in" else ("Bilemeye Giden" if m.get("sharpening_record_id") else (m.get("movement_purpose") or ("Stok girişi" if m.get("type") == "in" else ("İşleme için verildi" if m.get("machine_name") else "Üretimde kullanım"))))),
            m.get("exit_reason", "") if m.get("type") == "out" else "-",
            m.get("destination") or (m.get("machine_name", "") if m.get("type") == "out" else m.get("supplier", "")),
            m.get("process_type", ""), m.get("product_code", ""), m.get("product_name", ""),
            m.get("quantity", 0), m.get("personnel_name", ""), m.get("machine_name", ""),
            m.get("production_product", ""), m.get("helix_length", ""), m.get("diameter", ""), m.get("full_length", ""),
            m.get("supplier", ""), m.get("note", ""), m.get("user_name", ""),
        ])
    ws1.freeze_panes = "A2"
    ws1.auto_filter.ref = ws1.dimensions

    def _summary(sheet, key, header):
        ws = wb.create_sheet(sheet)
        ws.append(header)
        agg = {}
        for m in movements:
            if m.get("type") != "out":
                continue
            k = m.get(key, "-")
            agg[k] = agg.get(k, 0) + m.get("quantity", 0)
        for k, v in agg.items():
            ws.append([k, v])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    _summary("Ürün Bazlı", "product_name", ["Ürün", "Toplam Miktar"])

    detail_headers = ["İşlem Tarihi", "Personel", "Tezgah", "Kullanılan Uç / Ürün", "Kod", "Üretim / İşlenen Ürün", "Miktar", "Amaç", "Çıkış Nedeni"]
    def _detail_sheet(sheet, sort_key):
        ws = wb.create_sheet(sheet)
        ws.append(detail_headers)
        rows = [m for m in movements if m.get("type") == "out"]
        rows.sort(key=lambda m: (m.get(sort_key, ""), m.get("transaction_date") or m.get("created_at", "")))
        for m in rows:
            ws.append([
                m.get("transaction_date") or m.get("created_at", "")[:10],
                m.get("personnel_name", ""), m.get("machine_name", ""), m.get("product_name", ""),
                m.get("product_code", ""), m.get("production_product", ""), m.get("quantity", 0),
                m.get("movement_category") or m.get("exit_reason") or ("Bilemeye Giden" if m.get("sharpening_record_id") else "Üretimde kullanım"),
                m.get("exit_reason", "") if m.get("type") == "out" else "-",
            ])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    _detail_sheet("Personel Bazlı", "personnel_name")
    _detail_sheet("Tezgah Bazlı", "machine_name")

    detail_ws = wb.create_sheet("Kullanım Detayı")
    detail_ws.append(["Tarih", "Personel", "Tezgah", "Kullanılan Uç / Ürün", "Kod", "Üretim / İşlenen Ürün", "Miktar", "Amaç", "Çıkış Nedeni"])
    for m in movements:
        if m.get("type") != "out":
            continue
        detail_ws.append([
            m.get("transaction_date") or m.get("created_at", "")[:10],
            m.get("personnel_name", ""), m.get("machine_name", ""), m.get("product_name", ""),
            m.get("product_code", ""), m.get("production_product", ""), m.get("quantity", 0),
            m.get("movement_category") or m.get("exit_reason") or ("Bilemeye gönderildi" if m.get("sharpening_record_id") else "Üretimde kullanım"),
            m.get("exit_reason", "") if m.get("type") == "out" else "-",
        ])
    detail_ws.freeze_panes = "A2"
    detail_ws.auto_filter.ref = detail_ws.dimensions

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"rapor_{now_utc().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


def _weekly_window():
    """Kayan haftalık pencere: bugünden geriye 8 gün (bugün dahil)."""
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    start = today - timedelta(days=8)
    return start, today


async def _weekly_data(start, end):
    start_s, end_s = start.isoformat(), end.isoformat()
    created_range = {"$gte": start_s, "$lte": end_s + "T23:59:59"}
    products = await db.products.find({}, {"_id": 0}).to_list(10000)
    movements = await db.movements.find(_date_query(start_s, end_s), {"_id": 0}).to_list(60000)
    glove_movements = await db.glove_movements.find(
        {"$or": [{"transaction_date": {"$gte": start_s, "$lte": end_s}},
                 {"transaction_date": {"$exists": False}, "created_at": created_range},
                 {"transaction_date": None, "created_at": created_range}]},
        {"_id": 0}).to_list(30000)
    toolholder_movements = await db.toolholder_movements.find(
        {"created_at": created_range}, {"_id": 0}).to_list(30000)
    scraps = await db.toolholder_scraps.find(
        {"$or": [{"scrap_date": {"$gte": start_s, "$lte": end_s}},
                 {"scrap_date": {"$exists": False}, "created_at": created_range},
                 {"scrap_date": None, "created_at": created_range}]},
        {"_id": 0}).to_list(10000)
    return {
        "period_from": start,
        "period_to": end,
        "products": products,
        "movements": movements,
        "glove_movements": glove_movements,
        "toolholder_movements": toolholder_movements,
        "scraps": scraps,
    }


def _period_label(start, end):
    months = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
              "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
    return (f"{start.day} {months[start.month - 1]} {start.year} - "
            f"{end.day} {months[end.month - 1]} {end.year}")


@api.get("/reports/weekly/preview")
async def weekly_report_preview(user=Depends(get_current_user)):
    start, end = _weekly_window()
    data = await _weekly_data(start, end)
    products = data["products"]
    in_stock = critical = out_of_stock = 0
    for p in products:
        stock = float(p.get("current_stock") or 0)
        minimum = float(p.get("min_stock") or 0)
        if stock <= 0:
            out_of_stock += 1
        elif stock <= minimum:
            critical += 1
        else:
            in_stock += 1
    outs = [m for m in data["movements"] if m.get("type") == "out"]
    return {
        "period_from": start.isoformat(),
        "period_to": end.isoformat(),
        "period_label": _period_label(start, end),
        "product_count": len(products),
        "in_stock": in_stock,
        "critical": critical,
        "out_of_stock": out_of_stock,
        "usage_count": len(outs),
        "usage_quantity": round(sum(float(m.get("quantity") or 0) for m in outs), 2),
        "glove_count": len([g for g in data["glove_movements"] if g.get("type") == "out"]),
        "glove_quantity": round(sum(float(g.get("quantity") or 0)
                                    for g in data["glove_movements"] if g.get("type") == "out"), 2),
        "toolholder_count": len(data["toolholder_movements"]),
        "scrap_count": len(data["scraps"]),
        "scrap_quantity": round(sum(float(s.get("quantity") or 0) for s in data["scraps"]), 2),
    }


@api.get("/reports/weekly")
async def weekly_report(user=Depends(get_current_user)):
    start, end = _weekly_window()
    data = await _weekly_data(start, end)
    try:
        content = await asyncio.to_thread(build_weekly_report, data)
    except Exception as exc:  # pragma: no cover
        logger.exception("Haftalık rapor üretilemedi")
        raise HTTPException(status_code=500, detail=f"Haftalık rapor oluşturulamadı: {exc}")
    fname = f"haftalik-rapor_{end.isoformat()}.xlsx"
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origin_regex=".*",
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================== Suppliers ====================
@api.get("/suppliers")
async def list_suppliers(user=Depends(get_current_user)):
    return await db.suppliers.find({}, {"_id": 0}).sort("name", 1).to_list(2000)


@api.get("/suppliers/{sid}/materials")
async def supplier_materials(sid: str, date_from: Optional[str] = None, date_to: Optional[str] = None, user=Depends(get_current_user)):
    supplier = await db.suppliers.find_one({"id": sid}, {"_id": 0})
    if not supplier:
        raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    if date_from and date_to:
        try:
            from_dt = datetime.fromisoformat(date_from)
            to_dt = datetime.fromisoformat(date_to)
            if from_dt > to_dt:
                raise HTTPException(status_code=400, detail="Başlangıç tarihi bitiş tarihinden sonra olamaz")
            if (to_dt - from_dt).days > 366:
                raise HTTPException(status_code=400, detail="Tarih aralığı en fazla 1 yıl olabilir")
        except ValueError:
            raise HTTPException(status_code=400, detail="Geçersiz tarih aralığı")
    supplier_match = {"$or": [{"supplier_id": sid}, {"supplier": supplier.get("name", "")}]}
    supplier_orders = await db.orders.find(supplier_match, {"_id": 0, "id": 1}).to_list(5000)
    order_ids = [o["id"] for o in supplier_orders if o.get("id")]
    purchase_match = {"$or": [supplier_match] + ([{"order_id": {"$in": order_ids}}] if order_ids else [])}
    date_match = None
    if date_from or date_to:
        date_query = {}
        if date_from: date_query["$gte"] = date_from
        if date_to: date_query["$lte"] = date_to
        created_query = {"$gte": date_from or "", "$lte": (date_to + "T23:59:59") if date_to else "9999-12-31T23:59:59"}
        date_match = {"$or": [{"transaction_date": date_query}, {"transaction_date": {"$exists": False}, "created_at": created_query}]}
    product_q = {"$and": [{"type": "in"}, purchase_match] + ([date_match] if date_match else [])}
    holder_q = {"$and": [{"type": "in"}, purchase_match] + ([date_match] if date_match else [])}
    movements = await db.movements.find(product_q, {"_id": 0}).sort("created_at", -1).to_list(5000)
    holder_movements = await db.toolholder_movements.find(holder_q, {"_id": 0}).sort("created_at", -1).to_list(5000)
    rows = []
    for m in movements:
        rows.append({**m, "stock_kind": "product", "material_name": m.get("product_name") or m.get("name") or m.get("product_code") or "Ürün", "supplier_name": m.get("supplier") or supplier.get("name", "")})
    for m in holder_movements:
        rows.append({**m, "stock_kind": "toolholder", "material_name": m.get("name") or m.get("toolholder_name") or m.get("toolholder_id") or "Takım Tutucu", "product_code": m.get("product_code") or m.get("code") or "", "supplier_name": m.get("supplier") or supplier.get("name", "")})
    rows.sort(key=lambda row: row.get("transaction_date") or row.get("created_at", ""), reverse=True)
    return {"supplier": supplier, "materials": rows}


@api.post("/suppliers")
async def create_supplier(body: SupplierIn, user=Depends(require_admin)):
    if await db.suppliers.find_one({"name": body.name}):
        raise HTTPException(status_code=400, detail="Bu isimde tedarikçi zaten mevcut")
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat()}
    await db.suppliers.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/suppliers/{sid}")
async def update_supplier(sid: str, body: SupplierIn, user=Depends(require_admin)):
    existing = await db.suppliers.find_one({"id": sid})
    if not existing:
        raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    if body.name != existing["name"] and await db.suppliers.find_one({"name": body.name}):
        raise HTTPException(status_code=400, detail="Bu isimde tedarikçi zaten mevcut")
    await db.suppliers.update_one({"id": sid}, {"$set": body.model_dump()})
    return await db.suppliers.find_one({"id": sid}, {"_id": 0})


@api.delete("/suppliers/{sid}")
async def delete_supplier(sid: str, user=Depends(require_admin)):
    r = await db.suppliers.delete_one({"id": sid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    return {"ok": True}


@api.get("/reports/by-supplier")
async def report_by_supplier(user=Depends(get_current_user),
                             date_from: Optional[str] = None, date_to: Optional[str] = None):
    q = _date_query(date_from, date_to)
    q["type"] = "in"
    movements = await db.movements.find(q, {"_id": 0}).to_list(20000)
    agg = {}
    for m in movements:
        key = m.get("supplier") or "Belirtilmemiş"
        agg.setdefault(key, {"qty": 0, "total": 0, "count": 0})
        agg[key]["qty"] += m.get("quantity", 0)
        agg[key]["total"] += m.get("total", 0)
        agg[key]["count"] += 1
    return [{"name": k, **v} for k, v in sorted(agg.items(), key=lambda x: -x[1]["total"])]


# ==================== Gloves (Eldiven Takip) ====================
@api.get("/gloves")
async def list_gloves(user=Depends(get_current_user)):
    return await db.gloves.find({}, {"_id": 0}).sort("name", 1).to_list(2000)


@api.post("/gloves")
async def create_glove(body: GloveIn, user=Depends(require_admin)):
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat()}
    await db.gloves.insert_one(doc)
    return clean(doc)


@api.put("/gloves/{gid}")
async def update_glove(gid: str, body: GloveIn, user=Depends(require_admin)):
    existing = await db.gloves.find_one({"id": gid})
    if not existing:
        raise HTTPException(status_code=404, detail="Eldiven kaydı bulunamadı")
    await db.gloves.update_one({"id": gid}, {"$set": body.model_dump()})
    return await db.gloves.find_one({"id": gid}, {"_id": 0})


@api.delete("/gloves/{gid}")
async def delete_glove(gid: str, user=Depends(require_admin)):
    result = await db.gloves.delete_one({"id": gid})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Eldiven kaydı bulunamadı")
    return {"ok": True}


@api.post("/gloves/{gid}/in")
async def glove_in(gid: str, body: GloveStockIn, user=Depends(require_admin)):
    glove = await db.gloves.find_one({"id": gid})
    if not glove:
        raise HTTPException(status_code=404, detail="Eldiven kaydı bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    new_stock = float(glove.get("current_stock", 0)) + body.quantity
    await db.gloves.update_one({"id": gid}, {"$set": {"current_stock": new_stock}})
    movement = {
        "id": new_id(), "type": "in", "glove_id": gid, "glove_name": glove.get("name", ""),
        "size": glove.get("size", ""), "brand": glove.get("brand", ""), "quantity": body.quantity,
        "supplier": body.supplier or "", "note": body.note or "", "transaction_date": body.transaction_date or now_utc().date().isoformat(),
        "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now_utc().isoformat(),
    }
    await db.glove_movements.insert_one(movement)
    return {"ok": True, "new_stock": new_stock, "movement": clean(movement)}


@api.post("/gloves/{gid}/out")
async def glove_out(gid: str, body: GloveStockOut, user=Depends(require_admin)):
    glove = await db.gloves.find_one({"id": gid})
    if not glove:
        raise HTTPException(status_code=404, detail="Eldiven kaydı bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    if body.quantity > float(glove.get("current_stock", 0)):
        raise HTTPException(status_code=400, detail="Yetersiz eldiven stoku")
    person = await db.personnel.find_one({"id": body.personnel_id})
    if not person:
        raise HTTPException(status_code=404, detail="Personel bulunamadı")
    new_stock = float(glove.get("current_stock", 0)) - body.quantity
    await db.gloves.update_one({"id": gid}, {"$set": {"current_stock": new_stock}})
    movement = {
        "id": new_id(), "type": "out", "glove_id": gid, "glove_name": glove.get("name", ""),
        "size": glove.get("size", ""), "brand": glove.get("brand", ""), "quantity": body.quantity,
        "personnel_id": person["id"], "personnel_name": f"{person.get('first_name', '')} {person.get('last_name', '')}".strip(),
        "note": body.note or "", "transaction_date": body.transaction_date, "user_id": user["id"],
        "user_name": user.get("name", ""), "created_at": now_utc().isoformat(),
    }
    await db.glove_movements.insert_one(movement)
    return {"ok": True, "new_stock": new_stock, "movement": clean(movement)}


@api.get("/glove-movements")
async def list_glove_movements(user=Depends(get_current_user), glove_id: Optional[str] = None, personnel_id: Optional[str] = None, type: Optional[str] = None):
    query = {}
    if glove_id: query["glove_id"] = glove_id
    if personnel_id: query["personnel_id"] = personnel_id
    if type: query["type"] = type
    return await db.glove_movements.find(query, {"_id": 0}).sort([("transaction_date", -1), ("created_at", -1)]).to_list(5000)


@api.get("/reports/glove-consumption")
async def glove_consumption_report(user=Depends(get_current_user), date_from: Optional[str] = None, date_to: Optional[str] = None):
    query = {"type": "out"}
    if date_from or date_to:
        query["transaction_date"] = {}
        if date_from: query["transaction_date"]["$gte"] = date_from
        if date_to: query["transaction_date"]["$lte"] = date_to
    rows = await db.glove_movements.find(query, {"_id": 0}).sort("transaction_date", -1).to_list(5000)
    totals = {}
    for row in rows:
        key = (row.get("personnel_id", ""), row.get("glove_id", ""), row.get("transaction_date", ""))
        item = totals.setdefault(key, {
            "transaction_date": row.get("transaction_date", ""), "personnel_id": row.get("personnel_id", ""),
            "personnel_name": row.get("personnel_name", ""), "glove_id": row.get("glove_id", ""),
            "glove_name": row.get("glove_name", ""), "size": row.get("size", ""), "brand": row.get("brand", ""),
            "quantity": 0, "movement_count": 0,
        })
        item["quantity"] += float(row.get("quantity", 0) or 0)
        item["movement_count"] += 1
    return list(totals.values())


# ==================== Hareket Geçmişi Raporları ====================
# Hareket Geçmişi sayfası üç sekmeye ayrıldı:
#   1) Personel Sarfiyatı (takım/elmas/uç + eldiven kullanımı)
#   2) Stok Hareketleri (giriş/çıkış toplu liste)
#   3) Ürün / Takım Tutucu hareketleri (tarih aralığında giriş-çıkış detayı)
# Her sekme için ayrı Excel dışa aktarma biçimi var; içe aktarma tek uçtan yapılır.

def _iso_day(value) -> str:
    """'2026-11-24T08:00:00' / '24.11.2026' / '24/11/2026' → '2026-11-24'."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    first = raw.split(" ")[0]
    for sep in (".", "/", "-"):
        parts = first.split(sep)
        if len(parts) == 3 and len(parts[2]) == 4 and parts[0].isdigit() and parts[1].isdigit():
            return f"{parts[2]}-{int(parts[1]):02d}-{int(parts[0]):02d}"
    return raw[:10]


def _in_range(day: str, date_from: Optional[str], date_to: Optional[str]) -> bool:
    if date_from and day and day < date_from:
        return False
    if date_to and day and day > date_to:
        return False
    return True


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return default


def _norm_text(value) -> str:
    text = str(value or "").strip().casefold()
    text = text.replace("ı", "i")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())


@api.get("/reports/personnel-consumption")
async def personnel_consumption_report(
    user=Depends(get_current_user),
    personnel_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    scope: Optional[str] = None,
):
    """Personel bazlı takım/elmas/uç ve eldiven sarfiyatı.

    scope="gloves" yalnızca eldiven, scope="tools" yalnızca takım sarfiyatını hesaplar.
    """
    include_tools = scope not in {"gloves", "glove"}
    include_gloves = scope not in {"tools", "tool"}
    movement_query = {"type": "out"}
    if personnel_id:
        movement_query["personnel_id"] = personnel_id
    raw_tools = []
    if include_tools:
        raw_tools = await db.movements.find(movement_query, {"_id": 0}).sort("created_at", -1).to_list(20000)

    glove_query = {"type": "out"}
    if personnel_id:
        glove_query["personnel_id"] = personnel_id
    raw_gloves = []
    if include_gloves:
        raw_gloves = await db.glove_movements.find(glove_query, {"_id": 0}).sort("created_at", -1).to_list(20000)

    raw_tools = [m for m in raw_tools if _in_range(_iso_day(m.get("transaction_date") or m.get("created_at")), date_from, date_to)]
    raw_gloves = [g for g in raw_gloves if _in_range(_iso_day(g.get("transaction_date") or g.get("created_at")), date_from, date_to)]

    product_ids = sorted({m.get("product_id") for m in raw_tools if m.get("product_id")})
    products = await db.products.find({"id": {"$in": product_ids}}, {"_id": 0}).to_list(5000) if product_ids else []
    product_map = {p["id"]: p for p in products}

    glove_ids = sorted({g.get("glove_id") for g in raw_gloves if g.get("glove_id")})
    glove_docs = await db.gloves.find({"id": {"$in": glove_ids}}, {"_id": 0}).to_list(2000) if glove_ids else []
    glove_map = {g["id"]: g for g in glove_docs}

    tools = []
    for m in raw_tools:
        p = product_map.get(m.get("product_id") or "", {})
        tools.append({
            "id": m.get("id", ""),
            "date": _iso_day(m.get("transaction_date") or m.get("created_at")),
            "product_id": m.get("product_id", ""),
            "product_code": m.get("product_code") or p.get("code", ""),
            "product_name": m.get("product_name") or p.get("name", ""),
            "brand": p.get("brand", ""),
            "category": p.get("category", ""),
            "quality": p.get("quality", ""),
            "unit": p.get("unit", "adet"),
            "current_stock": _num(p.get("current_stock")),
            "min_stock": _num(p.get("min_stock")),
            "quantity": _num(m.get("quantity")),
            "personnel_id": m.get("personnel_id", ""),
            "personnel_name": m.get("personnel_name", ""),
            "machine_code": m.get("machine_code", ""),
            "machine_name": m.get("machine_name", ""),
            "toolholder_code": m.get("toolholder_code", ""),
            "toolholder_name": m.get("toolholder_name", ""),
            "production_product": m.get("production_product", ""),
            "exit_reason": m.get("movement_category") or m.get("exit_reason") or m.get("movement_purpose") or "",
            "note": m.get("note", ""),
            "user_name": m.get("user_name", ""),
            "source": m.get("source", ""),
        })

    gloves = []
    for g in raw_gloves:
        glove_doc = glove_map.get(g.get("glove_id") or "", {})
        gloves.append({
            "id": g.get("id", ""),
            "date": _iso_day(g.get("transaction_date") or g.get("created_at")),
            "glove_id": g.get("glove_id", ""),
            "glove_name": g.get("glove_name", ""),
            "size": g.get("size", ""),
            "brand": g.get("brand", ""),
            "unit": glove_doc.get("unit", "çift"),
            "current_stock": _num(glove_doc.get("current_stock")),
            "min_stock": _num(glove_doc.get("min_stock")),
            "quantity": _num(g.get("quantity")),
            "personnel_id": g.get("personnel_id", ""),
            "personnel_name": g.get("personnel_name", ""),
            "note": g.get("note", ""),
            "user_name": g.get("user_name", ""),
        })

    by_personnel = {}
    for row in tools:
        key = row["personnel_id"] or _norm_text(row["personnel_name"]) or "-"
        item = by_personnel.setdefault(key, {
            "personnel_id": row["personnel_id"], "personnel_name": row["personnel_name"] or "Bilinmeyen",
            "tool_quantity": 0.0, "tool_lines": 0, "glove_quantity": 0.0, "glove_lines": 0,
        })
        item["tool_quantity"] = round(item["tool_quantity"] + row["quantity"], 6)
        item["tool_lines"] += 1
    for row in gloves:
        key = row["personnel_id"] or _norm_text(row["personnel_name"]) or "-"
        item = by_personnel.setdefault(key, {
            "personnel_id": row["personnel_id"], "personnel_name": row["personnel_name"] or "Bilinmeyen",
            "tool_quantity": 0.0, "tool_lines": 0, "glove_quantity": 0.0, "glove_lines": 0,
        })
        item["glove_quantity"] = round(item["glove_quantity"] + row["quantity"], 6)
        item["glove_lines"] += 1

    tool_totals_map = {}
    for row in tools:
        key = row["product_id"] or row["product_code"] or row["product_name"]
        total = tool_totals_map.setdefault(key, {
            "product_id": row["product_id"], "code": row["product_code"], "name": row["product_name"],
            "brand": row["brand"], "category": row["category"], "quality": row["quality"],
            "unit": row["unit"], "quantity": 0.0, "line_count": 0,
            "first_date": row["date"], "last_date": row["date"],
        })
        total["quantity"] = round(total["quantity"] + row["quantity"], 6)
        total["line_count"] += 1
        if row["date"] and (not total["first_date"] or row["date"] < total["first_date"]):
            total["first_date"] = row["date"]
        if row["date"] and row["date"] > total["last_date"]:
            total["last_date"] = row["date"]
    tool_totals = sorted(tool_totals_map.values(), key=lambda x: (-x["quantity"], _norm_text(x["name"])))

    glove_totals_map = {}
    for row in gloves:
        key = row["glove_id"] or f'{row["glove_name"]}|{row["size"]}'
        total = glove_totals_map.setdefault(key, {
            "glove_id": row["glove_id"], "name": row["glove_name"], "size": row["size"], "brand": row["brand"],
            "quantity": 0.0, "line_count": 0, "first_date": row["date"], "last_date": row["date"],
        })
        total["quantity"] = round(total["quantity"] + row["quantity"], 6)
        total["line_count"] += 1
        if row["date"] and (not total["first_date"] or row["date"] < total["first_date"]):
            total["first_date"] = row["date"]
        if row["date"] and row["date"] > total["last_date"]:
            total["last_date"] = row["date"]
    glove_totals = sorted(glove_totals_map.values(), key=lambda x: (-x["quantity"], _norm_text(x["name"])))

    monthly_map = {}
    for row in tools:
        month = (row["date"] or "")[:7]
        if not month:
            continue
        bucket = monthly_map.setdefault(month, {"month": month, "tool_quantity": 0.0, "glove_quantity": 0.0, "line_count": 0})
        bucket["tool_quantity"] = round(bucket["tool_quantity"] + row["quantity"], 6)
        bucket["line_count"] += 1
    for row in gloves:
        month = (row["date"] or "")[:7]
        if not month:
            continue
        bucket = monthly_map.setdefault(month, {"month": month, "tool_quantity": 0.0, "glove_quantity": 0.0, "line_count": 0})
        bucket["glove_quantity"] = round(bucket["glove_quantity"] + row["quantity"], 6)
        bucket["line_count"] += 1
    monthly = sorted(monthly_map.values(), key=lambda x: x["month"])

    summary = {
        "tool_quantity": round(sum(row["quantity"] for row in tools), 6),
        "tool_lines": len(tools),
        "tool_items": len({row["product_id"] or row["product_code"] or row["product_name"] for row in tools}),
        "glove_quantity": round(sum(row["quantity"] for row in gloves), 6),
        "glove_lines": len(gloves),
        "glove_items": len({row["glove_id"] or row["glove_name"] for row in gloves}),
        "personnel_count": len(by_personnel),
        "date_from": date_from or "",
        "date_to": date_to or "",
    }
    return {
        "tools": tools,
        "gloves": gloves,
        "summary": summary,
        "by_personnel": sorted(by_personnel.values(), key=lambda x: _norm_text(x["personnel_name"])),
        "tool_totals": tool_totals,
        "glove_totals": glove_totals,
        "monthly": monthly,
    }


@api.get("/reports/stock-movements")
async def stock_movements_report(
    user=Depends(get_current_user),
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    type: Optional[str] = None,
    q: Optional[str] = None,
):
    """Ürün stok giriş/çıkışlarının toplu listesi."""
    query = {}
    if type in {"in", "out"}:
        query["type"] = type
    raw = await db.movements.find(query, {"_id": 0}).sort("created_at", -1).to_list(20000)
    needle = _norm_text(q)
    rows = []
    for m in raw:
        day = _iso_day(m.get("transaction_date") or m.get("created_at"))
        if not _in_range(day, date_from, date_to):
            continue
        row = {
            "id": m.get("id", ""),
            "date": day,
            "type": m.get("type", ""),
            "type_label": "Giriş" if m.get("type") == "in" else "Çıkış",
            "product_id": m.get("product_id", ""),
            "product_code": m.get("product_code", ""),
            "product_name": m.get("product_name", ""),
            "quantity": _num(m.get("quantity")),
            "personnel_name": m.get("personnel_name", ""),
            "machine_code": m.get("machine_code", ""),
            "machine_name": m.get("machine_name", ""),
            "toolholder_code": m.get("toolholder_code", ""),
            "toolholder_name": m.get("toolholder_name", ""),
            "exit_reason": m.get("movement_category") or m.get("exit_reason") or m.get("movement_purpose") or "",
            "supplier": m.get("supplier", ""),
            "note": m.get("note", ""),
            "user_name": m.get("user_name", ""),
            "stock_before": m.get("stock_before"),
            "stock_after": m.get("stock_after"),
            "source": m.get("source", ""),
        }
        if needle:
            hay = _norm_text(" ".join(str(row.get(k) or "") for k in (
                "product_code", "product_name", "personnel_name", "machine_name", "machine_code",
                "exit_reason", "supplier", "note", "user_name")))
            if needle not in hay:
                continue
        rows.append(row)
    product_ids = sorted({row["product_id"] for row in rows if row.get("product_id")})
    product_units = await db.products.find({"id": {"$in": product_ids}}, {"_id": 0, "id": 1, "unit": 1}).to_list(5000) if product_ids else []
    unit_map = {p["id"]: p.get("unit", "") for p in product_units}
    totals_map = {}
    monthly_map = {}
    for row in rows:
        key = row.get("product_id") or row.get("product_code") or row.get("product_name")
        total = totals_map.setdefault(key, {
            "product_id": row.get("product_id", ""), "code": row.get("product_code", ""),
            "name": row.get("product_name", ""), "unit": unit_map.get(row.get("product_id"), ""),
            "in_quantity": 0.0, "out_quantity": 0.0, "line_count": 0,
        })
        if row["type"] == "in":
            total["in_quantity"] = round(total["in_quantity"] + row["quantity"], 6)
        else:
            total["out_quantity"] = round(total["out_quantity"] + row["quantity"], 6)
        total["line_count"] += 1
        month = (row.get("date") or "")[:7]
        if month:
            bucket = monthly_map.setdefault(month, {"month": month, "in_quantity": 0.0, "out_quantity": 0.0, "line_count": 0})
            if row["type"] == "in":
                bucket["in_quantity"] = round(bucket["in_quantity"] + row["quantity"], 6)
            else:
                bucket["out_quantity"] = round(bucket["out_quantity"] + row["quantity"], 6)
            bucket["line_count"] += 1
    product_totals = []
    for total in totals_map.values():
        total["net"] = round(total["in_quantity"] - total["out_quantity"], 6)
        product_totals.append(total)
    product_totals.sort(key=lambda x: (-(x["in_quantity"] + x["out_quantity"]), _norm_text(x["name"])))
    monthly = sorted(monthly_map.values(), key=lambda x: x["month"])
    for bucket in monthly:
        bucket["net"] = round(bucket["in_quantity"] - bucket["out_quantity"], 6)

    in_quantity = round(sum(r["quantity"] for r in rows if r["type"] == "in"), 6)
    out_quantity = round(sum(r["quantity"] for r in rows if r["type"] == "out"), 6)
    return {
        "rows": rows,
        "summary": {
            "in_quantity": in_quantity, "out_quantity": out_quantity,
            "net": round(in_quantity - out_quantity, 6), "line_count": len(rows),
            "date_from": date_from or "", "date_to": date_to or "",
        },
        "product_totals": product_totals,
        "monthly": monthly,
    }


@api.get("/reports/item-movements")
async def item_movements_report(
    user=Depends(get_current_user),
    product_id: Optional[str] = None,
    toolholder_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    """Seçilen ürün veya takım tutucunun tarih aralığındaki giriş/çıkış detayı."""
    if not product_id and not toolholder_id:
        raise HTTPException(status_code=400, detail="Ürün veya takım tutucu seçilmelidir")

    rows = []
    if product_id:
        product = await db.products.find_one({"id": product_id}, {"_id": 0})
        if not product:
            raise HTTPException(status_code=404, detail="Ürün bulunamadı")
        raw = await db.movements.find({"product_id": product_id}, {"_id": 0}).sort("created_at", -1).to_list(20000)
        for m in raw:
            day = _iso_day(m.get("transaction_date") or m.get("created_at"))
            if not _in_range(day, date_from, date_to):
                continue
            rows.append({
                "id": m.get("id", ""),
                "date": day,
                "type": m.get("type", ""),
                "type_label": "Giriş" if m.get("type") == "in" else "Çıkış",
                "quantity": _num(m.get("quantity")),
                "personnel_name": m.get("personnel_name", ""),
                "machine_code": m.get("machine_code", ""),
                "machine_name": m.get("machine_name", ""),
                "toolholder_code": m.get("toolholder_code", ""),
                "toolholder_name": m.get("toolholder_name", ""),
                "exit_reason": m.get("movement_category") or m.get("exit_reason") or m.get("movement_purpose") or "",
                "supplier": m.get("supplier", ""),
                "note": m.get("note", ""),
                "user_name": m.get("user_name", ""),
                "stock_before": m.get("stock_before"),
                "stock_after": m.get("stock_after"),
                "source": m.get("source", ""),
            })
        item = {
            "kind": "product", "id": product.get("id", ""), "code": product.get("code", ""),
            "name": product.get("name", ""), "brand": product.get("brand", ""),
            "category": product.get("category", ""), "quality": product.get("quality", ""),
            "unit": product.get("unit", "adet"),
            "current_stock": _num(product.get("current_stock")),
            "min_stock": _num(product.get("min_stock")),
        }
    else:
        holder = await db.toolholders.find_one({"id": toolholder_id}, {"_id": 0})
        if not holder:
            raise HTTPException(status_code=404, detail="Takım tutucu bulunamadı")
        raw = await db.toolholder_movements.find({"tool_holder_id": toolholder_id}, {"_id": 0}).sort("created_at", -1).to_list(20000)
        for m in raw:
            day = _iso_day(m.get("transaction_date") or m.get("created_at"))
            if not _in_range(day, date_from, date_to):
                continue
            rows.append({
                "id": m.get("id", ""),
                "date": day,
                "type": m.get("type", ""),
                "type_label": "Giriş" if m.get("type") == "in" else "Çıkış",
                "quantity": _num(m.get("quantity")),
                "personnel_name": m.get("personnel_name", ""),
                "machine_code": m.get("machine_code", ""),
                "machine_name": m.get("machine_name", ""),
                "toolholder_code": "",
                "toolholder_name": "",
                "exit_reason": m.get("movement_category", ""),
                "supplier": m.get("supplier", ""),
                "note": m.get("note", ""),
                "user_name": m.get("user_name", ""),
                "stock_before": m.get("stock_before"),
                "stock_after": m.get("stock_after"),
                "source": m.get("source", ""),
            })
        item = {
            "kind": "toolholder", "id": holder.get("id", ""), "code": holder.get("code", ""),
            "name": holder.get("name", ""), "brand": holder.get("brand", ""),
            "category": holder.get("holder_type") or holder.get("type", ""), "quality": "",
            "unit": "adet",
            "current_stock": _num(holder.get("current_stock")),
            "min_stock": _num(holder.get("min_stock")),
            "length": holder.get("length", ""), "diameter": holder.get("diameter", ""),
        }

    monthly_map = {}
    personnel_map = {}
    for row in rows:
        month = (row.get("date") or "")[:7]
        if month:
            bucket = monthly_map.setdefault(month, {"month": month, "in_quantity": 0.0, "out_quantity": 0.0, "line_count": 0})
            if row["type"] == "in":
                bucket["in_quantity"] = round(bucket["in_quantity"] + row["quantity"], 6)
            else:
                bucket["out_quantity"] = round(bucket["out_quantity"] + row["quantity"], 6)
            bucket["line_count"] += 1
        person_name = row.get("personnel_name") or "Belirtilmemiş"
        person = personnel_map.setdefault(person_name, {"personnel_name": person_name, "in_quantity": 0.0, "out_quantity": 0.0, "line_count": 0})
        if row["type"] == "in":
            person["in_quantity"] = round(person["in_quantity"] + row["quantity"], 6)
        else:
            person["out_quantity"] = round(person["out_quantity"] + row["quantity"], 6)
        person["line_count"] += 1
    monthly = sorted(monthly_map.values(), key=lambda x: x["month"])
    for bucket in monthly:
        bucket["net"] = round(bucket["in_quantity"] - bucket["out_quantity"], 6)
    personnel_totals = sorted(personnel_map.values(), key=lambda x: (-x["out_quantity"], _norm_text(x["personnel_name"])))
    for person in personnel_totals:
        person["net"] = round(person["in_quantity"] - person["out_quantity"], 6)

    in_quantity = round(sum(r["quantity"] for r in rows if r["type"] == "in"), 6)
    out_quantity = round(sum(r["quantity"] for r in rows if r["type"] == "out"), 6)
    return {
        "item": item,
        "rows": rows,
        "summary": {
            "in_quantity": in_quantity, "out_quantity": out_quantity,
            "net": round(in_quantity - out_quantity, 6), "line_count": len(rows),
            "date_from": date_from or "", "date_to": date_to or "",
        },
        "monthly": monthly,
        "personnel_totals": personnel_totals,
    }


class ImportMovementRow(BaseModel):
    kind: str = "product"  # product | toolholder | glove
    type: str = "out"      # in | out
    product_code: Optional[str] = ""
    product_name: Optional[str] = ""
    toolholder_code: Optional[str] = ""
    toolholder_name: Optional[str] = ""
    glove_name: Optional[str] = ""
    glove_size: Optional[str] = ""
    quantity: float = 0
    transaction_date: Optional[str] = ""
    personnel_name: Optional[str] = ""
    machine_code: Optional[str] = ""
    machine_name: Optional[str] = ""
    exit_reason: Optional[str] = ""
    note: Optional[str] = ""
    supplier: Optional[str] = ""
    key: Optional[str] = ""


class ImportMovementsIn(BaseModel):
    rows: List[ImportMovementRow] = []
    dry_run: bool = False


@api.post("/import/movements")
async def import_movements(body: ImportMovementsIn, user=Depends(require_admin)):
    """Excel'den okunan hareketleri içe aktarır.

    dry_run=True iken hiçbir kayıt yazılmaz; yalnızca önizleme döner.
    Aynı satır iki kez aktarılmasın diye import_key ile mükerrer kontrolü yapılır.
    Stok eksiye düşebilir (sayım düzeltmesi serbest).
    """
    if not body.rows:
        raise HTTPException(status_code=400, detail="İçe aktarılacak satır bulunamadı")
    if len(body.rows) > 2000:
        raise HTTPException(status_code=400, detail="Tek seferde en fazla 2000 satır aktarılabilir")

    products = await db.products.find({}, {"_id": 0}).to_list(20000)
    toolholders = await db.toolholders.find({}, {"_id": 0}).to_list(20000)
    gloves = await db.gloves.find({}, {"_id": 0}).to_list(5000)
    personnel = await db.personnel.find({}, {"_id": 0}).to_list(5000)
    machines = await db.machines.find({}, {"_id": 0}).to_list(5000)

    product_by_code = {_norm_text(p.get("code")): p for p in products if p.get("code")}
    product_by_name = {}
    for p in products:
        product_by_name.setdefault(_norm_text(p.get("name")), p)
    holder_by_code = {_norm_text(h.get("code")): h for h in toolholders if h.get("code")}
    holder_by_name = {}
    for h in toolholders:
        holder_by_name.setdefault(_norm_text(h.get("name")), h)
    glove_index = {}
    for g in gloves:
        glove_index.setdefault(_norm_text(g.get("name")), g)
        if g.get("size"):
            glove_index.setdefault(f"{_norm_text(g.get('name'))}|{_norm_text(g.get('size'))}", g)
    personnel_index = {}
    for p in personnel:
        full = f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
        personnel_index[_norm_text(full)] = p
    machine_index = {}
    for m in machines:
        if m.get("code"):
            machine_index[_norm_text(m.get("code"))] = m
        machine_index.setdefault(_norm_text(m.get("name")), m)

    stock_state = {p["id"]: _num(p.get("current_stock")) for p in products}
    holder_state = {h["id"]: _num(h.get("current_stock")) for h in toolholders}
    glove_state = {g["id"]: _num(g.get("current_stock")) for g in gloves}

    today = now_utc().date().isoformat()
    created = 0
    skipped = []
    planned = []
    seen_keys = set()

    for index, row in enumerate(body.rows):
        row_no = index + 1
        kind = _norm_text(row.kind) or "product"
        if kind not in {"product", "toolholder", "glove"}:
            skipped.append({"row": row_no, "reason": f"Geçersiz kayıt türü: {row.kind}"})
            continue
        type_value = _norm_text(row.type)
        if type_value in {"in", "giris", "girdi", "alim", "gelen", "stok giris"}:
            movement_type = "in"
        elif type_value in {"out", "cikis", "cikan", "giden", "sarf", "kullanim", "stok cikis"}:
            movement_type = "out"
        else:
            skipped.append({"row": row_no, "reason": f"Geçersiz tip: {row.type or '(boş)'} (Giriş/Çıkış yazın)"})
            continue
        quantity = _num(row.quantity)
        if quantity <= 0:
            skipped.append({"row": row_no, "reason": "Miktar 0'dan büyük olmalı"})
            continue
        day = _iso_day(row.transaction_date) or today
        if len(day) != 10:
            skipped.append({"row": row_no, "reason": f"Tarih okunamadı: {row.transaction_date}"})
            continue

        person = personnel_index.get(_norm_text(row.personnel_name)) if row.personnel_name else None
        machine = None
        if row.machine_code:
            machine = machine_index.get(_norm_text(row.machine_code))
        if not machine and row.machine_name:
            machine = machine_index.get(_norm_text(row.machine_name))

        entity = None
        if kind == "product":
            if row.product_code:
                entity = product_by_code.get(_norm_text(row.product_code))
            if not entity and row.product_name:
                entity = product_by_name.get(_norm_text(row.product_name))
            if not entity:
                skipped.append({"row": row_no, "reason": f"Ürün bulunamadı: {row.product_code or row.product_name or '(boş)'}"})
                continue
        elif kind == "toolholder":
            if row.toolholder_code:
                entity = holder_by_code.get(_norm_text(row.toolholder_code))
            if not entity and row.toolholder_name:
                entity = holder_by_name.get(_norm_text(row.toolholder_name))
            if not entity:
                skipped.append({"row": row_no, "reason": f"Takım tutucu bulunamadı: {row.toolholder_code or row.toolholder_name or '(boş)'}"})
                continue
        else:
            lookup = _norm_text(row.glove_name)
            if row.glove_size:
                entity = glove_index.get(f"{lookup}|{_norm_text(row.glove_size)}")
            entity = entity or glove_index.get(lookup)
            if not entity:
                skipped.append({"row": row_no, "reason": f"Eldiven bulunamadı: {row.glove_name or '(boş)'}"})
                continue

        entity_id = entity["id"]
        collection = db.movements if kind == "product" else (db.toolholder_movements if kind == "toolholder" else db.glove_movements)
        import_key = "|".join([
            kind, movement_type, entity_id, f"{quantity:g}", day,
            person["id"] if person else "",
            _norm_text(row.key) or _norm_text(row.note)[:60],
        ])
        if import_key in seen_keys:
            skipped.append({"row": row_no, "reason": "Dosya içinde aynı satır birden fazla var"})
            continue
        if await collection.find_one({"import_key": import_key}):
            skipped.append({"row": row_no, "reason": "Bu satır daha önce aktarılmış (mükerrer)"})
            continue
        natural_query = {"type": movement_type, "quantity": quantity, "transaction_date": day}
        if kind == "product":
            natural_query["product_id"] = entity_id
        elif kind == "toolholder":
            natural_query["tool_holder_id"] = entity_id
        else:
            natural_query["glove_id"] = entity_id
        if person:
            natural_query["personnel_id"] = person["id"]
        if await collection.find_one(natural_query):
            skipped.append({"row": row_no, "reason": "Aynı gün, aynı tip ve miktarda kayıt zaten var (mükerrer)"})
            continue
        seen_keys.add(import_key)

        if kind == "product":
            before = stock_state.get(entity_id, 0.0)
        elif kind == "toolholder":
            before = holder_state.get(entity_id, 0.0)
        else:
            before = glove_state.get(entity_id, 0.0)
        after = round(before + quantity if movement_type == "in" else before - quantity, 6)

        name_text = entity.get("name") or ""
        label = f"{entity['code']} — {name_text}" if entity.get("code") else name_text
        planned.append({
            "row": row_no, "kind": kind, "type": movement_type, "date": day,
            "name": label.strip(), "quantity": quantity,
            "personnel_name": (f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else ""),
            "stock_before": before, "stock_after": after,
        })
        if body.dry_run:
            created += 1
            if kind == "product":
                stock_state[entity_id] = after
            elif kind == "toolholder":
                holder_state[entity_id] = after
            else:
                glove_state[entity_id] = after
            continue

        if kind == "product":
            stock_state[entity_id] = after
            await db.products.update_one({"id": entity_id}, {"$set": {"current_stock": after}})
            movement = {
                "id": new_id(), "type": movement_type, "product_id": entity_id,
                "product_code": entity.get("code", ""), "product_name": entity.get("name", ""),
                "quantity": quantity, "unit_price": 0, "total": 0,
                "personnel_id": person["id"] if person else "",
                "personnel_name": f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else "",
                "machine_id": machine["id"] if machine else "",
                "machine_code": machine.get("code", "") if machine else "",
                "machine_name": machine.get("name", "") if machine else "",
                "exit_reason": (row.exit_reason or "").strip() if movement_type == "out" else "",
                "movement_purpose": (row.exit_reason or "").strip() if movement_type == "out" else "",
                "supplier": (row.supplier or "").strip(),
                "note": (row.note or "").strip(),
                "user_id": user["id"], "user_name": user["name"],
                "created_at": now_utc().isoformat(), "transaction_date": day,
                "stock_before": before, "stock_after": after, "stock_went_negative": after < 0,
                "source": "excel_import", "import_key": import_key,
            }
            await db.movements.insert_one(movement)
        elif kind == "toolholder":
            holder_state[entity_id] = after
            await db.toolholders.update_one({"id": entity_id}, {"$set": {"current_stock": after}})
            movement = {
                "id": new_id(), "type": movement_type, "tool_holder_id": entity_id,
                "name": entity.get("name", ""), "brand": entity.get("brand", ""),
                "holder_type": entity.get("type", ""), "quantity": quantity,
                "personnel_id": person["id"] if person else "",
                "personnel_name": f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else "",
                "machine_id": machine["id"] if machine else "",
                "machine_code": machine.get("code", "") if machine else "",
                "machine_name": machine.get("name", "") if machine else "",
                "supplier": (row.supplier or "").strip(), "note": (row.note or "").strip(),
                "user_id": user["id"], "user_name": user["name"],
                "created_at": now_utc().isoformat(), "transaction_date": day,
                "stock_before": before, "stock_after": after, "stock_went_negative": after < 0,
                "source": "excel_import", "import_key": import_key,
            }
            await db.toolholder_movements.insert_one(movement)
        else:
            glove_state[entity_id] = after
            await db.gloves.update_one({"id": entity_id}, {"$set": {"current_stock": after}})
            movement = {
                "id": new_id(), "type": movement_type, "glove_id": entity_id,
                "glove_name": entity.get("name", ""), "size": entity.get("size", ""),
                "brand": entity.get("brand", ""), "quantity": quantity,
                "personnel_id": person["id"] if person else "",
                "personnel_name": f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else "",
                "note": (row.note or "").strip(),
                "user_id": user["id"], "user_name": user["name"],
                "created_at": now_utc().isoformat(), "transaction_date": day,
                "stock_before": before, "stock_after": after, "stock_went_negative": after < 0,
                "source": "excel_import", "import_key": import_key,
            }
            await db.glove_movements.insert_one(movement)
        created += 1

    return {
        "dry_run": body.dry_run,
        "created": created,
        "skipped": skipped,
        "planned": planned[:200],
        "total": len(body.rows),
    }


# ==================== Tool Holders (Takım Tutucular) ====================
@api.get("/toolholders")
async def list_toolholders(user=Depends(get_current_user)):
    holders = await db.toolholders.find(
        {},
        {"_id": 0, "image_url": 0, "diamond_image_url": 0},
    ).sort("name", 1).to_list(2000)
    for holder in holders:
        holder["image_url"] = holder.pop("thumb", "") or ""
        holder["diamond_image_url"] = holder.pop("diamond_thumb", "") or ""
    return holders


@api.get("/toolholders/{tid}/images")
async def toolholder_images(tid: str, user=Depends(get_current_user)):
    holder = await db.toolholders.find_one(
        {"id": tid},
        {"_id": 0, "image_url": 1, "diamond_image_url": 1},
    )
    if not holder:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    return {
        "image_url": holder.get("image_url", "") or "",
        "diamond_image_url": holder.get("diamond_image_url", "") or "",
    }


@api.get("/toolholders-images")
async def toolholder_full_images(ids: str = "", user=Depends(get_current_user)):
    id_list = [item.strip() for item in ids.split(",") if item.strip()][:60]
    if not id_list:
        return {"items": []}
    docs = await db.toolholders.find(
        {"id": {"$in": id_list}},
        {"_id": 0, "id": 1, "image_url": 1, "diamond_image_url": 1},
    ).to_list(60)
    return {"items": docs}


@api.post("/toolholders")
async def create_toolholder(body: ToolHolderIn_Model, user=Depends(require_admin)):
    doc = {**body.model_dump(), "id": new_id(), "created_at": now_utc().isoformat()}
    await db.toolholders.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/toolholders/{tid}")
async def update_toolholder(tid: str, body: ToolHolderIn_Model, user=Depends(require_admin)):
    existing = await db.toolholders.find_one({"id": tid})
    if not existing:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    await db.toolholders.update_one({"id": tid}, {"$set": body.model_dump()})
    return await db.toolholders.find_one({"id": tid}, {"_id": 0})


@api.delete("/toolholders/{tid}")
async def delete_toolholder(tid: str, user=Depends(require_admin)):
    r = await db.toolholders.delete_one({"id": tid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    return {"ok": True}


@api.post("/toolholders/{tid}/in")
async def toolholder_in(tid: str, body: ToolHolderStockIn, user=Depends(require_admin)):
    """Takımhaneye giriş: stok artar."""
    h = await db.toolholders.find_one({"id": tid})
    if not h:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    new_stock = h.get("current_stock", 0) + body.quantity
    await db.toolholders.update_one({"id": tid}, {"$set": {"current_stock": new_stock}})
    mv = {
        "id": new_id(), "type": "in", "tool_holder_id": h["id"], "name": h["name"],
        "brand": h.get("brand", ""), "holder_type": h.get("type", ""),
        "length": h.get("length", ""), "diameter": h.get("diameter", ""),
        "quantity": body.quantity,
        "supplier": body.supplier or "", "supplier_id": body.supplier_id or "",
        "note": body.note or "",
        "user_id": user["id"], "user_name": user["name"],
        "created_at": now_utc().isoformat(),
    }
    await db.toolholder_movements.insert_one(mv)
    return {"ok": True, "new_stock": new_stock, "movement": clean(mv)}


@api.post("/toolholders/{tid}/out")
async def toolholder_out(tid: str, body: ToolHolderStockOut, user=Depends(require_admin)):
    """Tezgaha çıkış: hangi tezgaha bağlandığı bilgisi ile stoktan düşer."""
    h = await db.toolholders.find_one({"id": tid})
    if not h:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Miktar 0'dan büyük olmalı")
    if body.quantity > h.get("current_stock", 0):
        raise HTTPException(status_code=400, detail="Yetersiz stok")
    machine = await db.machines.find_one({"id": body.machine_id})
    if not machine:
        raise HTTPException(status_code=404, detail="Tezgah bulunamadı")
    personnel = None
    if body.personnel_id:
        personnel = await db.personnel.find_one({"id": body.personnel_id})
    new_stock = h["current_stock"] - body.quantity
    await db.toolholders.update_one({"id": tid}, {"$set": {"current_stock": new_stock}})
    mv = {
        "id": new_id(), "type": "out", "tool_holder_id": h["id"], "name": h["name"],
        "brand": h.get("brand", ""), "holder_type": h.get("type", ""),
        "length": h.get("length", ""), "diameter": h.get("diameter", ""),
        "quantity": body.quantity,
        "machine_id": machine["id"], "machine_name": machine["name"],
        "machine_code": machine.get("code", ""),
        "personnel_id": personnel["id"] if personnel else "",
        "personnel_name": f"{personnel['first_name']} {personnel['last_name']}" if personnel else "",
        "note": body.note or "",
        "user_id": user["id"], "user_name": user["name"],
        "created_at": now_utc().isoformat(),
    }
    await db.toolholder_movements.insert_one(mv)
    return {"ok": True, "new_stock": new_stock, "movement": clean(mv)}


@api.get("/toolholder-scraps")
async def list_toolholder_scraps(user=Depends(get_current_user), limit: int = 500):
    # Yeni detaylı kayıtlar toolholder_scraps koleksiyonunda tutulur. Eski
    # sürümlerde hızlı hurda işlemleri yalnızca hareket geçmişine yazıldığı
    # için, geçmiş kayıtları da burada birleştiriyoruz. Böylece migration
    # yapılmadan eski kayıtlar kaybolmuş gibi görünmez.
    records = await db.toolholder_scraps.find({}, {"_id": 0}).sort("created_at", -1).to_list(limit)
    known_ids = {str(item.get("id")) for item in records if item.get("id")}
    remaining = max(limit - len(records), 0)
    if remaining:
        legacy = await db.toolholder_movements.find(
            {"type": {"$in": ["scrap", "recipe_scrap"]}}, {"_id": 0}
        ).sort("created_at", -1).to_list(remaining)
        for item in legacy:
            item_id = str(item.get("scrap_id") or item.get("id") or "")
            if item_id in known_ids:
                continue
            item["id"] = item_id or new_id()
            item.setdefault("scrap_date", (item.get("created_at") or "")[:10])
            item.setdefault("scrap_reason", item.get("reason") or "Hurda / Kullanım dışı")
            item.setdefault("description", item.get("note") or "")
            item.setdefault("operator_name", item.get("user_name") or "")
            item.setdefault("stock_type", "holder")
            records.append(item)
            known_ids.add(item["id"])
    remaining = max(limit - len(records), 0)
    if remaining:
        legacy = await db.movements.find(
            {"type": {"$in": ["scrap", "recipe_scrap"]}}, {"_id": 0}
        ).sort("created_at", -1).to_list(remaining)
        for item in legacy:
            item_id = str(item.get("scrap_id") or item.get("id") or "")
            if item_id in known_ids:
                continue
            item["id"] = item_id or new_id()
            item.setdefault("scrap_date", item.get("transaction_date") or (item.get("created_at") or "")[:10])
            item.setdefault("scrap_reason", item.get("reason") or "Hurda / Kullanım dışı")
            item.setdefault("description", item.get("note") or "")
            item.setdefault("operator_name", item.get("user_name") or "")
            item.setdefault("name", item.get("product_name") or "")
            item.setdefault("code", item.get("product_code") or "")
            item.setdefault("stock_type", "product")
            records.append(item)
            known_ids.add(item["id"])
    return sorted(records, key=lambda item: str(item.get("created_at") or item.get("scrap_date") or ""), reverse=True)[:limit]


@api.post("/toolholders/{tid}/scrap")
async def toolholder_scrap(tid: str, body: ToolHolderScrapIn, user=Depends(require_admin)):
    holder = await db.toolholders.find_one({"id": tid})
    if not holder:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Hurda miktarı 0'dan büyük olmalı")
    if body.quantity > float(holder.get("current_stock", 0)):
        raise HTTPException(status_code=400, detail="Hurda miktarı mevcut stoktan fazla olamaz")
    if not body.scrap_reason.strip():
        raise HTTPException(status_code=400, detail="Hurda nedeni zorunludur")
    new_stock = round(float(holder.get("current_stock", 0)) - body.quantity, 6)
    async def personnel_name(pid: str) -> str:
        if not pid:
            return ""
        person = await db.personnel.find_one({"id": pid})
        return f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else ""
    operator_name = await personnel_name(body.operator_personnel_id or "") or user.get("name", "")
    approver_name = await personnel_name(body.approver_personnel_id or "") or body.approved_by or ""
    witness_name = await personnel_name(body.witness_personnel_id or "") or body.witness or ""
    machine = await db.machines.find_one({"id": body.machine_id}) if body.machine_id else None
    now = now_utc().isoformat()
    counter = await db.counters.find_one_and_update({"_id": "toolholder_scrap_record"}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    record_no = f"YAZKANİŞLEME{int(counter.get('value', 1)):06d}"
    doc = {
        "id": new_id(), "record_no": record_no, "tool_holder_id": holder["id"], "name": holder.get("name", ""),
        "brand": holder.get("brand", ""), "holder_type": holder.get("type", ""),
        "cutting_tool_code_name": holder.get("cutting_tool_code_name", ""),
        "length": holder.get("length", ""), "diameter": holder.get("diameter", ""),
        "quantity": body.quantity, "unit": "adet", "scrap_reason": body.scrap_reason.strip(),
        "description": body.description or "", "scrap_date": body.scrap_date,
        "location": body.location or holder.get("location", ""), "approved_by": body.approved_by or "",
        "witness": witness_name, "prepared_by": body.prepared_by or "Abdullah Tetik", "foreman_name": body.foreman_name or "Celal", "machine_id": body.machine_id or "", "machine_name": machine.get("name", "") if machine else "", "machine_code": machine.get("code", "") if machine else "", "production_product": body.production_product or "", "root_cause": body.root_cause or "", "corrective_action": body.corrective_action or "", "preventive_action": body.preventive_action or "", "disposition": body.disposition or "", "operator_personnel_id": body.operator_personnel_id or "",
        "approver_personnel_id": body.approver_personnel_id or "", "witness_personnel_id": body.witness_personnel_id or "",
        "operator_name": operator_name, "user_id": user["id"], "user_name": user.get("name", ""),
        "before_image_url": body.before_image_url or "", "after_image_url": body.after_image_url or "",
        "before_image_urls": body.before_image_urls or ([body.before_image_url] if body.before_image_url else []),
        "after_image_urls": body.after_image_urls or ([body.after_image_url] if body.after_image_url else []),
        "tool_manufacturer": (body.tool_manufacturer or holder.get("brand", "")).strip(),
        "tool_name_code": (body.tool_name_code or holder.get("name", "")).strip(),
        "part_no": (body.part_no or "").strip(),
        "break_reasons": clean_break_reasons(body.break_reasons),
        "created_at": now, "new_stock": new_stock,
    }
    await db.toolholders.update_one({"id": tid}, {"$set": {"current_stock": new_stock}})
    await db.toolholder_scraps.insert_one(doc)
    await db.toolholder_movements.insert_one({
        "id": new_id(), "type": "scrap", "tool_holder_id": holder["id"], "name": holder.get("name", ""),
        "quantity": body.quantity, "scrap_reason": body.scrap_reason.strip(), "note": body.description or "",
        "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now,
    })
    return {"ok": True, "new_stock": new_stock, "scrap": clean(doc)}


@api.post("/products/{pid}/scrap")
async def product_scrap(pid: str, body: ToolHolderScrapIn, user=Depends(require_admin)):
    product = await db.products.find_one({"id": pid})
    if not product:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    if body.quantity <= 0:
        raise HTTPException(status_code=400, detail="Hurda miktarı 0'dan büyük olmalı")
    if body.quantity > float(product.get("current_stock", 0)):
        raise HTTPException(status_code=400, detail="Hurda miktarı mevcut stoktan fazla olamaz")
    if not body.scrap_reason.strip():
        raise HTTPException(status_code=400, detail="Hurda nedeni zorunludur")
    new_stock = round(float(product.get("current_stock", 0)) - body.quantity, 6)

    async def personnel_name(pid_value: str) -> str:
        if not pid_value:
            return ""
        person = await db.personnel.find_one({"id": pid_value})
        return f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else ""

    operator_name = await personnel_name(body.operator_personnel_id or "") or user.get("name", "")
    witness_name = await personnel_name(body.witness_personnel_id or "") or body.witness or ""
    machine = await db.machines.find_one({"id": body.machine_id}) if body.machine_id else None
    now = now_utc().isoformat()
    counter = await db.counters.find_one_and_update({"_id": "toolholder_scrap_record"}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    record_no = f"YAZKANİŞLEME{int(counter.get('value', 1)):06d}"
    doc = {
        "id": new_id(), "record_no": record_no, "stock_type": "product", "product_id": product["id"], "tool_holder_id": "",
        "name": product.get("name", ""), "code": product.get("code", ""), "brand": product.get("brand", ""),
        "holder_type": product.get("category", ""), "cutting_tool_code_name": product.get("code", ""), "length": "", "diameter": "",
        "quantity": body.quantity, "unit": product.get("unit", "adet"), "scrap_reason": body.scrap_reason.strip(),
        "description": body.description or "", "scrap_date": body.scrap_date, "location": body.location or product.get("location", ""),
        "approved_by": body.approved_by or "", "witness": witness_name, "prepared_by": body.prepared_by or "Abdullah Tetik", "foreman_name": body.foreman_name or "Celal",
        "machine_id": body.machine_id or "", "machine_name": machine.get("name", "") if machine else "", "machine_code": machine.get("code", "") if machine else "",
        "production_product": body.production_product or "", "root_cause": body.root_cause or "", "corrective_action": body.corrective_action or "",
        "preventive_action": body.preventive_action or "", "disposition": body.disposition or "", "operator_personnel_id": body.operator_personnel_id or "",
        "approver_personnel_id": body.approver_personnel_id or "", "witness_personnel_id": body.witness_personnel_id or "", "operator_name": operator_name,
        "user_id": user["id"], "user_name": user.get("name", ""), "before_image_url": body.before_image_url or "", "after_image_url": body.after_image_url or "",
        "before_image_urls": body.before_image_urls or ([body.before_image_url] if body.before_image_url else []),
        "after_image_urls": body.after_image_urls or ([body.after_image_url] if body.after_image_url else []),
        "tool_manufacturer": (body.tool_manufacturer or product.get("brand", "")).strip(),
        "tool_name_code": (body.tool_name_code or f"{product.get('name', '')} {product.get('code', '')}".strip()).strip(),
        "part_no": (body.part_no or "").strip(),
        "break_reasons": clean_break_reasons(body.break_reasons),
        "created_at": now, "new_stock": new_stock,
    }
    await db.products.update_one({"id": pid}, {"$set": {"current_stock": new_stock}})
    await db.toolholder_scraps.insert_one(doc)
    await db.movements.insert_one({
        "id": new_id(), "type": "scrap", "product_id": product["id"], "product_code": product.get("code", ""), "product_name": product.get("name", ""),
        "quantity": body.quantity, "scrap_reason": body.scrap_reason.strip(), "note": body.description or "", "user_id": user["id"],
        "user_name": user.get("name", ""), "created_at": now, "transaction_date": body.scrap_date,
    })
    return {"ok": True, "new_stock": new_stock, "scrap": clean(doc)}


@api.put("/toolholder-scraps/{scrap_id}")
async def update_toolholder_scrap(scrap_id: str, body: ToolHolderScrapIn, user=Depends(require_admin)):
    record = await db.toolholder_scraps.find_one({"id": scrap_id})
    if not record:
        raise HTTPException(status_code=404, detail="Hurda kaydı bulunamadı")
    if record.get("source") == "recipe_return":
        supplied = body.model_dump(exclude_unset=True)
        try:
            unchanged_quantity = _recipe_decimal(body.quantity, positive=True) == _recipe_decimal(record.get("quantity", 0))
        except HTTPException:
            unchanged_quantity = False
        if not unchanged_quantity:
            raise HTTPException(status_code=409, detail="Reçete iadesine bağlı hurda miktarı değiştirilemez")
        for key in ("stock_type", "product_id", "tool_holder_id"):
            if key in supplied and (supplied[key] or "") != (record.get(key) or ""):
                raise HTTPException(status_code=409, detail="Reçete iadesine bağlı stok kimliği değiştirilemez")
        if not body.scrap_reason.strip():
            raise HTTPException(status_code=400, detail="Hurda nedeni zorunludur")
        update = {key: value for key, value in supplied.items() if key not in {"quantity", "stock_type", "product_id", "tool_holder_id"}}
        update["scrap_reason"] = body.scrap_reason.strip()
        update["reason"] = update["scrap_reason"]
        if "description" in supplied:
            update["note"] = supplied["description"] or ""
        if "scrap_date" in supplied:
            update["date"] = supplied["scrap_date"]
        update.update({"updated_at": now_utc().isoformat(), "updated_by": user.get("name", "")})
        if "machine_id" in update:
            machine = await db.machines.find_one({"id": update["machine_id"]}) if update["machine_id"] else None
            update.update({"machine_name": machine.get("name", "") if machine else "", "machine_code": machine.get("code", "") if machine else ""})
        for key, name_key in (("operator_personnel_id", "operator_name"), ("approver_personnel_id", "approver_name"), ("witness_personnel_id", "witness")):
            if key in update:
                person = await db.personnel.find_one({"id": update[key]}) if update[key] else None
                update[name_key] = f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else ""
        await db.toolholder_scraps.update_one({"id": scrap_id, "source": "recipe_return"}, {"$set": update})
        updated = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
        collection = db.products if record.get("stock_type") == "product" else db.toolholders
        item = await collection.find_one({"id": record.get("product_id") if record.get("stock_type") == "product" else record.get("tool_holder_id")})
        return {"ok": True, "new_stock": item.get("current_stock", 0) if item else None, "scrap": updated}
    if body.quantity <= 0 or not body.scrap_reason.strip():
        raise HTTPException(status_code=400, detail="Miktar ve hurda nedeni zorunludur")
    if record.get("stock_type") == "product":
        product = await db.products.find_one({"id": record.get("product_id")})
        if not product:
            raise HTTPException(status_code=404, detail="Ürün bulunamadı")
        old_qty = float(record.get("quantity", 0)); current_stock = float(product.get("current_stock", 0)); new_stock = round(current_stock + old_qty - body.quantity, 6)
        if new_stock < 0:
            raise HTTPException(status_code=400, detail="Bu düzeltme stok miktarını eksiye düşürüyor")
        update = {"quantity": body.quantity, "scrap_reason": body.scrap_reason.strip(), "description": body.description or "", "scrap_date": body.scrap_date, "location": body.location or product.get("location", ""), "disposition": body.disposition or "", "operator_personnel_id": body.operator_personnel_id or "", "witness_personnel_id": body.witness_personnel_id or "", "before_image_url": body.before_image_url or "", "after_image_url": body.after_image_url or "", "before_image_urls": body.before_image_urls or [], "after_image_urls": body.after_image_urls or [], "tool_manufacturer": (body.tool_manufacturer or "").strip(), "tool_name_code": (body.tool_name_code or "").strip(), "part_no": (body.part_no or "").strip(), "break_reasons": clean_break_reasons(body.break_reasons), "new_stock": new_stock, "updated_at": now_utc().isoformat(), "updated_by": user.get("name", "")}
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": new_stock}})
        await db.toolholder_scraps.update_one({"id": scrap_id}, {"$set": update})
        await db.movements.insert_one({"id": new_id(), "type": "scrap_adjustment", "product_id": product["id"], "product_code": product.get("code", ""), "product_name": product.get("name", ""), "quantity": round(body.quantity - old_qty, 6), "note": "Ürün hurda kaydı düzeltildi", "scrap_id": scrap_id, "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now_utc().isoformat()})
        updated = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
        return {"ok": True, "new_stock": new_stock, "scrap": updated}
    holder = await db.toolholders.find_one({"id": record["tool_holder_id"]})
    if not holder:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    old_qty = float(record.get("quantity", 0))
    current_stock = float(holder.get("current_stock", 0))
    new_stock = round(current_stock + old_qty - body.quantity, 6)
    if new_stock < 0:
        raise HTTPException(status_code=400, detail="Bu düzeltme stok miktarını eksiye düşürüyor")
    async def personnel_name(pid: str) -> str:
        if not pid:
            return ""
        person = await db.personnel.find_one({"id": pid})
        return f"{person.get('first_name', '')} {person.get('last_name', '')}".strip() if person else ""
    operator_name = await personnel_name(body.operator_personnel_id or "") or record.get("operator_name", "") or user.get("name", "")
    approver_name = await personnel_name(body.approver_personnel_id or "") or body.approved_by or ""
    witness_name = await personnel_name(body.witness_personnel_id or "") or body.witness or ""
    machine = await db.machines.find_one({"id": body.machine_id}) if body.machine_id else None
    update = {
        "quantity": body.quantity, "scrap_reason": body.scrap_reason.strip(), "description": body.description or "",
        "scrap_date": body.scrap_date, "location": body.location or holder.get("location", ""),
        "operator_personnel_id": body.operator_personnel_id or "", "approver_personnel_id": body.approver_personnel_id or "",
        "witness_personnel_id": body.witness_personnel_id or "", "prepared_by": body.prepared_by or "Abdullah Tetik", "foreman_name": body.foreman_name or "Celal", "operator_name": operator_name,
        "approved_by": body.approved_by or "", "witness": witness_name, "machine_id": body.machine_id or "", "machine_name": machine.get("name", "") if machine else "", "machine_code": machine.get("code", "") if machine else "", "production_product": body.production_product or "", "root_cause": body.root_cause or "", "corrective_action": body.corrective_action or "", "preventive_action": body.preventive_action or "", "disposition": body.disposition or "",
        "before_image_url": body.before_image_url or "", "after_image_url": body.after_image_url or "",
        "before_image_urls": body.before_image_urls or ([body.before_image_url] if body.before_image_url else []),
        "after_image_urls": body.after_image_urls or ([body.after_image_url] if body.after_image_url else []),
        "tool_manufacturer": (body.tool_manufacturer or "").strip(),
        "tool_name_code": (body.tool_name_code or "").strip(),
        "part_no": (body.part_no or "").strip(),
        "break_reasons": clean_break_reasons(body.break_reasons),
        "new_stock": new_stock, "updated_at": now_utc().isoformat(), "updated_by": user.get("name", ""),
    }
    await db.toolholders.update_one({"id": holder["id"]}, {"$set": {"current_stock": new_stock}})
    await db.toolholder_scraps.update_one({"id": scrap_id}, {"$set": update})
    await db.toolholder_movements.insert_one({
        "id": new_id(), "type": "scrap_adjustment", "tool_holder_id": holder["id"], "name": holder.get("name", ""),
        "quantity": round(body.quantity - old_qty, 6), "note": "Hurda kaydı düzeltildi", "scrap_id": scrap_id,
        "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now_utc().isoformat(),
    })
    updated = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
    return {"ok": True, "new_stock": new_stock, "scrap": updated}


@api.delete("/toolholder-scraps/{scrap_id}")
async def delete_toolholder_scrap(scrap_id: str, user=Depends(require_admin)):
    record = await db.toolholder_scraps.find_one({"id": scrap_id})
    if not record:
        raise HTTPException(status_code=404, detail="Hurda kaydı bulunamadı")
    if record.get("source") == "recipe_return":
        raise HTTPException(status_code=409, detail="Reçete iadesine bağlı hurda kaydı silinemez; stok zaten düşülmüştür")
    if record.get("stock_type") == "product":
        product = await db.products.find_one({"id": record.get("product_id")})
        if not product:
            raise HTTPException(status_code=404, detail="Ürün bulunamadı")
        new_stock = round(float(product.get("current_stock", 0)) + float(record.get("quantity", 0)), 6)
        await db.products.update_one({"id": product["id"]}, {"$set": {"current_stock": new_stock}})
        await db.toolholder_scraps.delete_one({"id": scrap_id})
        await db.movements.insert_one({"id": new_id(), "type": "scrap_cancel", "product_id": product["id"], "product_code": product.get("code", ""), "product_name": product.get("name", ""), "quantity": record.get("quantity", 0), "note": "Ürün hurda kaydı silindi; stok geri eklendi", "scrap_id": scrap_id, "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now_utc().isoformat()})
        return {"ok": True, "new_stock": new_stock}
    holder = await db.toolholders.find_one({"id": record["tool_holder_id"]})
    if not holder:
        raise HTTPException(status_code=404, detail="Tutucu bulunamadı")
    new_stock = round(float(holder.get("current_stock", 0)) + float(record.get("quantity", 0)), 6)
    await db.toolholders.update_one({"id": holder["id"]}, {"$set": {"current_stock": new_stock}})
    await db.toolholder_scraps.delete_one({"id": scrap_id})
    await db.toolholder_movements.insert_one({
        "id": new_id(), "type": "scrap_cancel", "tool_holder_id": holder["id"], "name": holder.get("name", ""),
        "quantity": record.get("quantity", 0), "note": "Hurda kaydı silindi; stok geri eklendi", "scrap_id": scrap_id,
        "user_id": user["id"], "user_name": user.get("name", ""), "created_at": now_utc().isoformat(),
    })
    return {"ok": True, "new_stock": new_stock}


@api.get("/toolholder-scraps/{scrap_id}/pdf")
async def toolholder_scrap_pdf(scrap_id: str, user=Depends(get_current_user)):
    scrap = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
    if not scrap:
        raise HTTPException(status_code=404, detail="Hurda kaydı bulunamadı")
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    # Türkçe karakterler için paket içindeki DejaVu fontları kullanılır (sunucuda sistem fontu olmayabilir).
    regular_font, bold_font = pdf_fonts()
    pdf.setFont(regular_font, 11)
    width, height = A4
    logo_path = ROOT_DIR / "assets" / "yazkan-logo.jpg"
    if logo_path.exists():
        pdf.drawImage(str(logo_path), 55, height - 88, width=180, height=50, preserveAspectRatio=True, anchor="sw", mask="auto")
    pdf.setFont(regular_font, 7)
    pdf.setFillColorRGB(0.15, 0.2, 0.28)
    pdf.drawString(250, height - 50, "YAZKAN DÖKÜM SANAYİ VE TİCARET A.Ş.")
    pdf.drawString(250, height - 63, "A: ASO 2. O.S.B. 2011 Cad. No:21 Temelli")
    pdf.drawString(250, height - 76, "ANKARA - TURKEY | T: +90 (312) 641 32 10")
    doc_x, doc_y, doc_w, doc_h = width - 170, height - 92, 115, 54
    pdf.setFillColorRGB(1, 1, 1); pdf.setStrokeColorRGB(0.2, 0.25, 0.32); pdf.setLineWidth(0.6); pdf.rect(doc_x, doc_y, doc_w, doc_h, stroke=1, fill=1)
    pdf.line(doc_x, doc_y + 36, doc_x + doc_w, doc_y + 36); pdf.line(doc_x, doc_y + 18, doc_x + doc_w, doc_y + 18)
    pdf.setFont(bold_font, 6.1); pdf.setFillColorRGB(0.12, 0.16, 0.22)
    pdf.drawString(doc_x + 4, doc_y + 42, "Doküman No:")
    pdf.drawString(doc_x + 4, doc_y + 24, "Doküman Rev. No:")
    pdf.drawString(doc_x + 4, doc_y + 6, "Değ. Nedeni:")
    pdf.setFont(regular_font, 6.8)
    pdf.drawRightString(doc_x + doc_w - 4, doc_y + 42, scrap.get("document_no") or "T4.000")
    pdf.drawRightString(doc_x + doc_w - 4, doc_y + 24, scrap.get("document_revision") or "00")
    pdf.drawRightString(doc_x + doc_w - 4, doc_y + 6, scrap.get("change_reason") or "-")
    pdf.setStrokeColorRGB(0.05, 0.25, 0.45); pdf.setLineWidth(1.2); pdf.line(55, height - 102, width - 55, height - 102)
    def draw_footer():
        pdf.setStrokeColorRGB(0.05, 0.25, 0.45); pdf.setLineWidth(0.7); pdf.line(55, 42, width - 55, 42)
        # Alt şirket adresi ve iletişim metni bilinçli olarak gösterilmez; yalnızca ayırıcı çizgi korunur.
    y = height - 135
    pdf.setFont(bold_font, 16)
    pdf.drawCentredString(width / 2, y, "STOK ÜRÜNÜ / TAKIM TUTUCU HURDA - KULLANIM DIŞI TUTANAĞI")
    y -= 35
    pdf.setFont(regular_font, 10)
    rows = [
        ("TUTANAK NO", scrap.get("record_no") or f"YAZKANİŞLEME{str(scrap.get('id', ''))[:6].upper()}"), ("TARİH", scrap.get("scrap_date", "")),
        ("ÜRETİCİ / MARKA", scrap.get("brand", "")), ("ÜRÜN / TAKIM ADI - KODU", f"{scrap.get('name', '')} / {scrap.get('code', '')}".strip(" /")),
        ("PARÇA ADI / ÜRETİM", scrap.get("production_product", "")), ("PARÇA NO", scrap.get("part_no", "")),
        ("İŞLEMİ YAPAN / OPERATÖR", scrap.get("operator_name") or scrap.get("user_name", "")), ("TEZGAH NO / ADI", f"{scrap.get('machine_code', '')} — {scrap.get('machine_name', '')}".strip(" —")),
        ("ÖLÇÜLER", f"Boy: {scrap.get('length', '')} | Çap: {scrap.get('diameter', '')}"), ("HURDA MİKTARI", f"{scrap.get('quantity', 0)} {scrap.get('unit', 'adet')}"),
        ("TUTUCU TİPİ", scrap.get("holder_type", "")), ("KESİCİ UÇ KODU / İSMİ", scrap.get("cutting_tool_code_name", "")),
        ("KONUM", scrap.get("location", "")), ("TESLİM ALAN / TANIK", scrap.get("witness", "")),
        ("KÖK NEDEN", scrap.get("root_cause", "")), ("UYGUNSUZLUK KARARI", scrap.get("disposition", "")),
        ("DÜZELTİCİ FAALİYET", scrap.get("corrective_action", "")), ("ÖNLEYİCİ FAALİYET", scrap.get("preventive_action", "")),
    ]
    cell_x, cell_w, base_row_h = 55, (width - 110) / 2, 25
    def wrap_pdf_text(value, font_name, font_size, max_width):
        text = str(value or "-").replace("\r\n", "\n").replace("\r", "\n")
        lines = []
        for paragraph in text.split("\n"):
            words = paragraph.split()
            if not words:
                lines.append("")
                continue
            current = ""
            for word in words:
                candidate = word if not current else f"{current} {word}"
                if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
                    current = candidate
                    continue
                if current:
                    lines.append(current)
                    current = ""
                # Boşluksuz uzun kod/ad/metinler de hücre sınırında kırılır.
                fragment = ""
                for char in word:
                    char_candidate = fragment + char
                    if fragment and pdfmetrics.stringWidth(char_candidate, font_name, font_size) > max_width:
                        lines.append(fragment)
                        fragment = char
                    else:
                        fragment = char
                current = fragment
            if current:
                lines.append(current)
        return lines or ["-"]

    for row_index in range(0, len(rows), 2):
        pair = rows[row_index:row_index + 2]
        wrapped_values = [wrap_pdf_text(value, regular_font, 8.5, cell_w - 14) for _, value in pair]
        line_count = max(len(lines) for lines in wrapped_values)
        row_h = max(base_row_h, 18 + line_count * 11)
        top = y + 8
        bottom = y - row_h + 9
        pdf.setStrokeColorRGB(0.25, 0.3, 0.36); pdf.setLineWidth(0.6)
        pdf.rect(cell_x, bottom, cell_w * 2, row_h, stroke=1, fill=0)
        pdf.line(cell_x + cell_w, bottom, cell_x + cell_w, top)
        for col, (label, _value) in enumerate(pair):
            x = cell_x + col * cell_w
            pdf.setFont(bold_font, 7.5); pdf.setFillColorRGB(0.2, 0.25, 0.32); pdf.drawString(x + 6, y, label)
            pdf.setFont(regular_font, 8.5); pdf.setFillColorRGB(0.05, 0.08, 0.12)
            for line_no, line in enumerate(wrapped_values[col]):
                pdf.drawString(x + 6, y - 11 - line_no * 11, line)
        y -= row_h
    y -= 7
    pdf.setFillColorRGB(0.9, 0.94, 0.98); pdf.rect(55, y - 18, width - 110, 22, stroke=1, fill=1)
    pdf.setFillColorRGB(0.05, 0.12, 0.22); pdf.setFont(bold_font, 9); pdf.drawCentredString(width / 2, y - 10, "KIRILMA / HURDA SEBEBİ - UYARILAR - ÖNLEMLER")
    y -= 30
    pdf.setFillColorRGB(0.05, 0.08, 0.12); pdf.setFont(regular_font, 9)
    cause_text = f"Neden: {scrap.get('scrap_reason', '-')}. Açıklama: {scrap.get('description', '-') or '-'}"
    pdf.drawString(62, y, cause_text[:125]); y -= 24
    # İmza bloğu, şablondaki gibi bilgi alanlarının hemen altında tutulur.
    pdf.setStrokeColorRGB(0.25, 0.3, 0.36); pdf.rect(55, y - 48, width - 110, 55, stroke=1, fill=0)
    pdf.setFont(bold_font, 8); pdf.drawCentredString(140, y - 8, "HAZIRLAYAN")
    pdf.drawCentredString(width / 2, y - 8, "FORMEN")
    pdf.drawCentredString(width - 140, y - 8, "ONAYLAYAN")
    pdf.setFont(regular_font, 9)
    prepared_name = str(scrap.get("prepared_by") or "Abdullah Tetik").strip()
    operator_name_for_signature = str(scrap.get("operator_name") or "").strip()
    # Eski kayıtlarda hazırlayan alanı operatör adıyla doldurulmuş olabilir; bu yanlış eşleşmeyi düzelt.
    if not prepared_name or prepared_name.casefold() == operator_name_for_signature.casefold():
        prepared_name = "Abdullah Tetik"
    foreman_name = str(scrap.get("foreman_name") or "Celal").strip() or "Celal"
    approved_name = str(scrap.get("approved_by") or "").strip()
    pdf.drawCentredString(140, y - 30, prepared_name)
    pdf.drawCentredString(width / 2, y - 30, foreman_name)
    pdf.drawCentredString(width - 140, y - 30, approved_name)
    pdf.line(width / 3, y - 48, width / 3, y + 7); pdf.line(width * 2 / 3, y - 48, width * 2 / 3, y + 7)
    y -= 62
    image_rows = []
    before_images = scrap.get("before_image_urls") or ([scrap.get("before_image_url")] if scrap.get("before_image_url") else [])
    after_images = scrap.get("after_image_urls") or ([scrap.get("after_image_url")] if scrap.get("after_image_url") else [])
    image_rows.extend([("Eski Hâli / Stoktaki Görsel", image) for image in before_images])
    image_rows.extend([("Yeni Hasarlı Hâli", image) for image in after_images])
    valid_images = []
    for caption, data_url in image_rows:
        if not data_url or not str(data_url).startswith("data:image/"):
            continue
        try:
            raw = base64.b64decode(str(data_url).split(",", 1)[1])
            valid_images.append((caption, ImageReader(io.BytesIO(raw))))
        except Exception:
            continue
    if valid_images:
        pdf.setFont(bold_font, 10)
        pdf.drawString(55, y, "GÖRSELLER — İLK VE SON DURUM")
        y -= 18
        # İkinci sayfa açılmaz; görsel sayısı arttıkça kutular kalan alana göre küçülür.
        columns = 2
        image_rows_count = (len(valid_images) + columns - 1) // columns
        available_height = max(70, y - 55)
        tile_width = 245
        tile_height = max(22, min(120, (available_height - (image_rows_count - 1) * 18) / image_rows_count - 18))
        row_step = tile_height + 24
        for index, (caption, img) in enumerate(valid_images):
            column = index % columns
            row = index // columns
            x = 55 + column * 255
            image_y = y - row * row_step
            pdf.setFont(regular_font, 6.5)
            pdf.drawString(x, image_y, f"{index + 1}. {caption[:24]}")
            pdf.rect(x, image_y - tile_height - 5, tile_width, tile_height + 5, stroke=1, fill=0)
            pdf.drawImage(img, x + 3, image_y - tile_height - 2, width=tile_width - 6, height=max(14, tile_height - 4), preserveAspectRatio=True, anchor="sw", mask="auto")
    draw_footer()
    pdf.save(); buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="hurda-tutanagi-{scrap_id[:8]}.pdf"'})


# ==================== Kırılan Takım Kartı (T4.000) Excel çıktısı ====================
SCRAP_CARD_TEMPLATE = ROOT_DIR / "assets" / "kirilan-takim-karti.xlsx"
SCRAP_CARD_REASON_CELLS = [f"A{row}" for row in range(21, 32)]


def _scrap_card_text(*values) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _ascii_filename(value: str, fallback: str = "kirilan-takim-karti") -> str:
    """Türkçe karakterleri sadeleştirip HTTP başlığına güvenli dosya adı üretir."""
    normalized = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode("ascii")
    cleaned = "".join(char if (char.isalnum() or char in "._-") else "-" for char in normalized)
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return cleaned or fallback


def _scrap_card_column_pixels(sheet, index: int) -> int:
    width = sheet.column_dimensions[get_column_letter(index)].width or 8.43
    return int(round(width * 7 + 5))


def _scrap_card_row_pixels(sheet, index: int) -> int:
    height = sheet.row_dimensions[index].height or 15
    return int(round(height * 96 / 72))


def _scrap_card_box(sheet, first_column: int, last_column: int, first_row: int, last_row: int):
    width = sum(_scrap_card_column_pixels(sheet, column) for column in range(first_column, last_column + 1))
    height = sum(_scrap_card_row_pixels(sheet, row) for row in range(first_row, last_row + 1))
    return max(width, 20), max(height, 20)


def _scrap_card_add_photo(sheet, data_url, anchor: str, box_width: int, box_height: int, margin: int = 6) -> None:
    """Formdaki RESİM kutusuna fotoğrafı en-boy oranını koruyarak yerleştirir."""
    if not data_url or not str(data_url).startswith("data:image/"):
        return
    try:
        raw = base64.b64decode(str(data_url).split(",", 1)[1])
        image_bytes = io.BytesIO(raw)
        # Excel WEBP göstermez; gerekirse PNG'ye çevrilir.
        with PILImage.open(io.BytesIO(raw)) as probe:
            if (probe.format or "").upper() not in {"JPEG", "PNG"}:
                converted = io.BytesIO()
                probe.convert("RGB").save(converted, format="PNG")
                image_bytes = io.BytesIO(converted.getvalue())
        picture = XLImage(image_bytes)
    except Exception:
        logger.warning("Kırılan takım kartı görseli çözümlenemedi")
        return
    ratio = min(max(box_width - margin * 2, 10) / picture.width, max(box_height - margin * 2, 10) / picture.height)
    picture.width = max(int(picture.width * ratio), 10)
    picture.height = max(int(picture.height * ratio), 10)
    picture.anchor = anchor
    sheet.add_image(picture)


def _scrap_card_add_extra_sheet(workbook, scrap: dict) -> None:
    """Formda doldurulan tüm alanları (beş sekmenin tamamı) ikinci sayfaya yazar."""
    from openpyxl.styles import Border, Font, PatternFill, Side

    title = "EK BİLGİLER"
    if title in workbook.sheetnames:
        del workbook[title]
    sheet = workbook.create_sheet(title)
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 42
    sheet.column_dimensions["B"].width = 96
    thin = Side(style="thin", color="9AA5B1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="1F3A5F")
    group_fill = PatternFill("solid", fgColor="DCE6F1")
    label_fill = PatternFill("solid", fgColor="F4F6F9")

    row = 1
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
    cell = sheet.cell(row=row, column=1, value="KIRILAN TAKIM KARTI — EK BİLGİLER (formda doldurulan tüm alanlar)")
    cell.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell.fill = head_fill
    cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[row].height = 26
    row += 1

    record_no = _scrap_card_text(scrap.get("record_no"), "-")
    scrap_date = _scrap_card_text(scrap.get("scrap_date"), "-")
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
    cell = sheet.cell(row=row, column=1, value=f"Tutanak No: {record_no}   ·   Hurda tarihi: {scrap_date}")
    cell.font = Font(name="Calibri", size=10, italic=True, color="334155")
    cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[row].height = 20
    row += 2

    for group_title, fields in extra_groups(scrap):
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
        cell = sheet.cell(row=row, column=1, value=group_title)
        cell.font = Font(name="Calibri", size=11, bold=True, color="1F3A5F")
        cell.fill = group_fill
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        cell.border = border
        sheet.cell(row=row, column=2).border = border
        sheet.row_dimensions[row].height = 22
        row += 1
        for label, value in fields:
            label_cell = sheet.cell(row=row, column=1, value=label)
            label_cell.font = Font(name="Calibri", size=10, bold=True, color="334155")
            label_cell.fill = label_fill
            label_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True, indent=1)
            label_cell.border = border
            value_cell = sheet.cell(row=row, column=2, value=value)
            value_cell.font = Font(name="Calibri", size=10, color="0F172A")
            value_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True, indent=1)
            value_cell.border = border
            text = str(value or "")
            estimated_lines = max(1, -(-len(text) // 92))
            sheet.row_dimensions[row].height = max(20, estimated_lines * 15 + 5)
            row += 1
        row += 1

    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.fitToWidth = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def build_scrap_card_workbook(scrap: dict) -> bytes:
    """Kırılan Takım Kartı şablonunun biçimini, form numaralarını ve yerleşimini koruyarak doldurur."""
    if not SCRAP_CARD_TEMPLATE.exists():
        raise HTTPException(status_code=500, detail="Kırılan takım kartı şablonu bulunamadı")
    workbook = load_workbook(SCRAP_CARD_TEMPLATE)
    sheet = workbook.active
    # Şablondaki örnek fotoğraflar kaldırılır; sol üstteki logo korunur.
    sheet._images = [
        image for image in sheet._images
        if getattr(getattr(image, "anchor", None), "_from", None) is not None
        and image.anchor._from.row == 0 and image.anchor._from.col == 0
    ]
    machine_code = _scrap_card_text(scrap.get("machine_code"), scrap.get("machine_name"))
    scrap_date = _scrap_card_text(scrap.get("scrap_date"))
    try:
        formatted_date = datetime.fromisoformat(scrap_date[:10]).strftime("%d/%m/%Y")
    except Exception:
        formatted_date = scrap_date
    machine_and_date = f"{machine_code}-{formatted_date}" if machine_code else formatted_date
    document_no = _scrap_card_text(scrap.get("document_no"), "T4.000")
    document_revision = _scrap_card_text(scrap.get("document_revision"), "00")
    change_reason = _scrap_card_text(scrap.get("change_reason"))
    sheet["I1"] = f"Doküman No: {document_no}\nDoküman Rev. No: {document_revision}\nDeğ. Nedeni: {change_reason}"
    sheet["C5"] = _scrap_card_text(scrap.get("tool_manufacturer"), scrap.get("brand"))
    sheet["H5"] = _scrap_card_text(scrap.get("tool_name_code"), f"{scrap.get('name', '')} {scrap.get('code', '')}".strip())
    sheet["C6"] = _scrap_card_text(scrap.get("production_product"))
    sheet["H6"] = _scrap_card_text(scrap.get("part_no"))
    sheet["C7"] = _scrap_card_text(scrap.get("operator_name"), scrap.get("user_name"))
    sheet["H7"] = machine_and_date
    reasons = clean_break_reasons(scrap.get("break_reasons"))
    if not reasons:
        reasons = [value for value in (_scrap_card_text(scrap.get("scrap_reason")), _scrap_card_text(scrap.get("description"))) if value]
    for index, coordinate in enumerate(SCRAP_CARD_REASON_CELLS):
        cell = sheet[coordinate]
        reason = reasons[index] if index < len(reasons) else ""
        if reason:
            cell.value = f"{index + 1}. {reason}"
        elif index < 3:
            # Şablonda ilk üç satır numaralı boş yer tutucu olarak duruyor.
            cell.value = f"{index + 1}."
        else:
            cell.value = None
        if cell.value is None:
            continue
        if len(cell.value) > 140:
            alignment = copy(cell.alignment)
            alignment.wrap_text = True
            cell.alignment = alignment
            sheet.row_dimensions[cell.row].height = max(sheet.row_dimensions[cell.row].height or 15, 32)
    sheet["A33"] = _scrap_card_text(scrap.get("prepared_by"), "Abdullah Tetik")
    sheet["D33"] = _scrap_card_text(scrap.get("foreman_name"), "Celal")
    sheet["G33"] = _scrap_card_text(scrap.get("approved_by"))
    before_images = scrap.get("before_image_urls") or ([scrap.get("before_image_url")] if scrap.get("before_image_url") else [])
    after_images = scrap.get("after_image_urls") or ([scrap.get("after_image_url")] if scrap.get("after_image_url") else [])
    if before_images:
        _scrap_card_add_photo(sheet, before_images[0], "A10", *_scrap_card_box(sheet, 1, 4, 10, 19))
    if after_images:
        _scrap_card_add_photo(sheet, after_images[0], "F10", *_scrap_card_box(sheet, 6, 9, 10, 19))
    _scrap_card_add_extra_sheet(workbook, scrap)
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


@api.get("/toolholder-scraps/{scrap_id}/excel")
async def toolholder_scrap_excel(scrap_id: str, user=Depends(get_current_user)):
    scrap = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
    if not scrap:
        raise HTTPException(status_code=404, detail="Hurda kaydı bulunamadı")
    content = await asyncio.to_thread(build_scrap_card_workbook, scrap)
    record_no = _scrap_card_text(scrap.get("record_no"), scrap_id[:8])
    raw_filename = f"kirilan-takim-karti-{record_no}.xlsx"
    # HTTP başlıkları latin-1 ile kodlanır; Türkçe karakterler (İ, Ş) burada patlar.
    ascii_filename = _ascii_filename(raw_filename)
    disposition = f"attachment; filename=\"{ascii_filename}\"; filename*=UTF-8''{quote(raw_filename)}"
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


@api.get("/toolholder-scraps/{scrap_id}/pdf-kart")
async def toolholder_scrap_card_pdf(scrap_id: str, user=Depends(get_current_user)):
    """Kırılan takım kartının Excel çıktısıyla aynı yerleşimde tek sayfalık PDF hâli."""
    scrap = await db.toolholder_scraps.find_one({"id": scrap_id}, {"_id": 0})
    if not scrap:
        raise HTTPException(status_code=404, detail="Hurda kaydı bulunamadı")
    content = await asyncio.to_thread(build_scrap_card_pdf, scrap)
    record_no = _scrap_card_text(scrap.get("record_no"), scrap_id[:8])
    raw_filename = f"kirilan-takim-karti-{record_no}.pdf"
    ascii_filename = _ascii_filename(raw_filename)
    disposition = f"attachment; filename=\"{ascii_filename}\"; filename*=UTF-8''{quote(raw_filename)}"
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": disposition, "Cache-Control": "no-store"},
    )


@api.get("/toolholder-movements")
async def list_toolholder_movements(user=Depends(get_current_user),
                                    tool_holder_id: Optional[str] = None,
                                    type: Optional[str] = None,
                                    limit: int = 500):
    q = {}
    if tool_holder_id:
        q["tool_holder_id"] = tool_holder_id
    if type:
        q["type"] = type
    return await db.toolholder_movements.find(q, {"_id": 0}).sort("created_at", -1).to_list(limit)


# ==================== Tool Holder bulk import ====================
@api.get("/toolholders/import/template")
async def toolholder_import_template(user=Depends(get_current_user)):
    wb = Workbook()
    ws = wb.active
    ws.title = "Tutucular"
    ws.append(["name", "brand", "cutting_tool_code_name", "type", "length", "diameter", "min_stock", "current_stock", "location", "note", "used_diamond_code", "image_url", "diamond_image_url"])
    ws.append(["BT40 Örnek Tutucu", "Regofix", "WNMG 080412-PM", "BT40", "120", "32", 1, 5, "Raf A-1", "", "", "", ""])
    ws.append(["HSK-A63 ER32", "Big Kaiser", "ER32 pens seti", "HSK-A63", "90", "25", 1, 3, "Raf A-2", "Kısa tip", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="tutucu_sablonu.xlsx"'},
    )


@api.post("/toolholders/import")
async def toolholder_import(file: UploadFile = File(...), commit: bool = False,
                            user=Depends(require_admin)):
    if not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Sadece .xlsx dosyası yükleyin")
    content = await file.read()
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Excel dosyası okunamadı")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Dosyada veri yok")
    header = [str(c).strip().lower() if c else "" for c in rows[0]]
    idx = {h: i for i, h in enumerate(header) if h}
    if "name" not in idx:
        raise HTTPException(status_code=400, detail="Zorunlu sütun eksik: name")

    def _get(row, col, default=None):
        i = idx.get(col)
        if i is None or i >= len(row):
            return default
        return row[i]

    def _safe_str(v):
        # datetime/int/float/None → clean string. Strips BOM whitespace.
        if v is None:
            return ""
        return str(v).strip().lstrip("\ufeff")

    def _safe_num(v, default=0.0):
        # NaN / Inf / bad text → default. Otherwise finite float.
        if v is None or (isinstance(v, str) and not v.strip()):
            return default
        try:
            # Turkish decimal comma tolerated
            if isinstance(v, str):
                v = v.replace(",", ".").strip()
            x = float(v)
        except (TypeError, ValueError):
            raise
        if x != x:  # NaN
            return default
        if x == float("inf") or x == float("-inf"):
            return default
        return x

    preview = []
    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(v is None or _safe_str(v) == "" for v in row):
            continue
        name = _safe_str(_get(row, "name"))
        if not name:
            preview.append({"row": row_num, "action": "skip", "error": "name boş olamaz",
                            "data": {"name": name}})
            continue
        try:
            min_stock = _safe_num(_get(row, "min_stock"), 0.0)
            current_stock = _safe_num(_get(row, "current_stock"), 0.0)
        except (TypeError, ValueError):
            preview.append({"row": row_num, "action": "skip",
                            "error": "min_stock/current_stock sayı olmalı",
                            "data": {"name": name}})
            continue
        d = {
            "name": name,
            "brand": _safe_str(_get(row, "brand")),
            "cutting_tool_code_name": _safe_str(_get(row, "cutting_tool_code_name")),
            "type": _safe_str(_get(row, "type")),
            "length": _safe_str(_get(row, "length")),
            "diameter": _safe_str(_get(row, "diameter")),
            "min_stock": min_stock,
            "current_stock": current_stock,
            "location": _safe_str(_get(row, "location")),
            "note": _safe_str(_get(row, "note")),
            "used_diamond_code": _safe_str(_get(row, "used_diamond_code")),
            "image_url": _safe_str(_get(row, "image_url")),
            "diamond_image_url": _safe_str(_get(row, "diamond_image_url")),
        }
        # Match on name + brand + type (best-effort uniqueness key)
        query = {"name": d["name"]}
        if d["brand"]:
            query["brand"] = d["brand"]
        if d["type"]:
            query["type"] = d["type"]
        existing = await db.toolholders.find_one(query)
        preview.append({"row": row_num,
                        "action": "update" if existing else "create",
                        "error": None, "data": d})

    stats = {
        "total": len(preview),
        "create": sum(1 for p in preview if p["action"] == "create"),
        "update": sum(1 for p in preview if p["action"] == "update"),
        "skip": sum(1 for p in preview if p["action"] == "skip"),
    }
    if not commit:
        return {"committed": False, "stats": stats, "preview": preview}

    created, updated = 0, 0
    for p in preview:
        if p["action"] == "skip":
            continue
        d = p["data"]
        query = {"name": d["name"]}
        if d["brand"]:
            query["brand"] = d["brand"]
        if d["type"]:
            query["type"] = d["type"]
        if p["action"] == "create":
            await db.toolholders.insert_one({**d, "id": new_id(),
                                             "created_at": now_utc().isoformat()})
            created += 1
        else:
            await db.toolholders.update_one(query, {"$set": d})
            updated += 1
    return {"committed": True, "stats": stats, "created": created,
            "updated": updated, "preview": preview}


# ==================== Admin: wipe all business data ====================
@api.post("/admin/wipe-all")
async def wipe_all_data(user=Depends(require_admin)):
    """Sadece admin: tüm işletme verilerini siler (ürünler, personel, tezgahlar, tedarikçiler, siparişler, hareketler, tutucular). Kullanıcı hesapları korunur. Ayrıca 'sample_seeded' işaretini set ederek yeniden başlatmada örnek veri tekrar eklenmesini önler."""
    collections = ["products", "personnel", "machines", "suppliers", "orders",
                   "movements", "toolholders", "toolholder_movements",
                   "password_resets"]
    result = {}
    for c in collections:
        r = await db[c].delete_many({})
        result[c] = r.deleted_count
    await db.settings.update_one({"key": "sample_seeded"},
                                 {"$set": {"key": "sample_seeded", "value": True,
                                           "at": now_utc().isoformat(),
                                           "reason": "wiped by admin"}},
                                 upsert=True)
    return {"ok": True, "deleted": result}


# ==================== Orders ====================
def _compute_order_totals(items):
    total = 0.0
    for it in items:
        total += (it.get("quantity", 0) or 0) * (it.get("unit_price", 0) or 0)
    return round(total, 2)


@api.get("/orders")
async def list_orders(user=Depends(get_current_user), status: Optional[str] = None):
    q = {}
    if status:
        q["status"] = status
    return await db.orders.find(q, {"_id": 0}).sort("created_at", -1).to_list(2000)


@api.post("/orders")
async def create_order(body: OrderIn, user=Depends(require_admin)):
    supplier = await db.suppliers.find_one({"id": body.supplier_id}) if body.supplier_id else None
    if not body.items:
        raise HTTPException(status_code=400, detail="En az bir kalem eklemelisiniz")
    items = []
    for it in body.items:
        if it.quantity <= 0:
            raise HTTPException(status_code=400, detail="Kalem miktarı 0'dan büyük olmalı")
        if it.kind == "toolholder":
            holder = await db.toolholders.find_one({"id": it.toolholder_id})
            if not holder:
                raise HTTPException(status_code=404, detail=f"Takım tutucu bulunamadı: {it.toolholder_id}")
            items.append({
                "kind": "toolholder", "toolholder_id": holder["id"],
                "product_code": holder.get("code", ""), "product_name": holder["name"],
                "category": "Takım Tutucu", "unit": holder.get("unit", "adet"),
                "quantity": it.quantity, "received_qty": 0, "manual": False,
            })
        elif it.product_id:
            prod = await db.products.find_one({"id": it.product_id})
            if not prod:
                raise HTTPException(status_code=404, detail=f"Ürün bulunamadı: {it.product_id}")
            items.append({
                "kind": "product", "product_id": prod["id"], "product_code": prod["code"], "product_name": prod["name"],
                "category": prod.get("category", "Diğer"), "unit": prod.get("unit", "adet"),
                "quantity": it.quantity, "received_qty": 0, "manual": False,
            })
        else:
            name = (it.product_name or "").strip()
            if not name:
                raise HTTPException(status_code=400, detail="Manuel kalem için ürün adı gerekli")
            items.append({
                "kind": "product", "product_id": None,
                "product_code": (it.product_code or "").strip(),
                "product_name": name,
                "category": (it.category or "Diğer").strip() or "Diğer",
                "unit": (it.unit or "adet").strip() or "adet",
                "quantity": it.quantity, "received_qty": 0, "manual": True,
            })
    order = {
        "id": new_id(),
        "supplier_id": supplier["id"] if supplier else "", "supplier_name": supplier["name"] if supplier else "Tedarikçi belirtilmedi",
        "delivery_date": body.delivery_date or "",
        "note": body.note or "",
        "status": "open",
        "items": items,
        "total": 0,
        "created_by": user["name"],
        "created_at": now_utc().isoformat(),
        "closed_at": None,
    }
    await db.orders.insert_one(order)
    order.pop("_id", None)
    return order


@api.put("/orders/{oid}")
async def update_order(oid: str, body: OrderIn, user=Depends(require_admin)):
    order = await db.orders.find_one({"id": oid})
    if not order:
        raise HTTPException(status_code=404, detail="Sipariş bulunamadı")
    if order.get("status") == "closed":
        raise HTTPException(status_code=400, detail="Kapalı sipariş düzenlenemez")
    supplier = await db.suppliers.find_one({"id": body.supplier_id}) if body.supplier_id else None
    if not body.items:
        raise HTTPException(status_code=400, detail="En az bir kalem eklemelisiniz")
    items = []
    for it in body.items:
        if it.quantity <= 0:
            raise HTTPException(status_code=400, detail="Kalem miktarı 0'dan büyük olmalı")
        if it.kind == "toolholder":
            holder = await db.toolholders.find_one({"id": it.toolholder_id})
            if not holder:
                raise HTTPException(status_code=404, detail="Takım tutucu bulunamadı")
            items.append({"kind": "toolholder", "toolholder_id": holder["id"], "product_code": holder.get("code", ""), "product_name": holder["name"], "category": "Takım Tutucu", "unit": holder.get("unit", "adet"), "quantity": it.quantity, "received_qty": 0, "manual": False})
        elif it.product_id:
            prod = await db.products.find_one({"id": it.product_id})
            if not prod:
                raise HTTPException(status_code=404, detail="Ürün bulunamadı")
            items.append({"kind": "product", "product_id": prod["id"], "product_code": prod["code"], "product_name": prod["name"], "category": prod.get("category", "Diğer"), "unit": prod.get("unit", "adet"), "quantity": it.quantity, "received_qty": 0, "manual": False})
        else:
            name = (it.product_name or "").strip()
            if not name:
                raise HTTPException(status_code=400, detail="Manuel kalem için ürün adı gerekli")
            items.append({"kind": "product", "product_id": None, "product_code": (it.product_code or "").strip(), "product_name": name, "category": (it.category or "Diğer").strip() or "Diğer", "unit": (it.unit or "adet").strip() or "adet", "quantity": it.quantity, "received_qty": 0, "manual": True})
    await db.orders.update_one({"id": oid}, {"$set": {"supplier_id": supplier["id"] if supplier else "", "supplier_name": supplier["name"] if supplier else "Tedarikçi belirtilmedi", "delivery_date": body.delivery_date or "", "note": body.note or "", "items": items}})
    return await db.orders.find_one({"id": oid}, {"_id": 0})


async def _ensure_product_for_item(item: dict) -> dict:
    """Return the product doc for an order item, creating it if manual + missing."""
    if item.get("product_id"):
        p = await db.products.find_one({"id": item["product_id"]})
        if p:
            return p
    # Try lookup by code
    code = (item.get("product_code") or "").strip()
    if code:
        p = await db.products.find_one({"code": code})
        if p:
            return p
    # Create a new product
    if not code:
        code = await _next_product_code()
    doc = {
        "id": new_id(),
        "code": code,
        "name": item.get("product_name") or code,
        "category": item.get("category") or "Diğer",
        "unit": item.get("unit") or "adet",
        "min_stock": 0.0, "current_stock": 0.0,
        "location": "", "quality": "", "brand": "",
        "created_at": now_utc().isoformat(),
    }
    await db.products.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def _get_toolholder_for_order_item(item: dict) -> dict:
    holder_id = item.get("toolholder_id")
    holder = await db.toolholders.find_one({"id": holder_id}) if holder_id else None
    if not holder:
        raise HTTPException(status_code=404, detail=f"Takım tutucu bulunamadı: {item.get('product_name', '')}")
    return holder


@api.post("/orders/{oid}/close")
async def close_order(oid: str, user=Depends(require_admin)):
    order = await db.orders.find_one({"id": oid})
    if not order:
        raise HTTPException(status_code=404, detail="Sipariş bulunamadı")
    if order.get("status") == "closed":
        raise HTTPException(status_code=400, detail="Sipariş zaten kapalı")
    if not order.get("supplier_id"):
        raise HTTPException(status_code=400, detail="Tedarikçisi belirtilmemiş siparişi önce Teslimat Al ekranından tedarikçi seçerek kaydedin")
    # Convert each item to the correct stock-in movement and update the order.
    new_items = [dict(it) for it in order.get("items", [])]
    for it in new_items:
        remaining = it["quantity"] - it.get("received_qty", 0)
        if remaining <= 0:
            continue
        if it.get("kind") == "toolholder":
            holder = await _get_toolholder_for_order_item(it)
            new_stock = holder.get("current_stock", 0) + remaining
            await db.toolholders.update_one({"id": holder["id"]}, {"$set": {"current_stock": new_stock}})
            await db.toolholder_movements.insert_one({
                "id": new_id(), "type": "in", "tool_holder_id": holder["id"], "name": holder["name"],
                "brand": holder.get("brand", ""), "holder_type": holder.get("type", ""),
                "quantity": remaining, "supplier": order["supplier_name"], "supplier_id": order["supplier_id"],
                "note": f"Sipariş #{order['id'][:8]} tam teslim alındı", "delivery_status": "full", "order_id": order["id"],
                "user_id": user["id"], "user_name": user["name"], "created_at": now_utc().isoformat(),
            })
        else:
            prod = await _ensure_product_for_item(it)
            it["product_id"] = prod["id"]
            it["product_code"] = prod["code"]
            it["product_name"] = prod["name"]
            it["manual"] = False
            new_stock = prod.get("current_stock", 0) + remaining
            await db.products.update_one({"id": prod["id"]}, {"$set": {"current_stock": new_stock}})
            await db.movements.insert_one({
                "id": new_id(), "type": "in", "product_id": prod["id"],
                "product_code": prod["code"], "product_name": prod["name"],
                "quantity": remaining, "unit_price": 0, "total": 0,
                "supplier": order["supplier_name"], "supplier_id": order["supplier_id"],
                "note": f"Sipariş #{order['id'][:8]} tam teslim alındı", "delivery_status": "full", "order_id": order["id"],
                "user_id": user["id"], "user_name": user["name"], "created_at": now_utc().isoformat(),
            })
        it["received_qty"] = it["quantity"]
    await db.orders.update_one({"id": oid},
                               {"$set": {"status": "closed",
                                         "closed_at": now_utc().isoformat(),
                                         "items": new_items}})
    return await db.orders.find_one({"id": oid}, {"_id": 0})


@api.delete("/orders/{oid}")
async def delete_order(oid: str, user=Depends(require_admin)):
    r = await db.orders.delete_one({"id": oid})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Sipariş bulunamadı")
    return {"ok": True}


@api.post("/orders/{oid}/receive")
async def receive_order(oid: str, body: ReceiveIn, user=Depends(require_admin)):
    order = await db.orders.find_one({"id": oid})
    if not order:
        raise HTTPException(status_code=404, detail="Sipariş bulunamadı")
    if order.get("status") == "closed":
        raise HTTPException(status_code=400, detail="Sipariş zaten kapalı")
    if not body.items:
        raise HTTPException(status_code=400, detail="Teslim alınacak kalem yok")

    supplier = None
    if body.supplier_id:
        supplier = await db.suppliers.find_one({"id": body.supplier_id}, {"_id": 0})
        if not supplier:
            raise HTTPException(status_code=404, detail="Seçilen tedarikçi bulunamadı")
    elif not order.get("supplier_id"):
        raise HTTPException(status_code=400, detail="Bu sipariş için teslimat tedarikçisi seçilmelidir")
    effective_supplier_id = supplier["id"] if supplier else order.get("supplier_id", "")
    effective_supplier_name = supplier["name"] if supplier else order.get("supplier_name", "Tedarikçi belirtilmedi")
    if supplier:
        await db.orders.update_one({"id": oid}, {"$set": {"supplier_id": effective_supplier_id, "supplier_name": effective_supplier_name}})
        order["supplier_id"] = effective_supplier_id
        order["supplier_name"] = effective_supplier_name

    new_items = [dict(it) for it in order["items"]]
    any_received_now = False
    product_movement_ids = []
    toolholder_movement_ids = []

    for rcv in body.items:
        if rcv.quantity <= 0:
            continue
        lookup_id = rcv.item_id or rcv.product_id
        it = None
        if rcv.kind == "toolholder":
            it = next((x for x in new_items if x.get("kind") == "toolholder" and (x.get("toolholder_id") == lookup_id or x.get("product_code") == lookup_id)), None)
        else:
            it = next((x for x in new_items if x.get("kind", "product") != "toolholder" and (x.get("product_id") == lookup_id or (x.get("product_id") is None and x.get("product_code") == lookup_id))), None)
            if it is None:
                it = next((x for x in new_items if x.get("kind", "product") != "toolholder" and x.get("product_code") == lookup_id), None)
        if not it:
            raise HTTPException(status_code=400, detail="Kalem sipariste yok")
        remaining = it["quantity"] - it.get("received_qty", 0)
        if rcv.quantity > remaining + 1e-9:
            raise HTTPException(status_code=400,
                                detail=f"{it['product_name']}: kalan {remaining} birim, fazla teslim alınamaz")
        it["received_qty"] = it.get("received_qty", 0) + rcv.quantity
        any_received_now = True

        if it.get("kind") == "toolholder":
            holder = await _get_toolholder_for_order_item(it)
            new_stock = holder.get("current_stock", 0) + rcv.quantity
            await db.toolholders.update_one({"id": holder["id"]}, {"$set": {"current_stock": new_stock}})
            movement_id = new_id()
            await db.toolholder_movements.insert_one({
                "id": movement_id, "type": "in", "tool_holder_id": holder["id"], "name": holder["name"],
                "brand": holder.get("brand", ""), "holder_type": holder.get("type", ""),
                "quantity": rcv.quantity, "supplier": order["supplier_name"], "supplier_id": order["supplier_id"],
                "note": f"Sipariş #{order['id'][:8]} kısmi teslimat", "order_id": order["id"],
                "user_id": user["id"], "user_name": user["name"], "created_at": now_utc().isoformat(),
            })
            toolholder_movement_ids.append(movement_id)
        else:
            prod = await _ensure_product_for_item(it)
            it["product_id"] = prod["id"]
            it["product_code"] = prod["code"]
            it["product_name"] = prod["name"]
            it["manual"] = False
            new_stock = prod.get("current_stock", 0) + rcv.quantity
            await db.products.update_one({"id": prod["id"]}, {"$set": {"current_stock": new_stock}})
            movement_id = new_id()
            await db.movements.insert_one({
                "id": movement_id, "type": "in", "product_id": prod["id"],
                "product_code": prod["code"], "product_name": prod["name"],
                "quantity": rcv.quantity, "unit_price": 0, "total": 0,
                "supplier": order["supplier_name"], "supplier_id": order["supplier_id"],
                "note": f"Sipariş #{order['id'][:8]} kısmi teslimat", "order_id": order["id"],
                "user_id": user["id"], "user_name": user["name"], "created_at": now_utc().isoformat(),
            })
            product_movement_ids.append(movement_id)

    if not any_received_now:
        raise HTTPException(status_code=400, detail="Geçerli teslim miktarı yok")

    all_received = all(it.get("received_qty", 0) >= it["quantity"] - 1e-9 for it in new_items)
    new_status = "closed" if all_received else "partial"
    if all_received:
        delivery_note = f"Sipariş #{order['id'][:8]} tam teslim alındı"
        # Aynı siparişin önceki kısmi teslim hareketleri de artık tam teslimin parçasıdır.
        await db.movements.update_many({"order_id": order["id"]}, {"$set": {"note": delivery_note, "delivery_status": "full"}})
        await db.toolholder_movements.update_many({"order_id": order["id"]}, {"$set": {"note": delivery_note, "delivery_status": "full"}})
    else:
        delivery_note = f"Sipariş #{order['id'][:8]} kısmi teslimat"
        if product_movement_ids:
            await db.movements.update_many({"id": {"$in": product_movement_ids}}, {"$set": {"note": delivery_note, "delivery_status": "partial"}})
        if toolholder_movement_ids:
            await db.toolholder_movements.update_many({"id": {"$in": toolholder_movement_ids}}, {"$set": {"note": delivery_note, "delivery_status": "partial"}})
    update_doc = {"items": new_items, "status": new_status}
    if new_status == "closed":
        update_doc["closed_at"] = now_utc().isoformat()
    await db.orders.update_one({"id": oid}, {"$set": update_doc})
    return await db.orders.find_one({"id": oid}, {"_id": 0})


# ==================== Products bulk import ====================
@api.get("/products/import/template")
async def product_import_template(user=Depends(get_current_user)):
    wb = Workbook()
    ws = wb.active
    ws.title = "Ürünler"
    ws.append(["Kod", "Ürün Adı", "Kategori", "Birim", "Minimum Stok", "Mevcut Stok", "Konum", "Kalite", "Marka", "Kesme Hızı", "Devir", "İlerleme", "Kullanılan Kesici Elmas Kodu", "Görsel", "Kesici Elmas Görseli"])
    ws.append(["", "Örnek Kesici Uç", "Kesici Uç", "adet", 10, 25, "Raf A-1", "TiN", "Sandvik", "120 m/dk", "3500 dev/dk", "450 mm/dk", "", "", ""])
    ws.append(["", "Örnek Matkap Ø8", "Matkap", "adet", 5, 15, "Raf B-2", "HSS", "Bosch", "80 m/dk", "2800 dev/dk", "220 mm/dk", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="urun_sablonu.xlsx"'},
    )


@api.post("/products/import")
async def product_import(file: UploadFile = File(...), commit: bool = False,
                         user=Depends(require_admin)):
    if not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Sadece .xlsx dosyası yükleyin")
    content = await file.read()
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Excel dosyası okunamadı")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Dosyada veri yok (başlık + en az bir satır gerekli)")

    def _header_key(value):
        text = unicodedata.normalize("NFKD", str(value or "").casefold())
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
        text = text.translate(str.maketrans({"ı": "i"}))
        return "_".join("".join(ch if ch.isalnum() else " " for ch in text).split())

    # Accept both the original English import template and the Turkish headers
    # used by the Products export. This also tolerates minor punctuation/spacing.
    aliases = {
        "kod": "code", "code": "code",
        "urun_adi": "name", "urun_adı": "name", "name": "name",
        "kategori": "category", "category": "category",
        "birim": "unit", "unit": "unit",
        "minimum_stok": "min_stock", "min_stock": "min_stock",
        "mevcut_stok": "current_stock", "current_stock": "current_stock",
        "konum": "location", "location": "location",
        "kalite": "quality", "quality": "quality",
        "marka": "brand", "brand": "brand",
        "kesme_hizi": "cutting_speed", "cutting_speed": "cutting_speed",
        "devir": "spindle_speed", "spindle_speed": "spindle_speed",
        "ilerleme": "feed_rate", "feed_rate": "feed_rate",
        "kullanilan_kesici_elmas_kodu": "used_diamond_code", "used_diamond_code": "used_diamond_code",
        "gorsel": "image_url", "image_url": "image_url",
        "kesici_elmas_gorseli": "diamond_image_url", "diamond_image_url": "diamond_image_url",
    }
    idx = {}
    for i, raw_header in enumerate(rows[0]):
        key = _header_key(raw_header)
        canonical = aliases.get(key)
        # Some exported workbooks include the unit in the header itself,
        # e.g. "Kesme Hızı (m/dk)". Match the canonical field prefix too.
        if not canonical:
            for alias_key, alias_value in aliases.items():
                if key.startswith(f"{alias_key}_"):
                    canonical = alias_value
                    break
        if canonical:
            idx[canonical] = i
    for r in ("name", "category"):
        if r not in idx:
            raise HTTPException(status_code=400, detail=f"Zorunlu sütun eksik: {r}")

    def _get(row, col, default=None):
        i = idx.get(col)
        if i is None or i >= len(row):
            return default
        return row[i]

    def _safe_str(v):
        if v is None:
            return ""
        return str(v).strip().lstrip("\ufeff")

    def _safe_num(v, default=0.0):
        if v is None or (isinstance(v, str) and not v.strip()):
            return default
        try:
            if isinstance(v, str):
                v = v.replace(",", ".").strip()
            x = float(v)
        except (TypeError, ValueError):
            raise
        if x != x or x == float("inf") or x == float("-inf"):
            return default
        return x

    preview = []
    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(v is None or _safe_str(v) == "" for v in row):
            continue
        code = _safe_str(_get(row, "code"))
        name = _safe_str(_get(row, "name"))
        category = _safe_str(_get(row, "category"))
        if not name or not category:
            preview.append({"row": row_num, "action": "skip",
                            "error": "name/category boş olamaz",
                            "data": {"code": code, "name": name, "category": category}})
            continue
        try:
            unit = _safe_str(_get(row, "unit")) or "adet"
            min_stock = _safe_num(_get(row, "min_stock"), 0.0)
            current_stock = _safe_num(_get(row, "current_stock"), 0.0)
        except (TypeError, ValueError):
            preview.append({"row": row_num, "action": "skip",
                            "error": "min_stock / current_stock sayı olmalı",
                            "data": {"code": code}})
            continue
        location = _safe_str(_get(row, "location"))
        quality = _safe_str(_get(row, "quality"))
        brand = _safe_str(_get(row, "brand"))
        cutting_speed = _safe_str(_get(row, "cutting_speed"))
        spindle_speed = _safe_str(_get(row, "spindle_speed"))
        feed_rate = _safe_str(_get(row, "feed_rate"))
        used_diamond_code = _safe_str(_get(row, "used_diamond_code"))
        image_url = _safe_str(_get(row, "image_url"))
        diamond_image_url = _safe_str(_get(row, "diamond_image_url"))
        existing = await db.products.find_one({"code": code}) if code else None
        action = "update" if existing else "create"
        preview.append({
            "row": row_num, "action": action, "error": None,
            "data": {"code": code, "name": name, "category": category, "unit": unit,
                     "min_stock": min_stock, "current_stock": current_stock,
                     "location": location, "quality": quality, "brand": brand, "cutting_speed": cutting_speed, "spindle_speed": spindle_speed, "feed_rate": feed_rate, "used_diamond_code": used_diamond_code,
                     "image_url": image_url, "diamond_image_url": diamond_image_url},
        })

    stats = {
        "total": len(preview),
        "create": sum(1 for p in preview if p["action"] == "create"),
        "update": sum(1 for p in preview if p["action"] == "update"),
        "skip": sum(1 for p in preview if p["action"] == "skip"),
    }

    if not commit:
        return {"committed": False, "stats": stats, "preview": preview}

    created, updated = 0, 0
    for p in preview:
        if p["action"] == "skip":
            continue
        d = p["data"]
        if p["action"] == "create":
            if not d.get("code"):
                d["code"] = await _next_product_code()
            _attach_thumbs(d)
            await db.products.insert_one({**d, "id": new_id(),
                                          "created_at": now_utc().isoformat()})
            created += 1
        else:
            # Exported workbooks may contain embedded images while the visible
            # image URL cells are blank. Do not erase existing media (or other
            # optional metadata) merely because an import column is empty.
            update_data = {
                key: value for key, value in d.items()
                if key not in {"image_url", "diamond_image_url", "used_diamond_code"}
                or _safe_str(value) != ""
            }
            _attach_thumbs(update_data, only=set(update_data.keys()))
            await db.products.update_one({"code": d["code"]}, {"$set": update_data})
            updated += 1
    return {"committed": True, "stats": stats, "created": created,
            "updated": updated, "preview": preview}


# ==================== Daily digest email + scheduler ====================
TR_TZ = ZoneInfo("Europe/Istanbul")


async def send_daily_digest():
    """Send yesterday's stock in/out summary to OWNER_EMAIL."""
    if not EMAIL_KEY or not OWNER_EMAIL:
        logger.info("Daily digest: email not configured, skipping")
        return

    now_tr = datetime.now(TR_TZ)
    yesterday = (now_tr - timedelta(days=1)).date()
    day_start = datetime.combine(yesterday, datetime.min.time(), tzinfo=TR_TZ).astimezone(timezone.utc).isoformat()
    day_end = datetime.combine(yesterday, datetime.max.time(), tzinfo=TR_TZ).astimezone(timezone.utc).isoformat()

    movements = await db.movements.find(
        {"created_at": {"$gte": day_start, "$lte": day_end}}, {"_id": 0}
    ).to_list(5000)

    ins = [m for m in movements if m.get("type") == "in"]
    outs = [m for m in movements if m.get("type") == "out"]
    in_total = round(sum(m.get("total", 0) for m in ins), 2)
    out_total = round(sum(m.get("total", 0) for m in outs), 2)

    def _rows(items):
        if not items:
            return '<tr><td colspan="4" style="padding:12px; color:#94a3b8; text-align:center;">Kayıt yok</td></tr>'
        return "".join(
            f'<tr><td style="padding:8px 12px; border-top:1px solid #334155;">{m.get("product_code","")}</td>'
            f'<td style="padding:8px 12px; border-top:1px solid #334155;">{m.get("product_name","")}</td>'
            f'<td style="padding:8px 12px; border-top:1px solid #334155; text-align:right; color:#e2e8f0;">{m.get("quantity",0)}</td>'
            f'<td style="padding:8px 12px; border-top:1px solid #334155; text-align:right; color:#e2e8f0;">₺{m.get("total",0):,.2f}</td></tr>'
            for m in items
        )

    subject = f"[Günlük Özet] {yesterday.strftime('%d.%m.%Y')} — Takımhane Hareketleri"
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width:720px; margin:0 auto; background:#0f172a; color:#f8fafc; padding:24px; border-radius:12px;">
      <h2 style="color:#60a5fa; margin:0 0 4px 0; font-size:22px;">Günlük Takımhane Özeti</h2>
      <div style="color:#94a3b8; font-size:13px; margin-bottom:20px;">{yesterday.strftime('%d %B %Y')}</div>

      <div style="display:flex; gap:12px; margin-bottom:24px;">
        <div style="flex:1; background:#1e293b; padding:16px; border-radius:8px; border-left:3px solid #10b981;">
          <div style="color:#94a3b8; font-size:11px; text-transform:uppercase; letter-spacing:1px;">Giriş</div>
          <div style="font-size:24px; font-weight:bold; color:#10b981;">{len(ins)}</div>
          <div style="color:#cbd5e1; font-size:13px;">₺{in_total:,.2f}</div>
        </div>
        <div style="flex:1; background:#1e293b; padding:16px; border-radius:8px; border-left:3px solid #f59e0b;">
          <div style="color:#94a3b8; font-size:11px; text-transform:uppercase; letter-spacing:1px;">Çıkış</div>
          <div style="font-size:24px; font-weight:bold; color:#f59e0b;">{len(outs)}</div>
          <div style="color:#cbd5e1; font-size:13px;">₺{out_total:,.2f}</div>
        </div>
      </div>

      <h3 style="color:#10b981; font-size:15px; margin:16px 0 8px 0;">Stok Girişleri</h3>
      <table style="width:100%; border-collapse:collapse; background:#1e293b; border-radius:6px; overflow:hidden; font-size:13px;">
        <thead><tr style="background:#0f172a;">
          <th style="padding:10px 12px; text-align:left; color:#94a3b8;">Kod</th>
          <th style="padding:10px 12px; text-align:left; color:#94a3b8;">Ürün</th>
          <th style="padding:10px 12px; text-align:right; color:#94a3b8;">Miktar</th>
          <th style="padding:10px 12px; text-align:right; color:#94a3b8;">Tutar</th>
        </tr></thead>
        <tbody>{_rows(ins)}</tbody>
      </table>

      <h3 style="color:#f59e0b; font-size:15px; margin:20px 0 8px 0;">Stok Çıkışları</h3>
      <table style="width:100%; border-collapse:collapse; background:#1e293b; border-radius:6px; overflow:hidden; font-size:13px;">
        <thead><tr style="background:#0f172a;">
          <th style="padding:10px 12px; text-align:left; color:#94a3b8;">Kod</th>
          <th style="padding:10px 12px; text-align:left; color:#94a3b8;">Ürün</th>
          <th style="padding:10px 12px; text-align:right; color:#94a3b8;">Miktar</th>
          <th style="padding:10px 12px; text-align:right; color:#94a3b8;">Tutar</th>
        </tr></thead>
        <tbody>{_rows(outs)}</tbody>
      </table>

      <p style="color:#94a3b8; font-size:12px; margin-top:24px;">CNC Takımhane Stok Takip Sistemi — Otomatik günlük özet</p>
    </div>
    """
    if await send_email_resend(OWNER_EMAIL, subject, html):
        logger.info(f"Daily digest sent for {yesterday}")
    else:
        logger.error("Daily digest email failed")


@api.post("/admin/send-daily-digest")
async def trigger_daily_digest(user=Depends(require_admin)):
    """Manual trigger for daily digest — useful for testing."""
    await send_daily_digest()
    return {"ok": True}


@api.get("/cron/daily-digest")
async def cron_daily_digest(request: Request):
    """Sunucusuz ortamda (Vercel Cron) günlük özeti tetikler."""
    secret = os.environ.get("CRON_SECRET", "")
    if secret and request.headers.get("authorization") != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Yetkisiz istek")
    # Günlük özet e-postası istenmediğinde DISABLE_DAILY_DIGEST=1 ile sessizce atlanır.
    if os.environ.get("DISABLE_DAILY_DIGEST", "").lower() in {"1", "true", "yes"}:
        logger.info("Daily digest skipped by DISABLE_DAILY_DIGEST")
        return {"ok": True, "skipped": True, "reason": "DISABLE_DAILY_DIGEST"}
    await send_daily_digest()
    return {"ok": True}


_scheduler: Optional[AsyncIOScheduler] = None


@app.on_event("startup")
async def start_scheduler():
    global _scheduler
    # Sunucusuz ortamda (Vercel) her örnek kendi zamanlayıcısını başlatıp günlük
    # özeti birden çok kez gönderebilir; bu yüzden orada kapatılır.
    if os.environ.get("DISABLE_SCHEDULER", "").lower() in {"1", "true", "yes"}:
        logger.info("Scheduler disabled by DISABLE_SCHEDULER")
        return
    if os.environ.get("DISABLE_DAILY_DIGEST", "").lower() in {"1", "true", "yes"}:
        logger.info("Daily digest scheduler disabled by DISABLE_DAILY_DIGEST")
        return
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone=TR_TZ)
        _scheduler.add_job(send_daily_digest, CronTrigger(hour=8, minute=0, timezone=TR_TZ),
                           id="daily_digest", replace_existing=True)
        _scheduler.start()
        logger.info("Scheduler started: daily digest at 08:00 Europe/Istanbul")


@app.on_event("shutdown")
async def stop_scheduler():
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None


app.include_router(api)
