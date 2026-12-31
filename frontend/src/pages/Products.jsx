import { useEffect, useMemo, useRef, useState } from "react";
import * as XLSX from "xlsx";
import { downloadImageWorkbook, imageExportNotice } from "@/lib/excelExport";
import api, { formatApiErrorDetail } from "@/lib/api";
import { toast } from "sonner";
import {
  Plus, Minus, Pencil, Trash2, Search, AlertTriangle, FileSpreadsheet, Wand2, History,
  Boxes, CircleDot, Hexagon, Compass, Target, Disc3, Layers, Gauge, Sparkles, X, PackageCheck, PackageX,
  Camera, Loader2, Check,
} from "lucide-react";
import ProductImport from "@/components/ProductImport";
import ImageUpload, { ImageHover } from "@/components/ImageUpload";
import QrScannerButton from "@/components/QrScanner";
import FloatingAddButton from "@/components/FloatingAddButton";
import FormShell from "@/components/FormShell";
import { useAuth } from "@/context/AuthContext";
import { dateOnly } from "@/lib/dateFormat";

import { intOnly } from "@/lib/numbers";
const emptyForm = { code: "", name: "", category: "Kesici Uç", unit: "adet", min_stock: 0, current_stock: 0, location: "", quality: "", brand: "", supplier_id: "", supplier_name: "", cutting_speed: "", spindle_speed: "", feed_rate: "", is_special: false, image_url: "", image_url_2: "", used_diamond_code: "", diamond_image_url: "", diamond_product_id: "" };
const DEFAULT_CATS = ["Kesici Uç", "Matkap", "Kater", "Apparat", "Ölçüm Aleti", "Diğer"];
const CATS_STORAGE_KEY = "cnc_extra_categories";
const QUICK_SCRAP_REASONS = ["Kırıldı", "Ezildi / deforme oldu", "Aşındı", "Ölçü toleransı dışına çıktı", "Yanlış kullanım kaynaklı hasar", "Korozyon / paslanma", "Kayboldu / bulunamıyor", "Diğer"];
const MAX_EMBEDDED_EXPORT_IMAGES = 60;
const localDate = () => {
  const date = new Date();
  const offset = date.getTimezoneOffset();
  return new Date(date.getTime() - offset * 60000).toISOString().slice(0, 10);
};

// Stok adetlerini binlik ayraçla göster (12.345)
const fmtQty = (value) => new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 0 }).format(Number(value) || 0);

const normalizeCameraValue = (value) => String(value || "")
  .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  .toLocaleLowerCase("tr-TR")
  .replace(/[^a-z0-9]+/gi, " ")
  .trim().replace(/\s+/g, " ");

const findProductByScanValue = (products, rawValue) => {
  const scanned = normalizeCameraValue(rawValue);
  if (!scanned) return null;
  const matches = products.filter((p) => {
    const code = normalizeCameraValue(p.code);
    const name = normalizeCameraValue(p.name);
    return (code && (scanned === code || scanned.includes(code))) || (name && (scanned === name || scanned.includes(name)));
  });
  return matches.length === 1 ? matches[0] : null;
};

// Kategori kartlarında dönen renk/ikon paleti
const CAT_TONES = [
  { Icon: CircleDot, box: "bg-blue-500/15 text-blue-300", bar: "bg-blue-400" },
  { Icon: Hexagon, box: "bg-violet-500/15 text-violet-300", bar: "bg-violet-400" },
  { Icon: Compass, box: "bg-emerald-500/15 text-emerald-300", bar: "bg-emerald-400" },
  { Icon: Target, box: "bg-amber-500/15 text-amber-300", bar: "bg-amber-400" },
  { Icon: Disc3, box: "bg-cyan-500/15 text-cyan-300", bar: "bg-cyan-400" },
  { Icon: Layers, box: "bg-rose-500/15 text-rose-300", bar: "bg-rose-400" },
  { Icon: Gauge, box: "bg-lime-500/15 text-lime-300", bar: "bg-lime-400" },
  { Icon: Sparkles, box: "bg-indigo-500/15 text-indigo-300", bar: "bg-indigo-400" },
];

export default function Products() {
  const { isAdmin } = useAuth();
  const [items, setItems] = useState([]);
  const [exportingExcel, setExportingExcel] = useState(false);
  const [suppliers, setSuppliers] = useState([]);
  const [q, setQ] = useState("");
  const [columnFilters, setColumnFilters] = useState({ code: "", name: "", category: "", brand: "", supplier: "", location: "", stock: "all" });
  const [activeCategory, setActiveCategory] = useState("");
  const [groupQuery, setGroupQuery] = useState("");
  const [groupStock, setGroupStock] = useState("all");
  const groupPanelRef = useRef(null);
  const [catImages, setCatImages] = useState({});
  const [imageBusy, setImageBusy] = useState("");
  const catImageInputRef = useRef(null);
  const pendingCategoryRef = useRef("");

  const pickCategoryImage = (name) => {
    pendingCategoryRef.current = name;
    catImageInputRef.current?.click();
  };

  const handleCategoryImageFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    const name = pendingCategoryRef.current;
    if (!file || !name) return;
    if (!file.type.startsWith("image/")) {
      toast.error("Lütfen bir görsel dosyası seçin");
      return;
    }
    setImageBusy(name);
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Görsel okunamadı"));
        reader.readAsDataURL(file);
      });
      const compressed = await new Promise((resolve) => {
        const img = new Image();
        img.onload = () => {
          try {
            const maxSide = 520;
            const scale = Math.min(1, maxSide / Math.max(img.width || 1, img.height || 1));
            const canvas = document.createElement("canvas");
            canvas.width = Math.max(1, Math.round((img.width || 1) * scale));
            canvas.height = Math.max(1, Math.round((img.height || 1) * scale));
            const ctx = canvas.getContext("2d");
            if (!ctx) { resolve(dataUrl); return; }
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            resolve(canvas.toDataURL("image/jpeg", 0.82));
          } catch {
            resolve(dataUrl);
          }
        };
        img.onerror = () => resolve(dataUrl);
        img.src = dataUrl;
      });
      await api.post("/category-images", { category: name, image_url: compressed });
      setCatImages((prev) => ({ ...prev, [name]: compressed }));
      toast.success(`${name} görseli kaydedildi`);
    } catch (err) {
      toast.error(formatApiErrorDetail(err.response?.data?.detail) || "Görsel yüklenemedi");
    } finally {
      setImageBusy("");
    }
  };

  const removeCategoryImage = async (name) => {
    setImageBusy(name);
    try {
      await api.delete("/category-images", { params: { category: name } });
      setCatImages((prev) => {
        const next = { ...prev };
        delete next[name];
        return next;
      });
      toast.success(`${name} görseli kaldırıldı`);
    } catch (err) {
      toast.error(formatApiErrorDetail(err.response?.data?.detail) || "Görsel kaldırılamadı");
    } finally {
      setImageBusy("");
    }
  };

  useEffect(() => {
    if (!activeCategory) return undefined;
    const timer = setTimeout(() => {
      groupPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 90);
    return () => clearTimeout(timer);
  }, [activeCategory]);
  const [showForm, setShowForm] = useState(false);
  const [formModal, setFormModal] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [editId, setEditId] = useState(null);
  const [editImages, setEditImages] = useState({});
  const [extraCats, setExtraCats] = useState(() => {
    try { return JSON.parse(localStorage.getItem(CATS_STORAGE_KEY)) || []; } catch { return []; }
  });
  const [newCat, setNewCat] = useState("");
  const [showNewCat, setShowNewCat] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [stockAdd, setStockAdd] = useState({ query: "", productId: "", quantity: "" });
  const [diamondSearch, setDiamondSearch] = useState("");
  const [quickStock, setQuickStock] = useState({ productId: "", direction: "in", quantity: "", note: "" });
  const [movementProduct, setMovementProduct] = useState(null);
  const [movementRows, setMovementRows] = useState([]);
  const [movementLoading, setMovementLoading] = useState(false);
  const [movementFilters, setMovementFilters] = useState(() => { const to = new Date(); const from = new Date(); from.setFullYear(from.getFullYear() - 1); return { date_from: from.toISOString().slice(0, 10), date_to: to.toISOString().slice(0, 10) }; });
  const [quickScrap, setQuickScrap] = useState(null);
  const [quickScrapOptions, setQuickScrapOptions] = useState({ personnel: [], machines: [] });
  const [quickScrapLoading, setQuickScrapLoading] = useState(false);
  const [quickScrapSaving, setQuickScrapSaving] = useState(false);

  const load = async () => {
    const [productsResponse, suppliersResponse, catImageResponse, catResponse] = await Promise.all([
      api.get("/products"),
      api.get("/suppliers").catch(() => ({ data: [] })),
      api.get("/category-images").catch(() => ({ data: { items: [] } })),
      api.get("/categories").catch(() => ({ data: { items: [] } })),
    ]);
    setItems(productsResponse.data);
    setSuppliers(suppliersResponse.data || []);
    const map = {};
    (catImageResponse.data?.items || []).forEach((row) => { if (row?.category) map[row.category] = row.image_url; });
    setCatImages(map);
    // Kullanıcının eklediği kategoriler sunucuda tutulur; tarayıcıda kalan eski liste ile birleştirilir.
    const serverCats = (catResponse.data?.items || []).map((c) => String(c || "").trim()).filter(Boolean);
    if (serverCats.length) {
      setExtraCats((prev) => Array.from(new Set([...prev, ...serverCats])));
      try { localStorage.setItem(CATS_STORAGE_KEY, JSON.stringify(serverCats)); } catch { /* yoksay */ }
    }
  };
  useEffect(() => { load(); }, []);

  // Liste yalnızca küçük önizlemeyi taşır; büyütünce ürünün gerçek görseli çekilir.
  const loadFullProductImage = async (productId, key = "image_url") => {
    if (!productId) return "";
    try {
      const { data } = await api.get(`/products/${productId}/images`);
      return data?.[key] || "";
    } catch {
      return "";
    }
  };

  // Yeni ürün formunu sayfa içinde ya da modal olarak aç
  const openNewProduct = (asModal = false) => {
    setForm(emptyForm);
    setEditId(null);
    setStockAdd({ query: "", productId: "", quantity: "" });
    setDiamondSearch("");
    setFormModal(asModal);
    setShowForm(true);
    if (!asModal) requestAnimationFrame(() => document.getElementById("product-new-form")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  
  const exportExcel = async (includeImages = true) => {
    if (exportingExcel) return;
    if (!filtered.length) {
      toast.info("Dışa aktarılacak ürün bulunamadı");
      return;
    }
    setExportingExcel(true);
    try {
      // Listede küçük önizleme var; Excel'e aktarırken ürünlerin gerçek görselleri toplu çekilir.
      let fullImages = {};
      if (includeImages) {
        const ids = filtered.map((p) => p.id).filter(Boolean);
        for (let i = 0; i < ids.length; i += 40) {
          try {
            const { data } = await api.get("/products-images", { params: { ids: ids.slice(i, i + 40).join(",") }, timeout: 15000 });
            (data.items || []).forEach((row) => { fullImages[row.id] = row; });
          } catch { /* görsel alınamazsa önizleme ile devam edilir */ }
        }
      }

      let embeddedImageCount = 0;
      const rows = filtered.map((p) => {
        const imageUrl = (fullImages[p.id] && fullImages[p.id].image_url) || p.image_url || "";
        const canEmbedImage = !includeImages || !imageUrl.startsWith("data:image/") || embeddedImageCount < MAX_EMBEDDED_EXPORT_IMAGES;
        if (includeImages && imageUrl.startsWith("data:image/") && canEmbedImage) embeddedImageCount += 1;
        return {
        "Kod": p.code || "",
        "Ürün Adı": p.name || "",
        "Kategori": p.category || "",
        "Birim": p.unit || "",
        "Marka": p.brand || "",
        "Tedarikçi": p.supplier_name || "",
        "Kalite": p.quality || "",
        "Kesme Hızı": p.cutting_speed || "",
        "Devir": p.spindle_speed || "",
        "İlerleme": p.feed_rate || "",
        "Konum": p.location || "",
        "Minimum Stok": p.min_stock ?? 0,
        "Mevcut Stok": p.current_stock ?? 0,
        "Bilemede": p.in_sharpening ?? 0,
        "Özel Takım": p.is_special ? "Evet" : "Hayır",
        "Kullanılan Kesici Elmas Kodu": p.used_diamond_code || "",
        "Görsel": "",
        __imageUrl: canEmbedImage ? imageUrl : "",
        };
      });
      const filename = `YAZKAN-urunler-${includeImages ? "resimli" : "resimsiz"}-${new Date().toISOString().slice(0, 10)}.xlsx`;

      if (includeImages) {
        await downloadImageWorkbook({ sheetName: "Ürünler", rows, imageKey: "Görsel", imageSourceKey: "__imageUrl", filename, includeImages: true });
      } else {
        const worksheet = XLSX.utils.json_to_sheet(rows.map(({ __imageUrl, "Görsel": _image, ...row }) => row));
        const workbook = XLSX.utils.book_new();
        XLSX.utils.book_append_sheet(workbook, worksheet, "Ürünler");
        XLSX.writeFile(workbook, filename);
      }
      toast.success(`${rows.length} ürün ${includeImages ? "resimli" : "resimsiz"} Excel'e aktarıldı${embeddedImageCount >= MAX_EMBEDDED_EXPORT_IMAGES ? ` (en fazla ${MAX_EMBEDDED_EXPORT_IMAGES} görsel gömüldü)` : ""}`);
    } catch (error) {
      console.error("Ürünler Excel dışa aktarma hatası", error);
      toast.error("Excel dosyası oluşturulamadı. Lütfen tekrar deneyin.");
    } finally {
      setExportingExcel(false);
    }
  };

  const downloadImportTemplate = () => {
    const rows = [
      { code: "", name: "Örnek Kesici Uç", category: "Kesici Uç", unit: "adet", brand: "Örnek Marka", quality: "P25", location: "A-01", min_stock: 2, current_stock: 10, cutting_speed: "120", spindle_speed: "3500", feed_rate: "450", is_special: "Hayır", used_diamond_code: "", image_url: "Görsel 1 URL veya data:image/...", image_url_2: "Görsel 2 URL veya data:image/...", diamond_image_url: "Kesici elmas görseli URL veya data:image/..." },
      { code: "MEVCUT_ÜRÜN_KODU", name: "Mevcut ürüne stok ekleme", category: "Kesici Uç", unit: "adet", brand: "Aynı marka", quality: "Aynı kalite", location: "", min_stock: "", current_stock: 5, is_special: "Hayır" },
    ];
    const worksheet = XLSX.utils.json_to_sheet(rows); const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, "Ürün Şablonu");
    XLSX.writeFile(workbook, "urunler-ice-aktarma-sablonu.xlsx");
    toast.success("Ürün içe aktarma şablonu indirildi");
  };

  const allCats = Array.from(new Set([...DEFAULT_CATS, ...extraCats, ...items.map((p) => p.category).filter(Boolean)]));

  // Kategori grupları: her grup için ürün adedi ve stok sağlığı (stokta / kritik / yok)
  const categoryGroups = useMemo(() => {
    const map = new Map();
    const ensure = (name) => {
      if (!map.has(name)) map.set(name, { name, total: 0, stock: 0, ok: 0, critical: 0, out: 0 });
      return map.get(name);
    };
    // Henüz ürünü olmayan yeni kategoriler de kart olarak görünsün (0 ürün).
    extraCats.forEach((c) => { const n = String(c || "").trim(); if (n) ensure(n); });
    items.forEach((p) => {
      const name = (p.category || "Diğer").trim();
      const g = ensure(name);
      const stock = Number(p.current_stock || 0);
      const min = Number(p.min_stock || 0);
      g.total += 1;
      g.stock += stock;
      if (stock <= 0) g.out += 1;
      else if (stock <= min) g.critical += 1;
      else g.ok += 1;
    });
    return Array.from(map.values()).sort((a, b) => b.total - a.total || a.name.localeCompare(b.name, "tr"));
  }, [items, extraCats]);

  const stockTotals = useMemo(() => categoryGroups.reduce(
    (acc, g) => ({ total: acc.total + g.total, stock: acc.stock + g.stock, ok: acc.ok + g.ok, critical: acc.critical + g.critical, out: acc.out + g.out }),
    { total: 0, stock: 0, ok: 0, critical: 0, out: 0 },
  ), [categoryGroups]);

  const addCategory = async () => {
    const c = newCat.trim().replace(/\s+/g, " ");
    if (!c) return;
    let finalName = c;
    try {
      const res = await api.post("/categories", { name: c });
      finalName = res.data?.name || c;
      toast.success(`"${finalName}" kategorisi eklendi — kategori kartlarına otomatik geldi`);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Kategori eklenemedi");
      return;
    }
    const next = Array.from(new Set([...extraCats, finalName]));
    setExtraCats(next);
    try { localStorage.setItem(CATS_STORAGE_KEY, JSON.stringify(next)); } catch { /* yoksay */ }
    setForm({ ...form, category: finalName });
    setNewCat(""); setShowNewCat(false);
  };

  const removeCategory = async (name) => {
    if (!name) return;
    try {
      await api.delete("/categories", { params: { name } });
      setExtraCats((prev) => prev.filter((c) => String(c).trim() !== name));
      if (activeCategory === name) { setActiveCategory(""); setGroupQuery(""); setGroupStock("all"); }
      toast.success(`"${name}" kategorisi silindi`);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Kategori silinemedi");
    }
  };

  const existingMatches = items.filter((p) => { const s = stockAdd.query.toLowerCase().trim(); return !s || `${p.code || ""} ${p.name || ""} ${p.brand || ""} ${p.quality || ""}`.toLowerCase().includes(s); });
  const diamondMatches = items.filter((p) => { const s = diamondSearch.toLocaleLowerCase("tr-TR").trim(); return !s || `${p.code || ""} ${p.name || ""} ${p.brand || ""} ${p.quality || ""}`.toLocaleLowerCase("tr-TR").includes(s); });
  const productIdentity = (value) => String(value || "").trim().toLocaleLowerCase("tr-TR");
  const nameMatches = form.name.trim().length >= 2
    ? items.filter((p) => productIdentity(p.name) === productIdentity(form.name) && productIdentity(p.brand) === productIdentity(form.brand))
    : [];

  const selectExistingForStock = (p) => {
    setStockAdd({ query: `${p.name}${p.brand ? ` ${p.brand}` : ""}`, productId: p.id, quantity: "" });
    toast.info(`${p.name} mevcut stok kartı seçildi. Eklenecek adedi girin.`);
  };

  const handleProductScan = (code) => {
    const match = findProductByScanValue(items, code);
    if (!match) {
      setStockAdd({ query: code, productId: "", quantity: "" });
      return toast.error(`Kare kod metniyle eşleşen kayıtlı ürün bulunamadı: ${code}`);
    }
    selectExistingForStock(match);
    toast.success(`Kayıtlı ürün bulundu: ${match.name}${match.brand ? ` — ${match.brand}` : ""}`);
  };

  const addExistingStock = async () => {
    const qty = Number(stockAdd.quantity);
    if (!stockAdd.productId) return toast.error("Önce stoktaki ürünü seçin");
    if (!Number.isFinite(qty) || qty <= 0) return toast.error("Eklenecek adet 0'dan büyük olmalıdır");
    try {
      const r = await api.post("/stock/in", { product_id: stockAdd.productId, quantity: qty, supplier: "Ürünler sayfası stok artırma" });
      toast.success(`Stok artırıldı. Yeni stok: ${r.data.new_stock}`);
      setStockAdd({ query: "", productId: "", quantity: "" });
      setShowForm(false);
      load();
    } catch (e) { toast.error(e.response?.data?.detail || "Stok artırılamadı"); }
  };

  const loadProductMovements = async (product, filters = movementFilters) => {
    if (!filters.date_from || !filters.date_to) return toast.error("Başlangıç ve bitiş tarihi seçin");
    const from = new Date(`${filters.date_from}T00:00:00`);
    const to = new Date(`${filters.date_to}T23:59:59`);
    const days = (to - from) / 86400000;
    if (from > to) return toast.error("Başlangıç tarihi bitiş tarihinden sonra olamaz");
    if (days > 366) return toast.error("Hareket tarihi aralığı en fazla 1 yıl olabilir");
    setMovementLoading(true);
    try {
      const response = await api.get("/movements", { params: { product_id: product.id, date_from: filters.date_from, date_to: filters.date_to, limit: 500 } });
      setMovementProduct(product); setMovementRows(response.data || []);
    } catch (e) { toast.error(e.response?.data?.detail || "Ürün hareketleri yüklenemedi"); }
    finally { setMovementLoading(false); }
  };
  const openProductMovements = (product) => { setMovementProduct(product); loadProductMovements(product); };
  const quickAdjust = async (e, productId) => {
    e.preventDefault();
    const qty = Number(quickStock.quantity);
    if (!Number.isFinite(qty) || qty <= 0) return toast.error("Miktar 0'dan büyük olmalıdır");
    try {
      const r = await api.post(`/products/${productId}/quick-stock`, { quantity: qty, direction: quickStock.direction, note: quickStock.note || "Ürünler sayfası hızlı stok işlemi" });
      if (r.data.negative) toast.warning(`Stok eksiltildi. DİKKAT: Bakiye eksiye düştü! Yeni stok: ${r.data.new_stock}. Sayımı düzeltmek için ürünü düzenleyip "Mevcut Stok" alanına gerçek miktarı yazın.`);
      else toast.success(`${quickStock.direction === "in" ? "Stok artırıldı" : "Stok eksiltildi"}. Yeni stok: ${r.data.new_stock}`);
      setQuickStock({ productId: "", direction: "in", quantity: "", note: "" });
      load();
    } catch (e) { toast.error(e.response?.data?.detail || "Hızlı stok işlemi yapılamadı"); }
  };

  const openQuickScrap = async (product) => {
    setQuickScrap({ product, scrap_reason: "", operator_personnel_id: "", machine_id: "", part_no: "", scrap_date: localDate() });
    if (quickScrapOptions.personnel.length || quickScrapOptions.machines.length) return;
    setQuickScrapLoading(true);
    try {
      const [personnelResponse, machinesResponse] = await Promise.all([api.get("/personnel"), api.get("/machines")]);
      setQuickScrapOptions({ personnel: personnelResponse.data || [], machines: machinesResponse.data || [] });
    } catch (e) {
      toast.error(e.response?.data?.detail || "Personel ve tezgâh listeleri yüklenemedi");
    } finally {
      setQuickScrapLoading(false);
    }
  };

  const submitQuickScrap = async (e) => {
    e.preventDefault();
    if (!quickScrap?.product) return;
    if (!quickScrap.scrap_reason || !quickScrap.operator_personnel_id || !quickScrap.machine_id || !quickScrap.part_no.trim() || !quickScrap.scrap_date) {
      toast.error("Hurda tarihi, nedeni, kıran kişi, tezgâh ve parça no zorunludur");
      return;
    }
    setQuickScrapSaving(true);
    try {
      const product = quickScrap.product;
      await api.post(`/products/${product.id}/scrap`, {
        stock_type: "product", product_id: product.id, quantity: 1,
        scrap_reason: quickScrap.scrap_reason,
        description: "Ürünler sayfasından hızlı hurda/kullanım dışı kaydı",
        scrap_date: quickScrap.scrap_date, location: product.location || "",
        machine_id: quickScrap.machine_id, operator_personnel_id: quickScrap.operator_personnel_id,
        part_no: quickScrap.part_no.trim(), production_product: "",
      });
      toast.success(`${product.name} için hızlı hurda kaydı oluşturuldu. Hurda/Kullanım Dışı sayfasından detaylandırabilirsiniz.`);
      setQuickScrap(null);
      await load();
    } catch (e) {
      toast.error(formatApiErrorDetail(e.response?.data?.detail) || "Hızlı hurda kaydı oluşturulamadı");
    } finally {
      setQuickScrapSaving(false);
    }
  };

  const updateColumnFilter = (key, value) => setColumnFilters((current) => ({ ...current, [key]: value }));
  const clearColumnFilters = () => setColumnFilters({ code: "", name: "", category: "", brand: "", supplier: "", location: "", stock: "all" });

  const groupText = (p) => [p.code, p.name, p.category, p.brand, p.quality, p.location, p.supplier_name]
    .join(" ").toLocaleLowerCase("tr-TR");

  const filtered = items.filter((p) => {
    const s = q.toLowerCase().trim();
    // "özel takım" araması ~ tüm özel takımları getir
    const normalized = s.replace(/ı/g, "i").replace(/ö/g, "o").replace(/ü/g, "u").replace(/ç/g, "c").replace(/ş/g, "s").replace(/ğ/g, "g");
    const matchesGeneralSearch = !s || (["ozel", "ozel takim", "özel", "özel takım", "special"].some((k) => normalized.includes(k)) && p.is_special)
      || (p.code || "").toLowerCase().includes(s) || p.name.toLowerCase().includes(s)
      || (p.category || "").toLowerCase().includes(s) || (p.location || "").toLowerCase().includes(s)
      || (p.brand || "").toLowerCase().includes(s) || (p.quality || "").toLowerCase().includes(s)
      || (p.supplier_name || "").toLowerCase().includes(s);
    const includes = (value, filter) => !filter || String(value || "").toLocaleLowerCase("tr-TR").includes(filter.toLocaleLowerCase("tr-TR"));
    const stockMatches = columnFilters.stock === "all"
      || (columnFilters.stock === "critical" && Number(p.current_stock || 0) <= Number(p.min_stock || 0))
      || (columnFilters.stock === "out" && Number(p.current_stock || 0) <= 0)
      || (columnFilters.stock === "available" && Number(p.current_stock || 0) > 0);
    const current = Number(p.current_stock || 0);
    const minimum = Number(p.min_stock || 0);
    const groupMatches = !activeCategory || (p.category || "Diğer").trim() === activeCategory;
    const groupQueryMatches = !groupQuery.trim() || groupText(p).includes(groupQuery.trim().toLocaleLowerCase("tr-TR"));
    const groupStockMatches = groupStock === "all"
      || (groupStock === "critical" && current > 0 && current <= minimum)
      || (groupStock === "out" && current <= 0)
      || (groupStock === "available" && current > 0);
    return matchesGeneralSearch
      && includes(p.code, columnFilters.code)
      && includes(p.name, columnFilters.name)
      && includes(p.category, columnFilters.category)
      && includes(`${p.brand || ""} ${p.quality || ""}`, columnFilters.brand)
      && includes(p.supplier_name, columnFilters.supplier)
      && includes(p.location, columnFilters.location)
      && stockMatches
      && groupMatches
      && groupQueryMatches
      && groupStockMatches;
  });
  const filteredStock = filtered.reduce((sum, p) => sum + Number(p.current_stock || 0), 0);

  const activeGroup = categoryGroups.find((g) => g.name === activeCategory) || null;

  const submit = async (e) => {
    e.preventDefault();
    if (!editId) {
      const duplicate = items.find((p) => productIdentity(p.name) === productIdentity(form.name) && productIdentity(p.brand) === productIdentity(form.brand));
      if (duplicate) {
        toast.error(`Bu ürün adı ve marka zaten kayıtlı: ${duplicate.name}${duplicate.brand ? ` — ${duplicate.brand}` : ""}. Farklı marka için kayda devam edebilirsiniz.`);
        return;
      }
    }
    const { diamond_product_id, ...formPayload } = form;
    const payload = {
      ...formPayload,
      min_stock: parseFloat(form.min_stock) || 0,
      current_stock: parseFloat(form.current_stock) || 0,
      is_special: !!form.is_special,
    };
    // Düzenlemede değişmeyen görselleri göndermeyiz: büyük görselli ürünlerde istek boyutu şişmesin.
    if (editId) {
      ["image_url", "image_url_2", "diamond_image_url"].forEach((key) => {
        if ((payload[key] || "") === (editImages[key] || "")) delete payload[key];
      });
    }
    try {
      if (editId) await api.put(`/products/${editId}`, payload);
      else await api.post("/products", payload);
      toast.success(editId ? "Ürün güncellendi" : "Ürün eklendi");
      setShowForm(false); setEditId(null); setForm(emptyForm); setEditImages({}); load();
    } catch (e) {
      if (e.response?.status === 413) {
        toast.error("Görsel çok büyük olduğu için kayıt gönderilemedi. Görseli küçültüp tekrar deneyin.");
      } else {
        toast.error(formatApiErrorDetail(e.response?.data?.detail) || "Kayıt sırasında bir hata oluştu");
      }
    }
  };

  const edit = (p) => {
    setForm({ ...emptyForm, ...p });
    setDiamondSearch("");
    setEditId(p.id);
    setShowForm(true);
    setEditImages({ image_url: p.image_url || "", image_url_2: p.image_url_2 || "", diamond_image_url: p.diamond_image_url || "" });
    requestAnimationFrame(() => document.getElementById(`product-row-${p.id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }));
    // Liste küçük önizleme döndürür; düzenleme ekranında ürünün gerçek görselleri yüklenir.
    api.get(`/products/${p.id}/images`).then(({ data }) => {
      setForm((prev) => (prev && prev.id === p.id ? { ...prev, ...data } : prev));
      setEditImages({ image_url: data.image_url || "", image_url_2: data.image_url_2 || "", diamond_image_url: data.diamond_image_url || "" });
    }).catch(() => {});
  };
  const del = async (p) => {
    if (!window.confirm(`${p.name} silinsin mi?`)) return;
    try { await api.delete(`/products/${p.id}`); toast.success("Silindi"); load(); }
    catch (e) { toast.error(e.response?.data?.detail || "Hata"); }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between flex-wrap gap-4">
        <div>
          <div className="text-xs text-blue-400 uppercase tracking-[0.2em] font-semibold mb-2">Katalog</div>
          <h1 className="font-display text-4xl font-black">Ürünler</h1>
          <p className="text-slate-400 text-sm mt-1">{items.length} ürün</p>
        </div>
        <div className="products-toolbar flex w-full lg:w-auto lg:max-w-[760px] gap-2 flex-wrap justify-end">
          {isAdmin && (
            <>
              <button onClick={() => openNewProduct(false)} data-testid="product-add-btn"
                className="products-toolbar-btn h-12 lg:h-14 px-3 lg:px-5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold flex items-center gap-2 active:scale-95 shadow-lg shadow-blue-900/30">
                <Plus className="w-5 h-5" /> Yeni Ürün
              </button>
              <button onClick={() => setShowImport(true)} data-testid="product-import-btn"
                className="products-toolbar-btn h-12 lg:h-14 px-3 lg:px-5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 font-semibold flex items-center gap-2 active:scale-95">
                <FileSpreadsheet className="w-5 h-5" /> Excel'den İçe Aktar
              </button>
              <button onClick={downloadImportTemplate} data-testid="product-import-template-btn"
                className="products-toolbar-btn h-12 lg:h-14 px-3 lg:px-5 rounded-lg bg-slate-800/70 hover:bg-slate-700 border border-slate-700 text-slate-100 font-semibold flex items-center gap-2 active:scale-95">
                <FileSpreadsheet className="w-5 h-5" /> Örnek İçe Aktar Şablonu
              </button>
        </>
      )}
      <button onClick={() => exportExcel(true)} disabled={exportingExcel} data-testid="product-export-image-btn"
        className="products-toolbar-btn h-12 lg:h-14 px-3 lg:px-5 rounded-lg bg-emerald-700 hover:bg-emerald-600 border border-emerald-600 text-white font-semibold flex items-center gap-2 active:scale-95 shadow-lg shadow-emerald-900/20 disabled:opacity-50 disabled:cursor-wait">
        <FileSpreadsheet className="w-5 h-5" /> {exportingExcel ? "Excel hazırlanıyor..." : "Resimli Excel"}
      </button>
      <button onClick={() => exportExcel(false)} disabled={exportingExcel} data-testid="product-export-plain-btn"
        className="products-toolbar-btn h-12 lg:h-14 px-3 lg:px-5 rounded-lg bg-slate-700 hover:bg-slate-600 border border-slate-600 text-white font-semibold flex items-center gap-2 active:scale-95 disabled:opacity-50 disabled:cursor-wait">
        <FileSpreadsheet className="w-5 h-5" /> {exportingExcel ? "Excel hazırlanıyor..." : "Resimsiz Excel"}
      </button>
    </div>
  </div>


      <div className="relative">
        <Search className="w-5 h-5 text-slate-500 absolute left-4 top-1/2 -translate-y-1/2" />
        <input value={q} onChange={(e) => setQ(e.target.value)} data-testid="product-search"
          placeholder="Kod, isim, kategori, konum, marka, kalite ara... (tüm gruplarda arar)"
          className="w-full h-14 bg-slate-950 border border-slate-700 rounded-lg pl-12 pr-4 focus:ring-2 focus:ring-blue-500 outline-none" />
      </div>

      {/* Stok özeti */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        {[
          { label: "Toplam ürün", value: stockTotals.total, Icon: Boxes, tone: "text-blue-300", box: "bg-blue-500/10 border-blue-500/30" },
          { label: "Toplam stok", value: fmtQty(stockTotals.stock), suffix: "adet", Icon: Layers, tone: "text-indigo-700", box: "bg-indigo-500/10 border-indigo-500/30", testid: "products-total-stock" },
          { label: "Stokta", value: stockTotals.ok, Icon: PackageCheck, tone: "text-emerald-300", box: "bg-emerald-500/10 border-emerald-500/30" },
          { label: "Kritik", value: stockTotals.critical, Icon: AlertTriangle, tone: "text-amber-300", box: "bg-amber-500/10 border-amber-500/30" },
          { label: "Stoğu biten", value: stockTotals.out, Icon: X, tone: "text-rose-300", box: "bg-rose-500/10 border-rose-500/30" },
        ].map((k) => (
          <div key={k.label} data-testid={k.testid} className="rounded-2xl border border-slate-700 bg-slate-800/60 px-4 py-3 flex items-center gap-3">
            <div className={`w-10 h-10 rounded-xl border ${k.box} flex items-center justify-center shrink-0`}>
              <k.Icon className={`w-5 h-5 ${k.tone}`} />
            </div>
            <div className="min-w-0">
              <div className="text-[10px] uppercase tracking-[0.14em] text-slate-500 font-bold">{k.label}</div>
              <div className={`text-2xl font-black font-mono-tab ${k.tone}`}>{k.value}{k.suffix && <span className="ml-1 text-[11px] font-bold text-slate-500">{k.suffix}</span>}</div>
            </div>
          </div>
        ))}
      </div>

      {/* Kategori grupları */}
      <div data-testid="product-category-groups" className="bg-slate-800/60 border border-slate-700 rounded-2xl p-4 md:p-5">
        <input ref={catImageInputRef} type="file" accept="image/*" className="hidden" onChange={handleCategoryImageFile} data-testid="category-image-input" />
        <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
          <div className="text-xs font-black uppercase tracking-[0.18em] text-slate-400">Kategori grupları</div>
          <div className="text-xs text-slate-500">Bir gruba dokunun — yalnız o kategorinin stoğu listelenir</div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6 gap-2.5">
          <button type="button" onClick={() => { setActiveCategory(""); setGroupQuery(""); setGroupStock("all"); }}
            data-testid="product-group-all"
            className={`relative text-left rounded-xl border px-3 py-2.5 transition-all ${
              !activeCategory
                ? "border-blue-400 bg-gradient-to-b from-blue-600/25 to-blue-900/10 shadow-lg shadow-blue-900/30"
                : "border-slate-700 bg-slate-900/50 hover:border-slate-500"
            }`}>
            <div className="flex items-center gap-2">
              <div className="w-8 h-8 rounded-lg bg-slate-700/60 text-slate-200 flex items-center justify-center shrink-0"><Boxes className="w-4 h-4" /></div>
              <div className="text-[12px] font-semibold leading-tight">Tümü</div>
            </div>
            <div className="mt-2 flex items-baseline gap-1.5 flex-wrap leading-none">
              <span className="text-xl font-black font-mono-tab">{stockTotals.total}</span>
              <span className="text-[10px] font-bold text-slate-500">ürün</span>
              <span data-testid="product-group-stock-all" title="Bu gruptaki ürünlerin toplam stok adedi" className="ml-auto rounded-md border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-black font-mono-tab text-indigo-700 whitespace-nowrap">{fmtQty(stockTotals.stock)} adet</span>
            </div>
            <div className="mt-2 flex h-1 overflow-hidden rounded-full bg-slate-700">
              <span className="bg-emerald-400" style={{ width: `${stockTotals.total ? (stockTotals.ok / stockTotals.total) * 100 : 0}%` }} />
              <span className="bg-amber-400" style={{ width: `${stockTotals.total ? (stockTotals.critical / stockTotals.total) * 100 : 0}%` }} />
              <span className="bg-rose-400" style={{ width: `${stockTotals.total ? (stockTotals.out / stockTotals.total) * 100 : 0}%` }} />
            </div>
          </button>
          {categoryGroups.map((g, index) => {
            const tone = CAT_TONES[index % CAT_TONES.length];
            const Icon = tone.Icon;
            const on = activeCategory === g.name;
            const image = catImages[g.name];
            return (
              <div key={g.name}
                className={`relative rounded-xl border transition-all ${on
                  ? "border-blue-400 bg-gradient-to-b from-blue-600/30 to-blue-900/10 shadow-lg shadow-blue-900/30"
                  : "border-slate-700 bg-slate-900/50 hover:border-slate-500"}`}>
                <button type="button"
                  onClick={() => { setActiveCategory(on ? "" : g.name); setGroupQuery(""); setGroupStock("all"); }}
                  data-testid={`product-group-${g.name}`}
                  className="w-full text-left rounded-xl px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    <div className={`w-9 h-9 rounded-lg overflow-hidden flex items-center justify-center shrink-0 border ${image ? "border-slate-200 bg-slate-100" : `border-transparent ${tone.box}`}`}>
                      {image
                        ? <img src={image} alt={g.name} loading="lazy" className="w-full h-full object-cover" />
                        : <Icon className="w-4 h-4" />}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="text-[11.5px] font-semibold leading-[1.15] pr-9" title={g.name}>{g.name}</div>
                      {on && (
                        <div className="mt-0.5 flex items-center gap-1 text-[10px] font-bold text-blue-700">
                          <Check className="w-3 h-3" /> Seçili
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="mt-2 flex items-baseline gap-1.5 flex-wrap leading-none">
                    <span className="text-xl font-black font-mono-tab">{g.total}</span>
                    <span className="text-[10px] font-bold text-slate-500">ürün</span>
                    <span data-testid={`product-group-stock-${g.name}`} title="Bu gruptaki ürünlerin toplam stok adedi" className="ml-auto rounded-md border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-black font-mono-tab text-indigo-700 whitespace-nowrap">{fmtQty(g.stock)} adet</span>
                  </div>
                  <div className="mt-2 flex h-1 overflow-hidden rounded-full bg-slate-700">
                    <span className="bg-emerald-400" style={{ width: `${g.total ? (g.ok / g.total) * 100 : 0}%` }} />
                    <span className="bg-amber-400" style={{ width: `${g.total ? (g.critical / g.total) * 100 : 0}%` }} />
                    <span className="bg-rose-400" style={{ width: `${g.total ? (g.out / g.total) * 100 : 0}%` }} />
                  </div>
                </button>
                {isAdmin && (
                  <div className="absolute right-1.5 top-1.5 flex items-center gap-0.5">
                    <button type="button" onClick={() => pickCategoryImage(g.name)}
                      title={image ? "Görseli değiştir" : "Kategori görseli ekle"}
                      aria-label={`${g.name} kategori görseli ekle`}
                      data-testid={`product-group-image-${g.name}`}
                      className="w-5 h-5 rounded-md bg-white/95 border border-slate-300 text-slate-500 hover:text-blue-700 hover:border-blue-400 flex items-center justify-center shadow-sm">
                      <Camera className="w-3 h-3" />
                    </button>
                    {image && (
                      <button type="button" onClick={() => removeCategoryImage(g.name)}
                        title="Görseli kaldır" aria-label={`${g.name} kategori görselini kaldır`}
                        className="w-5 h-5 rounded-md bg-white/95 border border-slate-300 text-slate-400 hover:text-rose-600 hover:border-rose-300 flex items-center justify-center shadow-sm">
                        <X className="w-2.5 h-2.5" />
                      </button>
                    )}
                  </div>
                )}
                {imageBusy === g.name && (
                  <div className="absolute inset-0 rounded-xl bg-white/70 flex items-center justify-center">
                    <Loader2 className="w-5 h-5 animate-spin text-blue-600" />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Seçili grup başlığı + grup içi arama */}
      {activeCategory && (
        <div ref={groupPanelRef} data-testid="product-group-panel" className="scroll-mt-4 bg-slate-800/60 border border-slate-700 rounded-2xl px-4 py-3 flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 min-w-0">
            {catImages[activeCategory] && (
              <img src={catImages[activeCategory]} alt={activeCategory}
                className="w-9 h-9 rounded-lg object-cover border border-slate-200 shrink-0" />
            )}
            <span className="font-display text-lg font-bold truncate">{activeCategory}</span>
            <span className="text-[11px] font-bold text-blue-700 bg-blue-500/10 border border-blue-500/40 rounded-full px-2.5 py-0.5 whitespace-nowrap">
              {filtered.length} / {activeGroup?.total ?? 0} ürün
            </span>
            <span data-testid="product-group-total-stock" title="Listelenen ürünlerin toplam stok adedi"
              className="text-[11px] font-black font-mono-tab text-indigo-700 bg-indigo-500/10 border border-indigo-500/40 rounded-full px-2.5 py-0.5 whitespace-nowrap">
              {fmtQty(filteredStock)} adet stok
            </span>
          </div>
          <div className="relative flex-1 min-w-[220px] max-w-[420px]">
            <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={groupQuery} onChange={(e) => setGroupQuery(e.target.value)} data-testid="product-group-search"
              placeholder="Bu grupta ara: kod, isim, marka, kalite, konum..."
              className="w-full h-10 bg-slate-950 border border-slate-700 rounded-lg pl-9 pr-3 text-sm outline-none focus:border-blue-500" />
          </div>
          <div className="ml-auto flex gap-1 p-1 rounded-lg bg-slate-950 border border-slate-700">
            {[["all", "Tümü"], ["available", "Stokta"], ["critical", "Kritik"], ["out", "Stok yok"]].map(([key, label]) => (
              <button key={key} type="button" onClick={() => setGroupStock(key)}
                data-testid={`product-group-stock-${key}`}
                className={`h-8 px-3 rounded-md text-xs font-bold transition-colors ${groupStock === key ? "bg-blue-600 text-white shadow-sm" : "text-slate-500 hover:text-blue-700 hover:bg-blue-500/10"}`}>{label}</button>
            ))}
          </div>
          <button type="button" onClick={() => { setActiveCategory(""); setGroupQuery(""); setGroupStock("all"); }}
            className="h-9 px-3 rounded-lg bg-slate-700 hover:bg-slate-600 text-xs font-bold flex items-center gap-1">
            <X className="w-4 h-4" /> Kapat
          </button>
          {isAdmin && (activeGroup?.total ?? 0) === 0 && (
            <button type="button" onClick={() => removeCategory(activeCategory)} data-testid="product-group-remove"
              title="Bu boş kategoriyi listeden kaldır"
              className="h-9 px-3 rounded-lg bg-rose-600/20 hover:bg-rose-600/40 text-rose-300 border border-rose-600/40 text-xs font-bold flex items-center gap-1">
              <Trash2 className="w-4 h-4" /> Kategoriyi sil
            </button>
          )}
          {activeGroup && activeGroup.total === 0 && (
            <div className="w-full text-xs text-slate-400 border-t border-slate-700/60 pt-2">
              Bu kategoride henüz ürün yok. <span className="text-slate-200 font-semibold">Yeni Ürün</span> formunda bu kategori hazır seçili gelir; ilk ürünü kaydedince kart sayacı güncellenir.
            </div>
          )}
        </div>
      )}

      {showForm && !editId && (
        <div className="bg-emerald-950/30 border border-emerald-700/50 rounded-2xl p-6 space-y-4">
          <div><div className="text-xs text-emerald-300 uppercase tracking-wider font-semibold">Mevcut stok kartına ekle</div><p className="text-sm text-slate-400 mt-1">Ürün zaten kayıtlıysa yeni kart oluşturma; ürünü seçip yalnızca eklenecek adedi gir.</p></div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="flex gap-2 md:col-span-1"><input value={stockAdd.query} onChange={(e) => setStockAdd({ ...stockAdd, query: e.target.value, productId: "" })} placeholder="Kod, ürün adı, marka veya kalite ara..." className="h-12 min-w-0 flex-1 bg-slate-950 border border-slate-700 rounded-lg px-3" /><QrScannerButton onScan={handleProductScan} label="Tara" testid="product-stock-qr" /></div>
            <select value={stockAdd.productId} onChange={(e) => setStockAdd({ ...stockAdd, productId: e.target.value })} className="h-12 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">Stoktaki ürünü seçin</option>{existingMatches.map((p) => <option key={p.id} value={p.id}>{p.code} — {p.name} | Marka: {p.brand || "Marka yok"} | Kalite: {p.quality || "-"} | Mevcut: {p.current_stock}</option>)}</select>
            <input type="number" min="1" step="1" value={stockAdd.quantity} onChange={(e) => setStockAdd({ ...stockAdd, quantity: intOnly(e.target.value) })} placeholder="Eklenecek adet" className="h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div className="flex gap-3"><button type="button" onClick={addExistingStock} className="h-11 px-5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold">Adedi Stoka Ekle</button><span className="text-xs text-slate-500 self-center">Ürün bulunamazsa aşağıdaki yeni stok kartı formunu kullan.</span></div>
        </div>
      )}

      {showForm && !editId && (
        <FormShell modal={formModal} title="Yeni Ürün" onClose={() => { setShowForm(false); setFormModal(false); setEditId(null); }}>
        <form id="product-new-form" onSubmit={submit} data-testid="product-form" className="bg-slate-800/60 border border-slate-700 rounded-2xl p-6 grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="md:col-span-3 bg-blue-950/30 border border-blue-800/40 rounded-lg p-3 flex items-center gap-2 text-xs">
            <Wand2 className="w-4 h-4 text-blue-400" />
            <span className="text-slate-300">Kod boş bırakılırsa otomatik atanır: <span className="font-mono-tab font-bold text-blue-300">YZK00001</span> formatında.</span>
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Kod (opsiyonel)</label>
            <input value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} data-testid="pf-code" placeholder="Otomatik"
              className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 font-mono-tab" />
          </div>
          <div className="md:col-span-2">
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Ad</label>
            <div className="flex gap-2"><input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="pf-name" placeholder="Yeni ürün adı yazın veya mevcut adı kontrol edin" className="flex-1 h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" /><QrScannerButton onScan={handleProductScan} label="Kod Tara" testid="product-form-qr" /></div>
            {nameMatches.length > 0 && !editId && <div className="mt-2 rounded-lg border border-amber-500/50 bg-amber-500/10 p-3"><div className="text-xs font-bold text-amber-200 mb-2">Bu ürün adı ve marka ile mevcut stok kartı bulundu. Yeni kart açmak yerine buradan seçip stok artırın:</div>{nameMatches.map((p) => <button type="button" key={p.id} onClick={() => selectExistingForStock(p)} className="w-full text-left rounded-md border border-amber-400/40 bg-slate-900/70 hover:bg-amber-500/20 px-3 py-2 text-sm text-white"><span className="font-bold">{p.code} — {p.name}</span><span className="ml-2 text-cyan-300 font-bold">Marka: {p.brand || "Marka yok"}</span><span className="ml-2 text-emerald-300">Mevcut: {p.current_stock} {p.unit}</span></button>)}</div>}
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Kategori</label>
            {!showNewCat ? (
              <div className="flex gap-2">
                <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} data-testid="pf-category" className="flex-1 h-12 bg-slate-950 border border-slate-700 rounded-lg px-3">
                  {allCats.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
                <button type="button" onClick={() => setShowNewCat(true)} data-testid="pf-add-cat" title="Yeni kategori"
                  className="h-12 px-3 rounded-lg bg-blue-600/20 hover:bg-blue-600/40 text-blue-300 border border-blue-600/50 text-xl font-bold">+</button>
              </div>
            ) : (
              <div className="flex gap-2">
                <input autoFocus value={newCat} onChange={(e) => setNewCat(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addCategory(); } }}
                  placeholder="Yeni kategori adı" className="flex-1 h-12 bg-slate-950 border border-blue-500 rounded-lg px-3" />
                <button type="button" onClick={addCategory} className="h-12 px-4 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-semibold">Ekle</button>
                <button type="button" onClick={() => { setShowNewCat(false); setNewCat(""); }} className="h-12 px-3 rounded-lg bg-slate-700">İptal</button>
              </div>
            )}
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Birim</label>
            <input value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Marka</label>
            <input value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} data-testid="pf-brand" placeholder="Sandvik, Bosch..."
              className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Tedarikçi</label>
            <input list="product-suppliers" value={form.supplier_name || ""} onChange={(e) => { const supplier_name = e.target.value; const supplier = suppliers.find((s) => s.name.toLocaleLowerCase("tr-TR") === supplier_name.toLocaleLowerCase("tr-TR")); setForm({ ...form, supplier_name, supplier_id: supplier?.id || "" }); }} data-testid="pf-supplier" placeholder="Tedarikçi adı ara ve seç..." className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
            <datalist id="product-suppliers">{suppliers.map((s) => <option key={s.id} value={s.name}>{s.contact_person || ""}</option>)}</datalist>
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Kalite</label>
            <input value={form.quality} onChange={(e) => setForm({ ...form, quality: e.target.value })} data-testid="pf-quality" placeholder="TiN, HSS, K10..."
              className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Konum</label>
            <input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} data-testid="pf-location" placeholder="Raf A-1, Dolap 3..."
              className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Kesme Hızı</label>
            <input value={form.cutting_speed || ""} onChange={(e) => setForm({ ...form, cutting_speed: e.target.value })} data-testid="pf-cutting-speed" placeholder="Vc (örn. 120 m/dk)" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Devir</label>
            <input value={form.spindle_speed || ""} onChange={(e) => setForm({ ...form, spindle_speed: e.target.value })} data-testid="pf-spindle-speed" placeholder="dev/dk (örn. 3500)" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">İlerleme</label>
            <input value={form.feed_rate || ""} onChange={(e) => setForm({ ...form, feed_rate: e.target.value })} data-testid="pf-feed-rate" placeholder="mm/dk (örn. 450)" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Minimum Stok</label>
            <input type="number" step="1" value={form.min_stock} onChange={(e) => setForm({ ...form, min_stock: intOnly(e.target.value) })} data-testid="pf-min" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 font-mono-tab" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Mevcut Stok</label>
            <input type="number" step="1" value={form.current_stock} onChange={(e) => setForm({ ...form, current_stock: intOnly(e.target.value) })} data-testid="pf-current" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 font-mono-tab" />
          </div>
          <div className="md:col-span-3"><ImageUpload value={form.image_url} onChange={(image_url) => setForm({ ...form, image_url })} label="Ürün görseli 1" /></div><div className="md:col-span-3"><ImageUpload value={form.image_url_2} onChange={(image_url_2) => setForm({ ...form, image_url_2 })} label="Ürün görseli 2" /></div>
                <div className="md:col-span-3 rounded-xl border border-amber-700/50 bg-amber-950/20 p-4 space-y-3"><div className="text-xs font-black uppercase tracking-wider text-amber-300">Kullanılan kesici elmas</div><div className="grid grid-cols-1 md:grid-cols-2 gap-3"><div className="space-y-2"><input value={diamondSearch} onChange={(e) => setDiamondSearch(e.target.value)} placeholder="Stoktaki üründe isim, kod veya marka ara..." className="w-full h-12 bg-slate-950 border border-amber-700/60 rounded-lg px-3" /><select value={form.diamond_product_id || ""} onChange={(e) => { const product = items.find((item) => item.id === e.target.value); setForm({ ...form, diamond_product_id: e.target.value, used_diamond_code: product?.code || form.used_diamond_code }); }} className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">Stoktaki üründen seç (isteğe bağlı)</option>{diamondMatches.map((item) => <option key={item.id} value={item.id}>{item.code || "Kodsuz"} — {item.name}{item.brand ? ` | ${item.brand}` : ""}</option>)}</select><div className="text-xs text-slate-500">Yazdıkça stok listesi filtrelenir.</div></div><input value={form.used_diamond_code || ""} onChange={(e) => setForm({ ...form, used_diamond_code: e.target.value, diamond_product_id: "" })} placeholder="Biliyorsanız elmas kodunu yazın; yoksa boş bırakın" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" /></div><div className="text-xs text-slate-500">Stoktan seçim kodu otomatik doldurur; listede yoksa kodu elle yazabilirsiniz.</div><ImageUpload value={form.diamond_image_url} onChange={(diamond_image_url) => setForm({ ...form, diamond_image_url })} label="Kullanılan kesici elmas resmi (isteğe bağlı)" /></div>
          <div className="md:col-span-3">
            <label className="flex items-center gap-3 p-3 rounded-lg border border-slate-700 bg-slate-950 hover:border-blue-500/50 cursor-pointer select-none">
              <input type="checkbox" checked={!!form.is_special}
                onChange={(e) => setForm({ ...form, is_special: e.target.checked })}
                data-testid="pf-special"
                className="w-5 h-5 accent-blue-600" />
              <span className="text-sm">
                <span className="font-semibold text-blue-300">Özel Takım</span>
                <span className="text-slate-500 ml-2 text-xs">— Bu ürün özel takım olarak işaretlenir. "özel takım" araması yapıldığında tüm işaretli ürünler listelenir.</span>
              </span>
            </label>
          </div>
          <div className="md:col-span-3 flex gap-3">
            <button type="submit" data-testid="pf-submit" className="h-12 px-6 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold">Kaydet</button>
            <button type="button" onClick={() => { setShowForm(false); setFormModal(false); setEditId(null); }} className="h-12 px-6 rounded-lg bg-slate-700 hover:bg-slate-600 text-white">İptal</button>
          </div>
        </form>
        </FormShell>
      )}

      <div className="min-w-0 bg-slate-800/60 border border-slate-700 rounded-2xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="products-table w-full table-fixed">
            <thead className="bg-slate-900/50">
              <tr className="text-left text-slate-400 uppercase tracking-wider text-xs">
                <th className="px-4 py-3">Kod</th>
                <th className="px-4 py-3">Ad</th>
                <th className="px-4 py-3">Kategori</th>
                <th className="px-4 py-3">Marka / Kalite</th>
                <th className="px-4 py-3">Tedarikçi</th>
                <th className="px-4 py-3">Konum</th>
                <th className="px-4 py-3 text-right">Kesme Hızı</th>
                <th className="px-4 py-3 text-right">Devir</th>
                <th className="px-4 py-3 text-right">İlerleme</th>
                <th className="px-4 py-3 text-right">Stok / Bilemede</th>
                <th className="px-4 py-3 text-right">Min</th>
                <th className="px-4 py-3"></th>
              </tr>
              <tr className="bg-slate-950/80 border-t border-slate-700">
                <th className="px-2 py-2"><input value={columnFilters.code} onChange={(e) => updateColumnFilter("code", e.target.value)} placeholder="Kod filtrele" aria-label="Kod filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-2 text-xs normal-case tracking-normal text-slate-100 placeholder:text-slate-500 outline-none focus:border-blue-400" /></th>
                <th className="px-2 py-2"><input value={columnFilters.name} onChange={(e) => updateColumnFilter("name", e.target.value)} placeholder="Ad filtrele" aria-label="Ad filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-2 text-xs normal-case tracking-normal text-slate-100 placeholder:text-slate-500 outline-none focus:border-blue-400" /></th>
                <th className="px-2 py-2"><select value={columnFilters.category} onChange={(e) => updateColumnFilter("category", e.target.value)} aria-label="Kategori filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-1 text-xs normal-case tracking-normal text-slate-100 outline-none focus:border-blue-400"><option value="">Tüm kategoriler</option>{allCats.map((category) => <option key={category} value={category}>{category}</option>)}</select></th>
                <th className="px-2 py-2"><input value={columnFilters.brand} onChange={(e) => updateColumnFilter("brand", e.target.value)} placeholder="Marka / kalite" aria-label="Marka ve kalite filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-2 text-xs normal-case tracking-normal text-slate-100 placeholder:text-slate-500 outline-none focus:border-blue-400" /></th>
                <th className="px-2 py-2"><select value={columnFilters.supplier} onChange={(e) => updateColumnFilter("supplier", e.target.value)} aria-label="Tedarikçi filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-1 text-xs normal-case tracking-normal text-slate-100 outline-none focus:border-blue-400"><option value="">Tüm tedarikçiler</option>{suppliers.map((supplier) => <option key={supplier.id} value={supplier.name}>{supplier.name}</option>)}</select></th>
                <th className="px-2 py-2"><input value={columnFilters.location} onChange={(e) => updateColumnFilter("location", e.target.value)} placeholder="Konum filtrele" aria-label="Konum filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-2 text-xs normal-case tracking-normal text-slate-100 placeholder:text-slate-500 outline-none focus:border-blue-400" /></th>
                <th className="px-2 py-2"></th>
                <th className="px-2 py-2"></th>
                <th className="px-2 py-2"></th>
                <th className="px-2 py-2"><select value={columnFilters.stock} onChange={(e) => updateColumnFilter("stock", e.target.value)} aria-label="Stok filtresi" className="w-full min-w-0 h-9 rounded-md border border-slate-600 bg-slate-900 px-1 text-xs normal-case tracking-normal text-slate-100 outline-none focus:border-blue-400"><option value="all">Tüm stoklar</option><option value="critical">Kritik stok</option><option value="out">Stokta yok</option><option value="available">Stokta var</option></select></th>
                <th className="px-2 py-2"><button type="button" onClick={clearColumnFilters} className="w-full h-9 rounded-md border border-slate-600 bg-slate-800 px-1 text-[10px] font-black text-slate-200 hover:bg-slate-700" title="Sütun filtrelerini temizle">Temizle</button></th>
                <th className="px-2 py-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-700">
              {filtered.map((p) => {
                const crit = p.current_stock <= p.min_stock;
                return (
                  <>
                    {showForm && editId === p.id && (
                      <tr key={`product-edit-${p.id}`} data-testid={`product-edit-form-row-${p.code}`}>

                        <td colSpan={12} className="p-3 md:p-5 bg-gradient-to-r from-blue-50 via-cyan-50 to-teal-50 border-y-2 border-cyan-300">
                          <form onSubmit={submit} data-testid={`product-inline-form-${p.code}`} className="rounded-2xl border border-cyan-300 bg-white p-4 md:p-5 shadow-lg grid grid-cols-1 md:grid-cols-4 gap-3">
                            <div className="md:col-span-4 flex items-center justify-between gap-3 border-b border-cyan-100 pb-3">
                              <div><div className="text-xs font-black uppercase tracking-widest text-cyan-700">Satır içi ürün düzeltme</div><div className="font-bold text-slate-900">{p.code} — {p.name}</div></div>
                              <button type="button" onClick={() => { setShowForm(false); setEditId(null); }} className="h-9 px-3 rounded-lg bg-slate-200 hover:bg-slate-300 text-slate-800 font-bold text-xs">Kapat</button>
                            </div>
                            <label className="text-xs font-bold text-slate-700">Kod<input value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="md:col-span-2 text-xs font-bold text-slate-700">Ad<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Kategori<select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3">{allCats.map((c) => <option key={c} value={c}>{c}</option>)}</select></label>
                            <label className="text-xs font-bold text-slate-700">Birim<input value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Marka<input value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Tedarikçi<input list="product-inline-suppliers" value={form.supplier_name || ""} onChange={(e) => { const supplier_name = e.target.value; const supplier = suppliers.find((s) => s.name.toLocaleLowerCase("tr-TR") === supplier_name.toLocaleLowerCase("tr-TR")); setForm({ ...form, supplier_name, supplier_id: supplier?.id || "" }); }} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /><datalist id="product-inline-suppliers">{suppliers.map((s) => <option key={s.id} value={s.name} />)}</datalist></label>
                            <label className="text-xs font-bold text-slate-700">Kalite<input value={form.quality} onChange={(e) => setForm({ ...form, quality: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Konum<input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Kesme Hızı<input value={form.cutting_speed || ""} onChange={(e) => setForm({ ...form, cutting_speed: e.target.value })} placeholder="örn. 50 m/dk" className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Devir<input value={form.spindle_speed || ""} onChange={(e) => setForm({ ...form, spindle_speed: e.target.value })} placeholder="örn. 3537 dev/dk" className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">İlerleme<input value={form.feed_rate || ""} onChange={(e) => setForm({ ...form, feed_rate: e.target.value })} placeholder="örn. 212 mm/dk" className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Minimum stok<input type="number" step="1" value={form.min_stock} onChange={(e) => setForm({ ...form, min_stock: intOnly(e.target.value) })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Mevcut stok<input type="number" step="1" value={form.current_stock} onChange={(e) => setForm({ ...form, current_stock: intOnly(e.target.value) })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <div className="md:col-span-4"><ImageUpload value={form.image_url} onChange={(image_url) => setForm({ ...form, image_url })} label="Ürün görseli 1" /></div><div className="md:col-span-4"><ImageUpload value={form.image_url_2} onChange={(image_url_2) => setForm({ ...form, image_url_2 })} label="Ürün görseli 2" /></div>
                            <div className="md:col-span-4 rounded-xl border border-amber-200 bg-amber-50 p-3 space-y-2"><div className="text-xs font-black uppercase tracking-wider text-amber-800">Kullanılan kesici elmas</div><div className="grid grid-cols-1 md:grid-cols-2 gap-2"><div className="space-y-2"><input value={diamondSearch} onChange={(e) => setDiamondSearch(e.target.value)} placeholder="Stoktaki üründe isim, kod veya marka ara..." className="w-full h-10 rounded-lg border border-amber-300 px-3" /><select value={form.diamond_product_id || ""} onChange={(e) => { const product = items.find((item) => item.id === e.target.value); setForm({ ...form, diamond_product_id: e.target.value, used_diamond_code: product?.code || form.used_diamond_code }); }} className="w-full h-10 rounded-lg border border-slate-300 px-3"><option value="">Stoktaki üründen seç (isteğe bağlı)</option>{diamondMatches.map((item) => <option key={item.id} value={item.id}>{item.code || "Kodsuz"} — {item.name}{item.brand ? ` | ${item.brand}` : ""}</option>)}</select></div><input value={form.used_diamond_code || ""} onChange={(e) => setForm({ ...form, used_diamond_code: e.target.value, diamond_product_id: "" })} placeholder="Elmas kodu (isteğe bağlı)" className="w-full h-10 rounded-lg border border-slate-300 px-3" /></div><ImageUpload value={form.diamond_image_url} onChange={(diamond_image_url) => setForm({ ...form, diamond_image_url })} label="Kullanılan kesici elmas resmi (isteğe bağlı)" /></div>
                            <label className="md:col-span-3 flex items-center gap-2 text-sm font-bold text-slate-800"><input type="checkbox" checked={!!form.is_special} onChange={(e) => setForm({ ...form, is_special: e.target.checked })} className="w-5 h-5 accent-blue-600" /> Özel takım</label>
                            <div className="flex justify-end gap-2"><button type="submit" className="h-10 px-4 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 text-white font-black">Kaydet</button></div>
                          </form>
                        </td>
                      </tr>
                    )}
                    {movementProduct?.id === p.id && <tr key={`product-movements-${p.id}`} data-testid={`product-movements-row-${p.code}`}><td colSpan={12} className="p-3 md:p-5 bg-indigo-50 border-y-2 border-indigo-200"><div className="rounded-2xl border border-indigo-200 bg-white p-4 shadow-sm"><div className="flex flex-wrap items-center justify-between gap-3"><div><div className="text-xs font-black uppercase tracking-widest text-indigo-700">Ürün Hareketleri</div><div className="font-black text-slate-900">{p.code} — {p.name}</div><div className="text-xs font-semibold text-slate-600">Marka: {p.brand || "-"} · Mevcut stok: {p.current_stock ?? 0} {p.unit || "adet"}</div></div><button type="button" onClick={() => { setMovementProduct(null); setMovementRows([]); }} className="h-9 px-3 rounded-lg bg-slate-200 hover:bg-slate-300 text-slate-800 font-bold text-xs">Kapat</button></div><div className="mt-4 flex flex-wrap items-end gap-2"><label className="text-xs font-bold text-slate-700">Başlangıç<input type="date" value={movementFilters.date_from} max={movementFilters.date_to} onChange={(e) => setMovementFilters({ ...movementFilters, date_from: e.target.value })} className="mt-1 block h-10 rounded-lg border border-slate-300 px-3 text-slate-900" /></label><label className="text-xs font-bold text-slate-700">Bitiş<input type="date" value={movementFilters.date_to} min={movementFilters.date_from} onChange={(e) => setMovementFilters({ ...movementFilters, date_to: e.target.value })} className="mt-1 block h-10 rounded-lg border border-slate-300 px-3 text-slate-900" /></label><button type="button" onClick={() => loadProductMovements(p)} className="h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-bold">Filtrele</button><span className="text-xs font-bold text-slate-500">En fazla 1 yıllık aralık</span></div>{movementLoading ? <div className="py-6 text-center font-bold text-slate-600">Hareketler yükleniyor...</div> : <div className="mt-4 overflow-x-auto"><table className="w-full text-sm"><thead className="bg-indigo-50"><tr><th className="p-2 text-left">Tarih</th><th className="p-2 text-left">İşlem</th><th className="p-2 text-right">Miktar</th><th className="p-2 text-left">Personel</th><th className="p-2 text-left">Tezgâh</th><th className="p-2 text-left">Açıklama</th></tr></thead><tbody>{movementRows.length ? movementRows.map((m) => <tr key={m.id || `${m.created_at}-${m.quantity}`} className="border-t border-slate-200"><td className="p-2 font-semibold text-slate-800">{dateOnly(m.transaction_date || m.created_at)}</td><td className="p-2 font-bold text-slate-900">{m.type === "in" ? "Stok Girişi" : m.type === "out" ? "Stok Çıkışı" : m.type || "-"}</td><td className="p-2 text-right font-black text-slate-900">{m.quantity ?? 0} {p.unit || "adet"}</td><td className="p-2 text-slate-800">{m.personnel_name || "-"}</td><td className="p-2 text-slate-800">{m.machine_name || m.machine_code || "-"}</td><td className="p-2 text-slate-700">{m.delivery_status === "full" ? "Sipariş tam teslim alındı" : m.delivery_status === "partial" ? "Sipariş kısmi teslimat" : (m.note || m.production_product || m.purpose || m.reason || "-")}</td></tr>) : <tr><td colSpan={6} className="p-6 text-center font-bold text-slate-600">Seçilen tarih aralığında hareket bulunamadı.</td></tr>}</tbody></table></div>}</div></td></tr>}
                    <tr key={p.id} id={`product-row-${p.id}`} data-testid={`product-row-${p.code}`} className="h-16 hover:bg-slate-700/40">
                    <td className="px-4 font-mono-tab font-semibold text-slate-300">{p.code}</td>
                    <td className="px-2 font-medium break-words">
                      <div className="flex items-center gap-2 flex-wrap">
                        {crit && <span className="inline-flex items-center rounded-md bg-red-600 px-2 py-1 text-[10px] font-black tracking-wide text-white">KRİTİK STOK UYARI</span>}<span>{p.name}</span><span className="inline-flex items-center gap-1 text-[10px] text-slate-400">Ürün <ImageHover src={p.image_url} alt={`${p.name} ürün görseli`} fullLoader={() => loadFullProductImage(p.id, "image_url")} />{p.image_url_2 && <ImageHover src={p.image_url_2} alt={`${p.name} ürün görseli 2`} fullLoader={() => loadFullProductImage(p.id, "image_url_2")} />}</span>{(p.used_diamond_code || p.diamond_image_url) && <span className="inline-flex items-center gap-1 text-[10px] text-amber-300">Kesici Elmas {p.used_diamond_code && <span className="font-mono-tab">{p.used_diamond_code}</span>}{p.diamond_image_url && <ImageHover src={p.diamond_image_url} alt={`${p.name} kesici elmas görseli`} fullLoader={() => loadFullProductImage(p.id, "diamond_image_url")} />}</span>}
                        {p.is_special && (
                          <span data-testid={`product-special-badge-${p.code}`} className="inline-flex items-center text-[10px] font-bold uppercase tracking-wider text-blue-300 bg-blue-500/10 border border-blue-500/40 rounded px-1.5 py-0.5">
                            Özel Takım
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-2 text-slate-400 text-sm break-words">{p.category}</td>
                    <td className="px-4 text-slate-400 text-sm">
                      {p.brand && <span className="text-slate-300">{p.brand}</span>}
                      {p.brand && p.quality && <span className="text-slate-600 mx-1">·</span>}
                      {p.quality && <span className="text-slate-400">{p.quality}</span>}
                      {!p.brand && !p.quality && <span className="text-slate-600">-</span>}
                    </td>
                    <td className="px-2 text-sm font-semibold text-cyan-800 break-words">{p.supplier_name || <span className="text-slate-500">-</span>}</td>
                    <td className="px-2 text-slate-400 text-sm break-words">{p.location || <span className="text-slate-600">-</span>}</td>
                    <td className="px-2 text-right text-xs font-mono-tab text-cyan-200 whitespace-nowrap">{p.cutting_speed || <span className="text-slate-600">-</span>}</td>
                    <td className="px-2 text-right text-xs font-mono-tab text-cyan-200 whitespace-nowrap">{p.spindle_speed || <span className="text-slate-600">-</span>}</td>
                    <td className="px-2 text-right text-xs font-mono-tab text-cyan-200 whitespace-nowrap">{p.feed_rate || <span className="text-slate-600">-</span>}</td>
                    <td className="px-4 text-right font-mono-tab font-bold"><div>{p.current_stock} {p.unit}</div><div className={Number(p.in_sharpening || 0) > 0 ? "mt-1 inline-block text-amber-800 bg-amber-100 border border-amber-300 px-2 py-1 rounded-md text-xs font-black" : "mt-1 text-slate-400 text-xs font-semibold"}>Bilemede: {p.in_sharpening || 0} {p.unit}</div></td>
                    <td className="px-4 text-right font-mono-tab text-slate-400">{p.min_stock}</td>
                    <td className="products-action-cell px-2">
                      <div className="products-row-actions flex items-center justify-end gap-1 flex-wrap"><button type="button" onClick={() => openProductMovements(p)} data-testid={`product-movements-${p.code}`} className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded-lg bg-indigo-100 hover:bg-indigo-200 text-indigo-900 font-bold text-xs" title="Ürün hareketlerini görüntüle"><History className="w-4 h-4" /> Hareketler</button></div>
                      {isAdmin && <>
                        <div className="products-row-actions flex items-center justify-end gap-1 flex-wrap">
                          <button type="button" onClick={() => setQuickStock({ productId: p.id, direction: "in", quantity: "", note: "" })} data-testid={`product-quick-in-${p.code}`} className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded-lg bg-emerald-100 hover:bg-emerald-200 text-emerald-900 font-bold text-xs" aria-label="Hızlı stok artır" title="Hızlı stok artır"><Plus className="w-4 h-4" />+</button>
                          <button type="button" onClick={() => setQuickStock({ productId: p.id, direction: "out", quantity: "", note: "" })} data-testid={`product-quick-out-${p.code}`} className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded-lg bg-red-100 hover:bg-red-200 text-red-900 font-bold text-xs" aria-label="Hızlı stok eksilt" title="Hızlı stok eksilt"><Minus className="w-4 h-4" />−</button>
                          {Number(p.current_stock || 0) > 0 && <button type="button" onClick={() => openQuickScrap(p)} data-testid={`product-quick-scrap-${p.code}`} className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded-lg bg-orange-100 hover:bg-orange-200 text-orange-900 font-bold text-xs" aria-label="Hızlı hurda kaydı" title="Hızlı hurda / kullanım dışı kaydı"><PackageX className="w-4 h-4" /> Hurda</button>}
                          <button type="button" onClick={() => edit(p)} data-testid={`product-edit-${p.code}`} className="p-2 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-blue-400" title="Ürünü düzelt"><Pencil className="w-4 h-4" /></button>
                          <button type="button" onClick={() => del(p)} data-testid={`product-delete-${p.code}`} className="p-2 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-red-400" title="Ürünü sil"><Trash2 className="w-4 h-4" /></button>
                        </div>
                        {quickStock.productId === p.id && <form onSubmit={(e) => quickAdjust(e, p.id)} className="mt-2 flex items-center justify-end gap-2 flex-wrap">
                          <input autoFocus required type="number" min="1" step="1" value={quickStock.quantity} onChange={(e) => setQuickStock({ ...quickStock, quantity: intOnly(e.target.value) })} placeholder="Miktar" className="w-24 h-9 bg-white border border-slate-300 rounded-lg px-2 text-sm text-slate-900" />
                          <input value={quickStock.note} onChange={(e) => setQuickStock({ ...quickStock, note: e.target.value })} placeholder="Kısa not (ops.)" className="w-36 h-9 bg-white border border-slate-300 rounded-lg px-2 text-sm text-slate-900" />
                          <button type="submit" className={`h-9 px-3 rounded-lg text-white font-bold text-xs ${quickStock.direction === "in" ? "bg-emerald-600 hover:bg-emerald-700" : "bg-red-600 hover:bg-red-700"}`}>{quickStock.direction === "in" ? "Artır" : "Eksilt"}</button>
                          <button type="button" onClick={() => setQuickStock({ productId: "", direction: "in", quantity: "", note: "" })} className="h-9 px-2 rounded-lg bg-slate-200 hover:bg-slate-300 text-slate-800 font-bold text-xs">İptal</button>
                        </form>}
                      </>}
                    </td>
                    </tr>
                  </>
                );
              })}
              {filtered.length === 0 && <tr><td colSpan={12} className="p-8 text-center text-slate-500">Ürün bulunamadı</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
      {showImport && <ProductImport onClose={() => setShowImport(false)} onCommitted={load} />}
      {quickScrap && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4" role="dialog" aria-modal="true" aria-labelledby="quick-scrap-title">
          <form onSubmit={submitQuickScrap} className="w-full max-w-xl rounded-2xl border border-orange-200 bg-white p-5 shadow-2xl">
            <div className="flex items-start justify-between gap-4 border-b border-slate-200 pb-4">
              <div>
                <div className="flex items-center gap-2 text-orange-700 font-black"><PackageX className="w-5 h-5" /><span id="quick-scrap-title">Hızlı hurda / kullanım dışı kaydı</span></div>
                <p className="mt-1 text-sm font-semibold text-slate-600">{quickScrap.product.name}{quickScrap.product.code ? ` · ${quickScrap.product.code}` : ""}</p>
                <p className="mt-1 text-xs text-slate-500">1 adet stoktan düşülecek. Kayıt Hurda/Kullanım Dışı sayfasında detaylandırılabilir.</p>
              </div>
              <button type="button" onClick={() => setQuickScrap(null)} className="rounded-lg p-2 text-slate-500 hover:bg-slate-100" aria-label="Hızlı hurda penceresini kapat"><X className="w-5 h-5" /></button>
            </div>
            <div className="mt-5 grid grid-cols-1 gap-4">
              <label className="text-sm font-bold text-slate-700">Hurda tarihi<input required type="date" value={quickScrap.scrap_date} onChange={(e) => setQuickScrap({ ...quickScrap, scrap_date: e.target.value })} className="mt-1 w-full h-11 rounded-lg border border-slate-300 px-3 text-slate-900" /></label>
              <label className="text-sm font-bold text-slate-700">Hurda nedeni<select required value={quickScrap.scrap_reason} onChange={(e) => setQuickScrap({ ...quickScrap, scrap_reason: e.target.value })} className="mt-1 w-full h-11 rounded-lg border border-slate-300 px-3 text-slate-900"><option value="">-- Neden seçin --</option>{QUICK_SCRAP_REASONS.map((reason) => <option key={reason} value={reason}>{reason}</option>)}</select></label>
              <label className="text-sm font-bold text-slate-700">Kıran kişi<select required disabled={quickScrapLoading} value={quickScrap.operator_personnel_id} onChange={(e) => setQuickScrap({ ...quickScrap, operator_personnel_id: e.target.value })} className="mt-1 w-full h-11 rounded-lg border border-slate-300 px-3 text-slate-900"><option value="">-- Personel seçin --</option>{quickScrapOptions.personnel.map((person) => <option key={person.id} value={person.id}>{`${person.first_name || ""} ${person.last_name || ""}`.trim()}{person.department ? ` — ${person.department}` : ""}</option>)}</select></label>
              <label className="text-sm font-bold text-slate-700">Kırdığı tezgâh no<select required disabled={quickScrapLoading} value={quickScrap.machine_id} onChange={(e) => setQuickScrap({ ...quickScrap, machine_id: e.target.value })} className="mt-1 w-full h-11 rounded-lg border border-slate-300 px-3 text-slate-900"><option value="">-- Tezgâh seçin --</option>{quickScrapOptions.machines.map((machine) => <option key={machine.id} value={machine.id}>{machine.code} — {machine.name}</option>)}</select></label>
              <label className="text-sm font-bold text-slate-700">İşlediği parça no<input required value={quickScrap.part_no} onChange={(e) => setQuickScrap({ ...quickScrap, part_no: e.target.value })} placeholder="Parça numarası" className="mt-1 w-full h-11 rounded-lg border border-slate-300 px-3 text-slate-900" /></label>
            </div>
            <div className="mt-5 flex justify-end gap-2"><button type="button" onClick={() => setQuickScrap(null)} className="h-11 rounded-lg bg-slate-200 px-4 font-bold text-slate-800 hover:bg-slate-300">İptal</button><button type="submit" disabled={quickScrapLoading || quickScrapSaving} className="inline-flex h-11 items-center gap-2 rounded-lg bg-orange-600 px-5 font-black text-white hover:bg-orange-700 disabled:opacity-50"><PackageX className="w-4 h-4" />{quickScrapSaving ? "Kaydediliyor..." : "1 Adet Hurdaya Ayır"}</button></div>
          </form>
        </div>
      )}
      {isAdmin && (
        <FloatingAddButton label="Yeni Ürün" testid="product-fab-add" hint="Sayfanın neresinde olursanız olun yeni ürün formunu açar"
          onClick={() => openNewProduct(true)} />
      )}
    </div>
  );
}
