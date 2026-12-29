import { useEffect, useMemo, useRef, useState } from "react";
import api from "@/lib/api";
import * as XLSX from "xlsx";
import { downloadImageWorkbook, imageExportNotice } from "@/lib/excelExport";
import { toast } from "sonner";
import {
  Plus, Pencil, Trash2, Search, Wrench, ArrowDownToLine, ArrowUpFromLine, PackageX,
  Loader2, X, History, FileSpreadsheet, Download, Camera, Layers
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import ToolHolderImport from "@/components/ToolHolderImport";
import ImageUpload, { ImageHover } from "@/components/ImageUpload";
import FloatingAddButton from "@/components/FloatingAddButton";
import FormShell from "@/components/FormShell";
import { dateTimeTR } from "@/lib/dateFormat";

import { intOnly } from "@/lib/numbers";
const emptyForm = {
  name: "", brand: "", cutting_tool_code_name: "", type: "", length: "", diameter: "",
  min_stock: 0, current_stock: 0, location: "", note: "", image_url: "", used_diamond_code: "", diamond_image_url: "", diamond_product_id: ""
};

const DEFAULT_TYPES = ["BT30", "BT40", "BT50", "HSK-A63", "HSK-A100", "ER Pens Tutucu", "Shrink Fit", "Weldon", "Diğer"];
const QUICK_SCRAP_REASONS = ["Kırıldı", "Ezildi / deforme oldu", "Aşındı", "Ölçü toleransı dışına çıktı", "Yanlış kullanım kaynaklı hasar", "Korozyon / paslanma", "Kayboldu / bulunamıyor", "Diğer"];
const localDate = () => {
  const date = new Date();
  const offset = date.getTimezoneOffset();
  return new Date(date.getTime() - offset * 60000).toISOString().slice(0, 10);
};

// Tip adlarını büyük/küçük harf, fazla boşluk ve "/" çevresi farklarından bağımsız grupla.
const typeKeyOf = (raw) => String(raw || "")
  .toLocaleUpperCase("tr-TR")
  .replace(/\s*\/\s*/g, "/")
  .replace(/\s+/g, " ")
  .trim() || "TİP BELİRTİLMEMİŞ";
const typeLabelOf = (raw) => {
  const text = String(raw || "").replace(/\s+/g, " ").trim();
  return text || "Tip belirtilmemiş";
};

const TURNING_SIZES = ["8x8", "10x10", "12x12", "16x16", "20x20", "25x25", "32x32", "40x40"];
const TURNING_CATALOG = [
  ...TURNING_SIZES.flatMap((size) => [
    { label: `PCLNR/L — dış tornalama — ${size}`, name: `PCLNR ${size} Dış Tornalama Kateri`, type: `CNC Torna / Dış Tornalama / ${size}`, length: "150", diameter: size },
    { label: `PDJNR/L — dış omuz — ${size}`, name: `PDJNR ${size} Dış Omuz Kateri`, type: `CNC Torna / Dış Omuz / ${size}`, length: "150", diameter: size },
  ]),
  { label: "MCLNR/L 2525M12 — ağır dış tornalama", name: "MCLNR 2525M12 Ağır Tornalama Kateri", type: "CNC Torna / Ağır Dış Tornalama", length: "150", diameter: "25x25" },
  { label: "SCLCR/L 1616H09 — pozitif dış tornalama", name: "SCLCR 1616H09 Pozitif Kater", type: "CNC Torna / Pozitif Tornalama", length: "100", diameter: "16x16" },
  { label: "DCLNR/L 2020K12 — dış tornalama", name: "DCLNR 2020K12 Dış Tornalama Kateri", type: "CNC Torna / Dış Tornalama", length: "125", diameter: "20x20" },
  { label: "SDJCR/L 2525M11 — profil/omuz", name: "SDJCR 2525M11 Profil Kateri", type: "CNC Torna / Profil ve Omuz", length: "150", diameter: "25x25" },
  { label: "SVJBR/L 3232P16 — profil/kopya", name: "SVJBR 3232P16 Profil Kateri", type: "CNC Torna / Profil / 32x32", length: "170", diameter: "32x32" },
  { label: "SCLCR 2020K09 — iç/pozitif", name: "SCLCR 2020K09 İç Tornalama Kateri", type: "CNC Torna / İç Tornalama", length: "125", diameter: "20x20" },
  { label: "SCLCR 2525M12 — iç/pozitif", name: "SCLCR 2525M12 İç Tornalama Kateri", type: "CNC Torna / İç Tornalama", length: "150", diameter: "25x25" },
  { label: "A12Q SCLCR09 — çelik boring bar", name: "A12Q SCLCR09 Çelik Boring Bar", type: "CNC Torna / Boring Bar / Çelik", length: "150", diameter: "12" },
  { label: "A16Q SCLCR09 — çelik boring bar", name: "A16Q SCLCR09 Çelik Boring Bar", type: "CNC Torna / Boring Bar / Çelik", length: "180", diameter: "16" },
  { label: "A20R SCLCR12 — çelik boring bar", name: "A20R SCLCR12 Çelik Boring Bar", type: "CNC Torna / Boring Bar / Çelik", length: "220", diameter: "20" },
  { label: "C16Q SCLCR09 — karbür boring bar", name: "C16Q SCLCR09 Karbür Boring Bar", type: "CNC Torna / Boring Bar / Karbür", length: "200", diameter: "16" },
  { label: "SER 2525M16 — dış vida", name: "SER 2525M16 Dış Vida Kateri", type: "CNC Torna / Dış Vida", length: "150", diameter: "25x25" },
  { label: "SEL 3232P16 — sol dış vida", name: "SEL 3232P16 Sol Dış Vida Kateri", type: "CNC Torna / Sol Dış Vida / 32x32", length: "170", diameter: "32x32" },
  { label: "SIR 1616H11 — iç vida", name: "SIR 1616H11 İç Vida Kateri", type: "CNC Torna / İç Vida", length: "125", diameter: "16" },
  { label: "SNR 2020K16 — iç vida", name: "SNR 2020K16 İç Vida Kateri", type: "CNC Torna / İç Vida", length: "150", diameter: "20x20" },
  { label: "MGEHR 1616-1.5 — dış kanal 1.5 mm", name: "MGEHR 1616-1.5 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 1.5 mm", length: "100", diameter: "16x16" },
  { label: "MGEHR 2020-2 — dış kanal 2 mm", name: "MGEHR 2020-2 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 2 mm", length: "125", diameter: "20x20" },
  { label: "MGEHR 2020-3 — dış kanal 3 mm", name: "MGEHR 2020-3 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 3 mm", length: "125", diameter: "20x20" },
  { label: "MGEHR 2525-3 — dış kanal 3 mm", name: "MGEHR 2525-3 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 3 mm", length: "150", diameter: "25x25" },
  { label: "MGEHR 2525-4 — dış kanal 4 mm", name: "MGEHR 2525-4 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 4 mm", length: "150", diameter: "25x25" },
  { label: "MGEHR 3232-4 — dış kanal 4 mm", name: "MGEHR 3232-4 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 4 mm / 32x32", length: "170", diameter: "32x32" },
  { label: "MGEHR 3232-5 — dış kanal 5 mm", name: "MGEHR 3232-5 Dış Kanal Kateri", type: "CNC Torna / Dış Kanal / 5 mm / 32x32", length: "170", diameter: "32x32" },
  { label: "MGEHL 2020-3 — sol dış kanal", name: "MGEHL 2020-3 Sol Dış Kanal Kateri", type: "CNC Torna / Sol Dış Kanal / 3 mm", length: "125", diameter: "20x20" },
  { label: "MGEHL 2525-4 — sol dış kanal", name: "MGEHL 2525-4 Sol Dış Kanal Kateri", type: "CNC Torna / Sol Dış Kanal / 4 mm", length: "150", diameter: "25x25" },
  { label: "MGEHL 3232-4 — sol dış kanal", name: "MGEHL 3232-4 Sol Dış Kanal Kateri", type: "CNC Torna / Sol Dış Kanal / 4 mm / 32x32", length: "170", diameter: "32x32" },
  { label: "MGIVR 2020-3 — dış kanal/kesme", name: "MGIVR 2020-3 Dış Kanal ve Kesme Kateri", type: "CNC Torna / Dış Kanal-Kesme / 3 mm", length: "125", diameter: "20x20" },
  { label: "MGIVL 2525-4 — sol kanal/kesme", name: "MGIVL 2525-4 Sol Kanal ve Kesme Kateri", type: "CNC Torna / Sol Kanal-Kesme / 4 mm", length: "150", diameter: "25x25" },
  { label: "MGMN 2020 — MGMN uçlu kanal", name: "MGMN 2020 Kanal Uçlu Kater", type: "CNC Torna / MGMN / Dış Kanal", length: "125", diameter: "20x20" },
  { label: "MGMN 2525 — MGMN uçlu kanal", name: "MGMN 2525 Kanal Uçlu Kater", type: "CNC Torna / MGMN / Dış Kanal", length: "150", diameter: "25x25" },
  { label: "N123 blade — kesme/kanal", name: "N123 Kesme ve Kanal Blade Tutucusu", type: "CNC Torna / N123 / Kesme-Kanal", length: "100", diameter: "25" },
  { label: "S tipi — iç kanal", name: "S Tipi İç Kanal Kateri", type: "CNC Torna / İç Kanal", length: "125", diameter: "16" },
  { label: "SSHF — iç kanal", name: "SSHF İç Kanal Kateri", type: "CNC Torna / İç Kanal / Hassas", length: "150", diameter: "20" },
  { label: "SSHT — iç vida/kanal", name: "SSHT İç Kanal ve Vida Kateri", type: "CNC Torna / İç Kanal-Vida", length: "150", diameter: "20" },
  { label: "Face grooving — alın kanalı", name: "Face Grooving Alın Kanalı Kateri", type: "CNC Torna / Alın Kanalı", length: "100", diameter: "20x20" },
  { label: "Face grooving — derin alın kanalı", name: "Derin Alın Kanalı Kateri", type: "CNC Torna / Derin Alın Kanalı", length: "125", diameter: "25x25" },
  { label: "MGEHR 2525-3 — genel kanal", name: "MGEHR 2525-3 Genel Kanal Kateri", type: "CNC Torna / Genel Kanal / 3 mm", length: "150", diameter: "25x25" },
  { label: "MGEHR 3232-4 — genel kanal", name: "MGEHR 3232-4 Genel Kanal Kateri", type: "CNC Torna / Genel Kanal / 4 mm / 32x32", length: "170", diameter: "32x32" },
  { label: "MGEHR 2020-2 — kesme", name: "MGEHR 2020-2 Kesme Kateri", type: "CNC Torna / Kesme / 2 mm", length: "125", diameter: "20x20" },
  { label: "MGEHR 2525-3 — kesme", name: "MGEHR 2525-3 Kesme Kateri", type: "CNC Torna / Kesme / 3 mm", length: "150", diameter: "25x25" },
  { label: "MGEHR 3232-4 — kesme", name: "MGEHR 3232-4 Kesme Kateri", type: "CNC Torna / Kesme / 4 mm / 32x32", length: "170", diameter: "32x32" },
  { label: "G tipi modüler — kanal/kesme", name: "G Tipi Modüler Kanal ve Kesme Tutucusu", type: "CNC Torna / Modüler Kanal-Kesme", length: "100", diameter: "25" },
];

const MILLING_CATALOG = [
  ...["BT30", "BT40", "BT50", "CAT40", "CAT50", "HSK-A63", "HSK-A100"].flatMap((interfaceType) => [
    { label: `${interfaceType} ER16 pens aynası`, name: `${interfaceType} ER16 Pens Aynası`, type: `CNC Dik İşleme / ${interfaceType} / ER16`, length: "80", diameter: "35" },
    { label: `${interfaceType} ER25 pens aynası`, name: `${interfaceType} ER25 Pens Aynası`, type: `CNC Dik İşleme / ${interfaceType} / ER25`, length: "100", diameter: "45" },
    { label: `${interfaceType} ER32 pens aynası`, name: `${interfaceType} ER32 Pens Aynası`, type: `CNC Dik İşleme / ${interfaceType} / ER32`, length: "100", diameter: "50" },
  ]),
  { label: "BT40 ER40 pens aynası", name: "BT40 ER40 Pens Aynası", type: "CNC Dik İşleme / BT40 / ER40", length: "110", diameter: "63" },
  { label: "BT40 Weldon Ø16", name: "BT40 Weldon Parmak Freze Tutucusu Ø16", type: "CNC Dik İşleme / BT40 / Weldon", length: "100", diameter: "50" },
  { label: "BT40 Weldon Ø20", name: "BT40 Weldon Parmak Freze Tutucusu Ø20", type: "CNC Dik İşleme / BT40 / Weldon", length: "100", diameter: "50" },
  { label: "BT40 Weldon Ø25", name: "BT40 Weldon Parmak Freze Tutucusu Ø25", type: "CNC Dik İşleme / BT40 / Weldon", length: "110", diameter: "50" },
  { label: "BT40 shrink-fit Ø16", name: "BT40 Shrink-Fit Tutucu Ø16", type: "CNC Dik İşleme / BT40 / Shrink-Fit", length: "100", diameter: "50" },
  { label: "BT40 shrink-fit Ø20", name: "BT40 Shrink-Fit Tutucu Ø20", type: "CNC Dik İşleme / BT40 / Shrink-Fit", length: "100", diameter: "50" },
  { label: "HSK-A63 shrink-fit Ø20", name: "HSK-A63 Shrink-Fit Tutucu Ø20", type: "CNC Dik İşleme / HSK-A63 / Shrink-Fit", length: "100", diameter: "50" },
  { label: "BT40 hidrolik Ø20", name: "BT40 Hidrolik Tutucu Ø20", type: "CNC Dik İşleme / BT40 / Hidrolik", length: "110", diameter: "50" },
  { label: "HSK-A63 hidrolik Ø20", name: "HSK-A63 Hidrolik Tutucu Ø20", type: "CNC Dik İşleme / HSK-A63 / Hidrolik", length: "120", diameter: "50" },
  { label: "BT40 yüzey freze arboru Ø22", name: "BT40 Yüzey Freze Arboru Ø22", type: "CNC Dik İşleme / BT40 / Face Mill", length: "80", diameter: "63" },
  { label: "BT50 yüzey freze arboru Ø27", name: "BT50 Yüzey Freze Arboru Ø27", type: "CNC Dik İşleme / BT50 / Face Mill", length: "100", diameter: "80" },
  { label: "BT40 kılavuz tension/compression", name: "BT40 Tension Compression Kılavuz Tutucusu", type: "CNC Dik İşleme / BT40 / Kılavuz", length: "100", diameter: "50" },
  { label: "BT40 rigid tapping", name: "BT40 Rigid Tapping Tutucusu", type: "CNC Dik İşleme / BT40 / Rigid Tapping", length: "100", diameter: "50" },
  { label: "BT50 boring head adaptörü", name: "BT50 Boring Head Adaptörü", type: "CNC Dik İşleme / BT50 / Boring", length: "150", diameter: "75" },
  { label: "BT40 Morse taper adaptörü", name: "BT40 Morse Taper Adaptörü", type: "CNC Dik İşleme / BT40 / Morse", length: "120", diameter: "50" },
  { label: "BT40 Jacobs taper adaptörü", name: "BT40 Jacobs Taper Adaptörü", type: "CNC Dik İşleme / BT40 / Jacobs", length: "120", diameter: "50" },
  { label: "BT40 slitting saw arboru", name: "BT40 Slitting Saw Arboru", type: "CNC Dik İşleme / BT40 / Slitting Saw", length: "100", diameter: "50" },
  { label: "BT40 modüler adaptör", name: "BT40 Modüler Takım Tutucu Adaptörü", type: "CNC Dik İşleme / BT40 / Modüler", length: "100", diameter: "50" },
];

export default function TakimTutucular() {
  const { isAdmin } = useAuth();
  const [items, setItems] = useState([]);
  const [products, setProducts] = useState([]);
  const [machines, setMachines] = useState([]);
  const [personnel, setPersonnel] = useState([]);
  const [q, setQ] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [editId, setEditId] = useState(null);
  const [stockAction, setStockAction] = useState(null); // { holder, type: 'in'|'out' }
  const [stockForm, setStockForm] = useState({ quantity: "", machine_id: "", personnel_id: "", supplier: "", note: "" });
  const [quickScrap, setQuickScrap] = useState(null);
  const [quickScrapSaving, setQuickScrapSaving] = useState(false);
  const [saving, setSaving] = useState(false);
  const [movementsFor, setMovementsFor] = useState(null);
  const [movements, setMovements] = useState([]);
  const [showImport, setShowImport] = useState(false);
  const [catalogKind, setCatalogKind] = useState("");
  const [diamondSearch, setDiamondSearch] = useState("");
  const [activeType, setActiveType] = useState("");
  const [typeQuery, setTypeQuery] = useState("");
  const [typeImages, setTypeImages] = useState({});
  const [imageBusy, setImageBusy] = useState("");
  const [formModal, setFormModal] = useState(false);
  const typeImageInputRef = useRef(null);
  const pendingTypeRef = useRef(null);
  const typePanelRef = useRef(null);
  const auxiliaryLoadedRef = useRef(false);

  useEffect(() => {
    if (!activeType) return undefined;
    const timer = setTimeout(() => {
      typePanelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 90);
    return () => clearTimeout(timer);
  }, [activeType]);

  const load = () => Promise.all([
    api.get("/toolholders").then((r) => setItems(r.data)),
    api.get("/toolholder-type-images").then((r) => {
      const map = {};
      (r.data?.items || []).forEach((row) => { if (row?.type_key) map[row.type_key] = row.image_url; });
      setTypeImages(map);
    }).catch(() => setTypeImages({})),
  ]);
  useEffect(() => { load(); }, []);

  const loadAuxiliaryData = async () => {
    if (auxiliaryLoadedRef.current) return;
    auxiliaryLoadedRef.current = true;
    await Promise.all([
      api.get("/products").then((r) => setProducts(r.data)).catch(() => setProducts([])),
      api.get("/machines").then((r) => setMachines(r.data)).catch(() => setMachines([])),
      api.get("/personnel").then((r) => setPersonnel(r.data)).catch(() => setPersonnel([])),
    ]);
  };

  // Tip slotları: her tip için tutucu adedi, toplam stok ve sağlık dağılımı
  const typeGroups = useMemo(() => {
    const map = new Map();
    items.forEach((t) => {
      const key = typeKeyOf(t.type);
      if (!map.has(key)) map.set(key, { key, labels: new Map(), total: 0, stock: 0, critical: 0, out: 0 });
      const group = map.get(key);
      const label = typeLabelOf(t.type);
      group.labels.set(label, (group.labels.get(label) || 0) + 1);
      const stock = Number(t.current_stock || 0);
      group.total += 1;
      group.stock += stock;
      if (stock <= 0) group.out += 1;
      else if (stock <= Number(t.min_stock || 0)) group.critical += 1;
    });
    return Array.from(map.values()).map((group) => {
      const name = Array.from(group.labels.entries()).sort((a, b) => b[1] - a[1])[0]?.[0] || group.key;
      return { key: group.key, name, total: group.total, stock: group.stock, critical: group.critical, out: group.out };
    }).sort((a, b) => b.total - a.total || a.name.localeCompare(b.name, "tr"));
  }, [items]);

  const typeTotals = useMemo(() => typeGroups.reduce(
    (acc, g) => ({ total: acc.total + g.total, stock: acc.stock + g.stock }),
    { total: 0, stock: 0 },
  ), [typeGroups]);

  const activeTypeGroup = typeGroups.find((g) => g.key === activeType) || null;

  const filtered = items.filter((t) => {
    const s = q.toLowerCase();
    const globalMatch = !s
      || (t.name || "").toLowerCase().includes(s)
      || (t.brand || "").toLowerCase().includes(s)
      || (t.cutting_tool_code_name || "").toLowerCase().includes(s)
      || (t.used_diamond_code || "").toLowerCase().includes(s)
      || (t.type || "").toLowerCase().includes(s)
      || (t.length || "").toLowerCase().includes(s)
      || (t.diameter || "").toLowerCase().includes(s)
      || (t.location || "").toLowerCase().includes(s);
    if (!globalMatch) return false;
    if (activeType && typeKeyOf(t.type) !== activeType) return false;
    const slot = typeQuery.toLocaleLowerCase("tr-TR").trim();
    if (!slot) return true;
    return `${t.name || ""} ${t.brand || ""} ${t.cutting_tool_code_name || ""} ${t.used_diamond_code || ""} ${t.type || ""} ${t.location || ""}`
      .toLocaleLowerCase("tr-TR").includes(slot);
  });
  const filteredStock = filtered.reduce((sum, t) => sum + Number(t.current_stock || 0), 0);

  // Tip slotuna genel görsel ekleme (Ürünler sayfasındaki kategori görseliyle aynı mantık)
  const pickTypeImage = (group) => {
    pendingTypeRef.current = group;
    typeImageInputRef.current?.click();
  };

  const handleTypeImageFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    const group = pendingTypeRef.current;
    if (!file || !group) return;
    if (!file.type.startsWith("image/")) {
      toast.error("Lütfen bir görsel dosyası seçin");
      return;
    }
    setImageBusy(group.key);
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
      await api.post("/toolholder-type-images", { type_key: group.key, type_name: group.name, image_url: compressed });
      setTypeImages((prev) => ({ ...prev, [group.key]: compressed }));
      toast.success(`${group.name} slot görseli kaydedildi`);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Görsel yüklenemedi");
    } finally {
      setImageBusy("");
    }
  };

  const removeTypeImage = async (group) => {
    if (!window.confirm(`${group.name} slot görseli kaldırılsın mı?`)) return;
    setImageBusy(group.key);
    try {
      await api.delete("/toolholder-type-images", { params: { type_key: group.key } });
      setTypeImages((prev) => {
        const next = { ...prev };
        delete next[group.key];
        return next;
      });
      toast.success(`${group.name} slot görseli kaldırıldı`);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Görsel kaldırılamadı");
    } finally {
      setImageBusy("");
    }
  };

  const openNewForm = (asModal = false) => {
    loadAuxiliaryData();
    setForm(emptyForm);
    setCatalogKind("");
    setDiamondSearch("");
    setEditId(null);
    setFormModal(asModal);
    setShowForm(true);
    if (!asModal) requestAnimationFrame(() => document.getElementById("th-new-form")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  const diamondMatches = products.filter((product) => { const s = diamondSearch.toLocaleLowerCase("tr-TR").trim(); return !s || `${product.code || ""} ${product.name || ""} ${product.brand || ""} ${product.quality || ""}`.toLocaleLowerCase("tr-TR").includes(s); });

  const holderNameMatches = !editId && form.name.trim().length >= 2
    ? items.filter((t) => (t.name || "").toLowerCase().includes(form.name.trim().toLowerCase())).slice(0, 8)
    : [];

  const selectExistingHolder = (holder) => {
    setForm({ ...emptyForm, ...holder });
    setEditId(holder.id);
    setCatalogKind("");
    toast.info(`Mevcut tutucu seçildi: ${holder.name}`);
  };

  const submit = async (e) => {
    e.preventDefault();
    const { diamond_product_id, ...formPayload } = form;
    const payload = {
      ...formPayload,
      min_stock: parseFloat(form.min_stock) || 0,
      current_stock: parseFloat(form.current_stock) || 0,
    };
    try {
      if (editId) await api.put(`/toolholders/${editId}`, payload);
      else await api.post("/toolholders", payload);
      toast.success(editId ? "Tutucu güncellendi" : "Tutucu eklendi");
      setShowForm(false); setFormModal(false); setEditId(null); setForm(emptyForm); load();
    } catch (err) { toast.error(err.response?.data?.detail || "Hata"); }
  };

  const edit = async (t) => {
    loadAuxiliaryData();
    setForm({ ...emptyForm, ...t }); setCatalogKind(""); setDiamondSearch(""); setEditId(t.id); setShowForm(true);
    requestAnimationFrame(() => document.getElementById(`th-row-${t.id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }));
    try {
      const { data } = await api.get(`/toolholders/${t.id}/images`);
      setForm((current) => current.id === t.id ? { ...current, ...data } : current);
    } catch { /* Görsel alınamazsa küçük önizleme korunur. */ }
  };
  const applyCatalogPreset = (value) => {
    setCatalogKind(value);
    if (!value || value === "manual") return;
    const [group, index] = value.split(":");
    const preset = (group === "turning" ? TURNING_CATALOG : MILLING_CATALOG)[Number(index)];
    if (preset) setForm((old) => ({ ...old, name: preset.name, type: preset.type, length: preset.length, diameter: preset.diameter }));
  };
  const del = async (t) => {
    if (!window.confirm(`"${t.name}" tutucusu silinsin mi?`)) return;
    try { await api.delete(`/toolholders/${t.id}`); toast.success("Silindi"); load(); }
    catch (err) { toast.error(err.response?.data?.detail || "Hata"); }
  };

  const openStock = (holder, type) => {
    if (type === "out") loadAuxiliaryData();
    setStockAction({ holder, type });
    setStockForm({ quantity: "", machine_id: "", personnel_id: "", supplier: "", note: "" });
  };

  const openQuickScrap = async (holder) => {
    await loadAuxiliaryData();
    setQuickScrap({ holder, scrap_reason: "", operator_personnel_id: "", machine_id: "", part_no: "", scrap_date: localDate() });
  };

  const submitQuickScrap = async (e) => {
    e.preventDefault();
    if (!quickScrap?.holder) return;
    if (!quickScrap.scrap_reason || !quickScrap.operator_personnel_id || !quickScrap.machine_id || !quickScrap.part_no.trim() || !quickScrap.scrap_date) {
      toast.error("Hurda tarihi, nedeni, kıran kişi, tezgâh ve parça no zorunludur");
      return;
    }
    setQuickScrapSaving(true);
    try {
      const holder = quickScrap.holder;
      await api.post(`/toolholders/${holder.id}/scrap`, {
        stock_type: "holder", tool_holder_id: holder.id, quantity: 1,
        scrap_reason: quickScrap.scrap_reason,
        description: "Takım Tutucular sayfasından hızlı hurda/kullanım dışı kaydı",
        scrap_date: quickScrap.scrap_date, location: holder.location || "",
        machine_id: quickScrap.machine_id, operator_personnel_id: quickScrap.operator_personnel_id,
        part_no: quickScrap.part_no.trim(), production_product: "",
      });
      toast.success(`${holder.name} için hızlı hurda kaydı oluşturuldu. Hurda/Kullanım Dışı sayfasından detaylandırabilirsiniz.`);
      setQuickScrap(null);
      await load();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Hızlı hurda kaydı oluşturulamadı");
    } finally {
      setQuickScrapSaving(false);
    }
  };

  const submitStock = async (e) => {
    e.preventDefault();
    const qty = parseFloat(stockForm.quantity);
    if (!qty || qty <= 0) return toast.error("Miktar girin");
    if (stockAction.type === "out" && !stockForm.machine_id) return toast.error("Tezgah seçin");
    setSaving(true);
    try {
      const url = `/toolholders/${stockAction.holder.id}/${stockAction.type}`;
      const body = stockAction.type === "in"
        ? { quantity: qty, supplier: stockForm.supplier || "", note: stockForm.note || "" }
        : { quantity: qty, machine_id: stockForm.machine_id, personnel_id: stockForm.personnel_id || null, note: stockForm.note || "" };
      const r = await api.post(url, body);
      toast.success(stockAction.type === "in"
        ? `Takımhaneye girişi kaydedildi. Yeni stok: ${r.data.new_stock}`
        : `Tezgaha çıkışı kaydedildi. Yeni stok: ${r.data.new_stock}`);
      setStockAction(null); load();
    } catch (err) { toast.error(err.response?.data?.detail || "Hata"); }
    setSaving(false);
  };

  const openMovements = async (holder) => {
    try {
      const r = await api.get("/toolholder-movements", { params: { tool_holder_id: holder.id } });
      setMovements(r.data);
      setMovementsFor(holder);
    } catch { toast.error("Hareketler yüklenemedi"); }
  };

  const exportExcel = async (includeImages = true) => {
    let fullImages = {};
    if (includeImages) {
      const ids = filtered.map((t) => t.id).filter(Boolean);
      for (let i = 0; i < ids.length; i += 60) {
        try {
          const { data } = await api.get("/toolholders-images", { params: { ids: ids.slice(i, i + 60).join(",") } });
          (data.items || []).forEach((row) => { fullImages[row.id] = row; });
        } catch { /* Görseller alınamazsa küçük önizlemelerle devam edilir. */ }
      }
    }
    const rows = filtered.map((t) => ({
      "Tutucu Adı": t.name || "",
      "Marka": t.brand || "",
      "Kesici Uç Kodu / İsmi": t.cutting_tool_code_name || "",
      "Tipi": t.type || "",
      "Boy (mm)": t.length || "",
      "Çap (mm)": t.diameter || "",
      "Konum": t.location || "",
      "Minimum Stok": t.min_stock ?? 0,
      "Mevcut Stok": t.current_stock ?? 0,
      "Stok Durumu": Number(t.current_stock || 0) <= Number(t.min_stock || 0) ? "Kritik" : "Normal",
      "Not": t.note || "",
      "Kullanılan Kesici Elmas Kodu": t.used_diamond_code || "",
      "Görsel": "",
      "Kesici Elmas Görseli": "",
      __imageUrl: fullImages[t.id]?.image_url || t.image_url || "",
      __diamondImageUrl: fullImages[t.id]?.diamond_image_url || t.diamond_image_url || "",
    }));
    const suffix = q.trim() ? "filtreli" : "tam-liste";
    await downloadImageWorkbook({
      sheetName: "Takım Tutucular",
      rows,
      imageKey: "Görsel",
      imageSourceKey: "__imageUrl",
      imageSlots: [{ key: "Kesici Elmas Görseli", sourceKey: "__diamondImageUrl" }],
      includeImages,
      filename: `takim-tutucular-${includeImages ? "resimli" : "resimsiz"}-${suffix}-${new Date().toISOString().slice(0, 10)}.xlsx`,
    });
    toast.success(`${rows.length} takım tutucu ${includeImages ? "resimli" : "resimsiz"} Excel'e aktarıldı`);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between flex-wrap gap-4">
        <div>
          <div className="text-xs text-blue-400 uppercase tracking-[0.2em] font-semibold mb-2 flex items-center gap-2">
            <Wrench className="w-4 h-4" /> Bağlantı Ekipmanı
          </div>
          <h1 className="font-display text-4xl font-black">Takım Tutucular</h1>
          <p className="text-slate-400 text-sm mt-1">{items.length} tutucu</p>
        </div>
        {isAdmin && (
          <div className="flex gap-3 flex-wrap">
            <button onClick={() => openNewForm(false)} data-testid="th-add-btn"
              className="h-14 px-6 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold flex items-center gap-2 active:scale-95 shadow-lg shadow-blue-900/30">
              <Plus className="w-5 h-5" /> Yeni Tutucu
            </button>
            <button onClick={() => exportExcel(true)} data-testid="th-export-image-btn"
              className="h-14 px-5 rounded-lg bg-emerald-700 hover:bg-emerald-600 border border-emerald-600 text-white font-semibold flex items-center gap-2 active:scale-95">
              <Download className="w-5 h-5" /> Resimli Excel
            </button>
            <button onClick={() => exportExcel(false)} data-testid="th-export-plain-btn"
              className="h-14 px-5 rounded-lg bg-slate-700 hover:bg-slate-600 border border-slate-600 text-white font-semibold flex items-center gap-2 active:scale-95">
              <Download className="w-5 h-5" /> Resimsiz Excel
            </button>
            <button onClick={() => setShowImport(true)} data-testid="th-import-btn"
              className="h-14 px-5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 font-semibold flex items-center gap-2 active:scale-95">
              <FileSpreadsheet className="w-5 h-5" /> Excel'den İçe Aktar
            </button>
          </div>
        )}
      </div>

      <div className="relative">
        <Search className="w-5 h-5 text-slate-500 absolute left-4 top-1/2 -translate-y-1/2" />
        <input value={q} onChange={(e) => setQ(e.target.value)} data-testid="th-search"
          placeholder="Ad, marka, tip, boy, çap, konum ara..."
          className="w-full h-14 bg-slate-950 border border-slate-700 rounded-lg pl-12 pr-4 focus:ring-2 focus:ring-blue-500 outline-none" />
      </div>

      {/* Tip slotları: her tip için ayrı kart, tıklayınca yalnız o tip listelenir */}
      <div data-testid="th-type-groups" className="bg-slate-800/60 border border-slate-700 rounded-2xl p-4 md:p-5">
        <input ref={typeImageInputRef} type="file" accept="image/*" className="hidden" onChange={handleTypeImageFile} data-testid="th-type-image-input" />
        <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
          <div className="text-xs font-black uppercase tracking-[0.18em] text-slate-400">Tip slotları</div>
          <div className="text-xs text-slate-500">Bir slota dokunun — yalnız o tipteki tutucular listelenir</div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2.5">
          <button type="button" onClick={() => { setActiveType(""); setTypeQuery(""); }} data-testid="th-type-all"
            className={`relative text-left rounded-xl border px-3 py-2.5 transition-all ${!activeType
              ? "border-blue-400 bg-gradient-to-b from-blue-600/25 to-blue-900/10 shadow-lg shadow-blue-900/30"
              : "border-slate-700 bg-slate-900/50 hover:border-slate-500"}`}>
            <div className="flex items-center gap-2">
              <div className="w-8 h-8 rounded-lg bg-slate-700/60 text-slate-200 flex items-center justify-center shrink-0"><Layers className="w-4 h-4" /></div>
              <div className="text-[12px] font-semibold leading-tight">Tümü</div>
            </div>
            <div className="mt-2 flex items-baseline gap-1.5 flex-wrap leading-none">
              <span className="text-xl font-black font-mono-tab">{typeTotals.total}</span>
              <span className="text-[10px] font-bold text-slate-500">tutucu</span>
              <span className="ml-auto rounded-md border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-black font-mono-tab text-indigo-700 whitespace-nowrap">{typeTotals.stock} adet</span>
            </div>
          </button>
          {typeGroups.map((g) => {
            const on = activeType === g.key;
            const image = typeImages[g.key];
            return (
              <div key={g.key} className={`relative rounded-xl border transition-all ${on
                ? "border-blue-400 bg-gradient-to-b from-blue-600/30 to-blue-900/10 shadow-lg shadow-blue-900/30"
                : "border-slate-700 bg-slate-900/50 hover:border-slate-500"}`}>
                <button type="button" onClick={() => { setActiveType(on ? "" : g.key); setTypeQuery(""); }}
                  data-testid={`th-type-${g.key}`} className="w-full text-left rounded-xl px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    <div className={`w-9 h-9 rounded-lg overflow-hidden flex items-center justify-center shrink-0 border ${image ? "border-slate-200 bg-slate-100" : "border-transparent bg-cyan-500/15 text-cyan-300"}`}>
                      {image ? <img src={image} alt={g.name} loading="lazy" className="w-full h-full object-cover" /> : <Wrench className="w-4 h-4" />}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="text-[11.5px] font-semibold leading-[1.15] pr-9" title={g.name}>{g.name}</div>
                      {on && <div className="mt-0.5 text-[10px] font-bold text-blue-700">Seçili</div>}
                    </div>
                  </div>
                  <div className="mt-2 flex items-baseline gap-1.5 flex-wrap leading-none">
                    <span className="text-xl font-black font-mono-tab">{g.total}</span>
                    <span className="text-[10px] font-bold text-slate-500">tutucu</span>
                    <span data-testid={`th-type-stock-${g.key}`} className="ml-auto rounded-md border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-black font-mono-tab text-indigo-700 whitespace-nowrap">{g.stock} adet</span>
                  </div>
                  <div className="mt-2 flex h-1 overflow-hidden rounded-full bg-slate-700">
                    <span className="bg-emerald-400" style={{ width: `${g.total ? ((g.total - g.critical - g.out) / g.total) * 100 : 0}%` }} />
                    <span className="bg-amber-400" style={{ width: `${g.total ? (g.critical / g.total) * 100 : 0}%` }} />
                    <span className="bg-rose-400" style={{ width: `${g.total ? (g.out / g.total) * 100 : 0}%` }} />
                  </div>
                </button>
                {isAdmin && (
                  <div className="absolute right-1.5 top-1.5 flex items-center gap-0.5">
                    <button type="button" onClick={() => pickTypeImage(g)} title={image ? "Slot görselini değiştir" : "Slota genel görsel ekle"}
                      aria-label={`${g.name} slot görseli ekle`} data-testid={`th-type-image-${g.key}`}
                      className="w-5 h-5 rounded-md bg-white/95 border border-slate-300 text-slate-500 hover:text-blue-700 hover:border-blue-400 flex items-center justify-center shadow-sm">
                      {imageBusy === g.key ? <Loader2 className="w-3 h-3 animate-spin" /> : <Camera className="w-3 h-3" />}
                    </button>
                    {image && (
                      <button type="button" onClick={() => removeTypeImage(g)} title="Slot görselini kaldır" aria-label={`${g.name} slot görselini kaldır`}
                        data-testid={`th-type-remove-image-${g.key}`}
                        className="w-5 h-5 rounded-md bg-white/95 border border-slate-300 text-slate-400 hover:text-rose-600 hover:border-rose-300 flex items-center justify-center shadow-sm">
                        <X className="w-2.5 h-2.5" />
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {activeType && (
        <div ref={typePanelRef} data-testid="th-type-panel" className="scroll-mt-4 bg-slate-800/60 border border-slate-700 rounded-2xl px-4 py-3 flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 min-w-0">
            {typeImages[activeType] && <img src={typeImages[activeType]} alt={activeTypeGroup?.name || activeType} className="w-9 h-9 rounded-lg object-cover border border-slate-200 shrink-0" />}
            <span className="font-display text-lg font-bold truncate">{activeTypeGroup?.name || activeType}</span>
            <span className="text-[11px] font-bold text-blue-700 bg-blue-500/10 border border-blue-500/40 rounded-full px-2.5 py-0.5 whitespace-nowrap">
              {filtered.length} / {activeTypeGroup?.total ?? 0} tutucu
            </span>
            <span className="text-[11px] font-black font-mono-tab text-indigo-700 bg-indigo-500/10 border border-indigo-500/40 rounded-full px-2.5 py-0.5 whitespace-nowrap">
              {filteredStock} adet stok
            </span>
          </div>
          <div className="relative flex-1 min-w-[220px] max-w-[420px]">
            <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={typeQuery} onChange={(e) => setTypeQuery(e.target.value)} data-testid="th-type-search"
              placeholder="Bu slotta ara: ad, marka, kesici uç, konum..."
              className="w-full h-10 bg-slate-950 border border-slate-700 rounded-lg pl-9 pr-3 text-sm outline-none focus:border-blue-500" />
          </div>
          <button type="button" onClick={() => { setActiveType(""); setTypeQuery(""); }}
            className="h-9 px-3 rounded-lg bg-slate-700 hover:bg-slate-600 text-xs font-bold flex items-center gap-1">
            <X className="w-4 h-4" /> Kapat
          </button>
        </div>
      )}

      {showForm && !editId && (
        <FormShell modal={formModal} title="Yeni Tutucu" onClose={() => { setShowForm(false); setFormModal(false); setEditId(null); }}>
        <form id="th-new-form" onSubmit={submit} data-testid="th-form" className="bg-slate-800/60 border border-slate-700 rounded-2xl p-6 grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="md:col-span-3 bg-blue-950/30 border border-blue-800/40 rounded-lg p-4 space-y-3">
            <div className="text-xs font-semibold text-blue-300 uppercase tracking-wider">Standart kater / tutucu seçimi</div>
            <p className="text-xs text-slate-400">Aşağıdan hazır bir tip seçtiğinde ad, tip, boy ve çap önerilir. Aşağıdaki tüm alanlar manuel olarak değiştirilebilir.</p>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <select value={catalogKind} onChange={(e) => applyCatalogPreset(e.target.value)} data-testid="th-f-catalog" className="h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 md:col-span-2">
                <option value="">Katalogdan seçin veya Manuel Değiştir</option>
                <optgroup label="CNC Torna Katerleri">{TURNING_CATALOG.map((p, i) => <option key={`turning-${i}`} value={`turning:${i}`}>{p.label}</option>)}</optgroup>
                <optgroup label="CNC Dik İşleme Takım Tutucuları">{MILLING_CATALOG.map((p, i) => <option key={`milling-${i}`} value={`milling:${i}`}>{p.label}</option>)}</optgroup>
                <option value="manual">Manuel Değiştir</option>
              </select>
              <div className="h-12 rounded-lg border border-slate-700 bg-slate-950/60 px-3 flex items-center text-xs text-slate-400">Seçim sonrası alanları değiştirebilirsin.</div>
            </div>
          </div>
          <div className="md:col-span-2">
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Tutucu Adı <span className="text-blue-400 normal-case">(manuel değiştirilebilir)</span></label>
            <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="th-f-name" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
            {holderNameMatches.length > 0 && (
              <div className="mt-2 rounded-lg border border-amber-700/60 bg-amber-950/30 overflow-hidden">
                <div className="px-3 py-2 text-xs text-amber-300 font-semibold">Bu isimle mevcut tutucular bulundu. Yeni kart açmamak için mevcut kaydı seç:</div>
                {holderNameMatches.map((holder) => (
                  <button type="button" key={holder.id} onClick={() => selectExistingHolder(holder)}
                    data-testid={`th-existing-holder-${holder.id}`}
                    className="w-full text-left px-3 py-2.5 border-t border-amber-800/40 hover:bg-amber-900/40 text-sm">
                    <span className="block font-semibold text-slate-100">{holder.name}</span>
                    <span className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-400">
                      <span>Marka: <b className="text-slate-300">{holder.brand || "-"}</b></span>
                      <span>Kesici uç: <b className="text-slate-300">{holder.cutting_tool_code_name || "-"}</b></span>
                      <span>Tip: <b className="text-slate-300">{holder.type || "-"}</b></span>
                      <span>Boy: <b className="text-cyan-300">{holder.length || "-"}</b></span>
                      <span>Çap: <b className="text-cyan-300">{holder.diameter || "-"}</b></span>
                      <span>Stok: <b className="text-emerald-300">{holder.current_stock ?? 0}</b></span>
                    </span>
                  </button>
                ))}
              </div>
            )}
            {editId && <div className="mt-2 text-xs text-emerald-400">Mevcut kayıt seçildi; Kaydet düğmesi yeni kart oluşturmak yerine bu tutucuyu güncelleyecek.</div>}
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Marka</label>
            <input value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} data-testid="th-f-brand" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="ör. Regofix, Big Kaiser" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Kesici Uç Kodu / İsmi</label>
            <input value={form.cutting_tool_code_name} onChange={(e) => setForm({ ...form, cutting_tool_code_name: e.target.value })} data-testid="th-f-cutting-tool" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="ör. WNMG 080412-PM" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Tipi <span className="text-blue-400 normal-case">(manuel değiştirilebilir)</span></label>
            <input list="th-types" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })} data-testid="th-f-type" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="ör. BT40, HSK-A63" />
            <datalist id="th-types">{DEFAULT_TYPES.map((t) => <option key={t} value={t} />)}</datalist>
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Boy (mm)</label>
            <input value={form.length} onChange={(e) => setForm({ ...form, length: e.target.value })} data-testid="th-f-length" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="ör. 120" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Çap (mm)</label>
            <input value={form.diameter} onChange={(e) => setForm({ ...form, diameter: e.target.value })} data-testid="th-f-diameter" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="ör. 32" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Konum</label>
            <input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} data-testid="th-f-location" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" placeholder="Raf / Dolap" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Minimum Stok</label>
            <input type="number" step="1" min="0" value={form.min_stock} onChange={(e) => setForm({ ...form, min_stock: intOnly(e.target.value) })} data-testid="th-f-min" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 font-mono-tab" />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Mevcut Stok</label>
            <input type="number" step="1" min="0" value={form.current_stock} onChange={(e) => setForm({ ...form, current_stock: intOnly(e.target.value) })} data-testid="th-f-current" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3 font-mono-tab" />
          </div>
          <div className="md:col-span-3"><ImageUpload value={form.image_url} onChange={(image_url) => setForm({ ...form, image_url })} label="Takım tutucu görseli" /></div>
          <div className="md:col-span-3 rounded-xl border border-amber-700/50 bg-amber-950/20 p-4 space-y-3"><div className="text-xs font-black uppercase tracking-wider text-amber-300">Kullanılan kesici elmas</div><div className="grid grid-cols-1 md:grid-cols-2 gap-3"><div className="space-y-2"><input value={diamondSearch} onChange={(e) => setDiamondSearch(e.target.value)} placeholder="Stoktaki üründe isim, kod veya marka ara..." className="w-full h-12 bg-slate-950 border border-amber-700/60 rounded-lg px-3" /><select value={form.diamond_product_id || ""} onChange={(e) => { const product = products.find((item) => item.id === e.target.value); setForm({ ...form, diamond_product_id: e.target.value, used_diamond_code: product?.code || form.used_diamond_code }); }} className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">Stoktaki üründen seç (isteğe bağlı)</option>{diamondMatches.map((product) => <option key={product.id} value={product.id}>{product.code || "Kodsuz"} — {product.name}{product.brand ? ` | ${product.brand}` : ""}</option>)}</select><div className="text-xs text-slate-500">Yazdıkça stok listesi filtrelenir.</div></div><input value={form.used_diamond_code || ""} onChange={(e) => setForm({ ...form, used_diamond_code: e.target.value, diamond_product_id: "" })} placeholder="Biliyorsanız elmas kodunu yazın; yoksa boş bırakın" className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" /></div><div className="text-xs text-slate-500">Stoktan seçim kodu otomatik doldurur; listede yoksa kodu elle yazabilirsiniz.</div><ImageUpload value={form.diamond_image_url} onChange={(diamond_image_url) => setForm({ ...form, diamond_image_url })} label="Kullanılan kesici elmas resmi (isteğe bağlı)" /></div>
          <div className="md:col-span-3 flex gap-3">
              <button type="submit" data-testid="th-f-submit" className="h-12 px-6 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold">{editId ? "Mevcut Tutucuyu Güncelle" : "Yeni Tutucu Kaydet"}</button>
            <button type="button" onClick={() => { setShowForm(false); setFormModal(false); setEditId(null); }} className="h-12 px-6 rounded-lg bg-slate-700 hover:bg-slate-600 text-white">İptal</button>
          </div>
        </form>
        </FormShell>
      )}

      <div className="bg-slate-800/60 border border-slate-700 rounded-2xl overflow-hidden">
        <div className="overflow-auto pb-32">
          <table className="w-full text-sm">
            <thead className="bg-slate-900/50">
              <tr className="text-left text-slate-400 uppercase tracking-wider text-xs">
                <th className="px-4 py-3">Adı</th>
                <th className="px-4 py-3">Markası</th>
                <th className="px-4 py-3">Kesici Uç Kodu / İsmi</th>
                <th className="px-4 py-3">Tipi</th>
                <th className="px-4 py-3 text-right">Boy</th>
                <th className="px-4 py-3 text-right">Çap</th>
                <th className="px-4 py-3">Konum</th>
                <th className="px-4 py-3 text-right">Stok</th>
                <th className="px-4 py-3"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-700">
              {filtered.map((t) => {
                const crit = t.current_stock <= t.min_stock;
                return (
                  <>
                    {showForm && editId === t.id && (
                      <tr key={`th-edit-${t.id}`} data-testid={`th-edit-form-row-${t.id}`}>
                        <td colSpan={9} className="p-3 md:p-5 bg-gradient-to-r from-blue-50 via-cyan-50 to-teal-50 border-y-2 border-cyan-300">
                          <form onSubmit={submit} data-testid={`th-inline-form-${t.id}`} className="rounded-2xl border border-cyan-300 bg-white p-4 md:p-5 shadow-lg grid grid-cols-1 md:grid-cols-4 gap-3">
                            <div className="md:col-span-4 flex items-center justify-between gap-3 border-b border-cyan-100 pb-3"><div><div className="text-xs font-black uppercase tracking-widest text-cyan-700">Satır içi tutucu düzeltme</div><div className="font-bold text-slate-900">{t.name}</div></div><button type="button" onClick={() => { setShowForm(false); setEditId(null); }} className="h-9 px-3 rounded-lg bg-slate-200 hover:bg-slate-300 text-slate-800 font-bold text-xs">Kapat</button></div>
                            <label className="md:col-span-2 text-xs font-bold text-slate-700">Tutucu adı<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Marka<input value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Kesici uç kodu / ismi<input value={form.cutting_tool_code_name} onChange={(e) => setForm({ ...form, cutting_tool_code_name: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Tipi<input list="th-inline-types" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /><datalist id="th-inline-types">{DEFAULT_TYPES.map((x) => <option key={x} value={x} />)}</datalist></label>
                            <label className="text-xs font-bold text-slate-700">Boy (mm)<input value={form.length} onChange={(e) => setForm({ ...form, length: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Çap (mm)<input value={form.diameter} onChange={(e) => setForm({ ...form, diameter: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Konum<input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Minimum stok<input type="number" step="1" min="0" value={form.min_stock} onChange={(e) => setForm({ ...form, min_stock: intOnly(e.target.value) })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <label className="text-xs font-bold text-slate-700">Mevcut stok<input type="number" step="1" min="0" value={form.current_stock} onChange={(e) => setForm({ ...form, current_stock: intOnly(e.target.value) })} className="mt-1 w-full h-10 rounded-lg border border-slate-300 px-3" /></label>
                            <div className="md:col-span-4"><ImageUpload value={form.image_url} onChange={(image_url) => setForm({ ...form, image_url })} label="Takım tutucu görseli" /></div>
                            <div className="md:col-span-4 rounded-xl border border-amber-200 bg-amber-50 p-3 space-y-2"><div className="text-xs font-black uppercase tracking-wider text-amber-800">Kullanılan kesici elmas</div><div className="grid grid-cols-1 md:grid-cols-2 gap-2"><div className="space-y-2"><input value={diamondSearch} onChange={(e) => setDiamondSearch(e.target.value)} placeholder="Stoktaki üründe isim, kod veya marka ara..." className="w-full h-10 rounded-lg border border-amber-300 px-3" /><select value={form.diamond_product_id || ""} onChange={(e) => { const product = products.find((item) => item.id === e.target.value); setForm({ ...form, diamond_product_id: e.target.value, used_diamond_code: product?.code || form.used_diamond_code }); }} className="w-full h-10 rounded-lg border border-slate-300 px-3"><option value="">Stoktaki üründen seç (isteğe bağlı)</option>{diamondMatches.map((product) => <option key={product.id} value={product.id}>{product.code || "Kodsuz"} — {product.name}{product.brand ? ` | ${product.brand}` : ""}</option>)}</select></div><input value={form.used_diamond_code || ""} onChange={(e) => setForm({ ...form, used_diamond_code: e.target.value, diamond_product_id: "" })} placeholder="Elmas kodu (isteğe bağlı)" className="w-full h-10 rounded-lg border border-slate-300 px-3" /></div><ImageUpload value={form.diamond_image_url} onChange={(diamond_image_url) => setForm({ ...form, diamond_image_url })} label="Kullanılan kesici elmas resmi (isteğe bağlı)" /></div>
                            <div className="md:col-span-4 flex justify-end"><button type="submit" className="h-10 px-4 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 text-white font-black">Kaydet</button></div>
                          </form>
                        </td>
                      </tr>
                    )}
                    <tr key={t.id} id={`th-row-${t.id}`} data-testid={`th-row-${t.id}`} className={`h-16 hover:bg-slate-700/40 ${crit ? "bg-red-950/20" : ""}`}>
                    <td className="px-4 font-medium"><div className="flex items-center gap-2 flex-wrap">{t.name}<span className="inline-flex items-center gap-1 text-[10px] text-slate-400">Tutucu <ImageHover src={t.image_url} alt={`${t.name} tutucu görseli`} /></span>{(t.used_diamond_code || t.diamond_image_url) && <span className="inline-flex items-center gap-1 text-[10px] text-amber-300">Kesici Elmas {t.used_diamond_code && <span className="font-mono-tab">{t.used_diamond_code}</span>}{t.diamond_image_url && <ImageHover src={t.diamond_image_url} alt={`${t.name} kesici elmas görseli`} />}</span>}</div></td>
                    <td className="px-4 text-slate-300">{t.brand || <span className="text-slate-600">-</span>}</td>
                    <td className="px-4 text-slate-300">{t.cutting_tool_code_name || <span className="text-slate-600">-</span>}</td>
                    <td className="px-4 text-slate-300">{t.type || <span className="text-slate-600">-</span>}</td>
                    <td className="px-4 text-right font-mono-tab text-slate-300">{t.length || "-"}</td>
                    <td className="px-4 text-right font-mono-tab text-slate-300">{t.diameter || "-"}</td>
                    <td className="px-4 text-slate-400">{t.location || <span className="text-slate-600">-</span>}</td>
                    <td className={`px-4 text-right font-mono-tab font-bold ${crit ? "text-red-400" : ""}`}>{t.current_stock}</td>
                    <td className="px-4">
                      <div className="flex justify-end gap-1 flex-wrap">
                        {isAdmin && (
                          <>
                            <button onClick={() => openStock(t, "in")} data-testid={`th-in-${t.id}`} title="Takımhaneye Giriş"
                              className="h-9 px-2 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/40 text-emerald-300 border border-emerald-600/40 text-xs font-semibold flex items-center gap-1">
                              <ArrowDownToLine className="w-3.5 h-3.5" /> Giriş
                            </button>
                            <button onClick={() => openStock(t, "out")} data-testid={`th-out-${t.id}`} title="Tezgaha Çıkış"
                              className="h-9 px-2 rounded-lg bg-amber-600/20 hover:bg-amber-600/40 text-amber-300 border border-amber-600/40 text-xs font-semibold flex items-center gap-1">
                              <ArrowUpFromLine className="w-3.5 h-3.5" /> Çıkış
                            </button>
                            {Number(t.current_stock || 0) > 0 && <button onClick={() => openQuickScrap(t)} data-testid={`th-quick-scrap-${t.id}`} title="Hızlı hurda / kullanım dışı kaydı"
                              className="h-9 px-2 rounded-lg bg-orange-600/20 hover:bg-orange-600/40 text-orange-300 border border-orange-600/40 text-xs font-semibold flex items-center gap-1">
                              <PackageX className="w-3.5 h-3.5" /> Hurda
                            </button>}
                          </>
                        )}
                        <button onClick={() => openMovements(t)} title="Hareketler"
                          className="p-2 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-blue-400"><History className="w-4 h-4" /></button>
                        {isAdmin && (
                          <>
                            <button onClick={() => edit(t)} className="p-2 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-blue-400"><Pencil className="w-4 h-4" /></button>
                            <button onClick={() => del(t)} className="p-2 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-red-400"><Trash2 className="w-4 h-4" /></button>
                          </>
                        )}
                      </div>
                    </td>
                    </tr>
                  </>
                );
              })}
              {filtered.length === 0 && <tr><td colSpan={9} className="p-8 text-center text-slate-500">Tutucu yok. Yukarıdan ekleyin.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      {stockAction && (
        <div className="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-md overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-700">
              <div>
                <div className={`text-xs uppercase tracking-[0.2em] font-semibold ${stockAction.type === "in" ? "text-emerald-400" : "text-amber-400"}`}>
                  {stockAction.type === "in" ? "Takımhaneye Giriş" : "Tezgaha Çıkış"}
                </div>
                <div className="font-display text-lg font-bold">{stockAction.holder.name}</div>
                <div className="text-xs text-slate-500">Mevcut: {stockAction.holder.current_stock}</div>
              </div>
              <button onClick={() => setStockAction(null)} className="p-2 rounded-lg hover:bg-slate-800 text-slate-400"><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={submitStock} className="p-6 space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Miktar</label>
                <input required type="number" step="1" min="1" value={stockForm.quantity}
                  onChange={(e) => setStockForm({ ...stockForm, quantity: intOnly(e.target.value) })}
                  data-testid="th-stock-qty"
                  className="w-full h-14 bg-slate-950 border border-slate-700 rounded-lg px-4 text-2xl font-bold font-mono-tab focus:ring-2 focus:ring-blue-500 outline-none" />
              </div>
              {stockAction.type === "out" && (
                <>
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Bağlanacak Tezgah</label>
                    <select required value={stockForm.machine_id}
                      onChange={(e) => setStockForm({ ...stockForm, machine_id: e.target.value })}
                      data-testid="th-stock-machine"
                      className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3">
                      <option value="">-- Tezgah seçin --</option>
                      {machines.map((m) => <option key={m.id} value={m.id}>{m.code} — {m.name}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Personel (opsiyonel)</label>
                    <select value={stockForm.personnel_id}
                      onChange={(e) => setStockForm({ ...stockForm, personnel_id: e.target.value })}
                      className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3">
                      <option value="">-- Yok --</option>
                      {personnel.map((p) => <option key={p.id} value={p.id}>{p.first_name} {p.last_name}</option>)}
                    </select>
                  </div>
                </>
              )}
              {stockAction.type === "in" && (
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Tedarikçi / Kaynak (opsiyonel)</label>
                  <input value={stockForm.supplier}
                    onChange={(e) => setStockForm({ ...stockForm, supplier: e.target.value })}
                    className="w-full h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
                </div>
              )}
              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Not</label>
                <textarea rows={2} value={stockForm.note}
                  onChange={(e) => setStockForm({ ...stockForm, note: e.target.value })}
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg p-3" />
              </div>
              <div className="flex gap-3">
                <button type="submit" disabled={saving} data-testid="th-stock-submit"
                  className={`h-12 px-6 rounded-lg text-white font-bold flex items-center gap-2 disabled:opacity-50 ${stockAction.type === "in" ? "bg-emerald-600 hover:bg-emerald-500" : "bg-amber-600 hover:bg-amber-500"}`}>
                  {saving && <Loader2 className="w-4 h-4 animate-spin" />}
                  Kaydet
                </button>
                <button type="button" onClick={() => setStockAction(null)} className="h-12 px-6 rounded-lg bg-slate-700 hover:bg-slate-600 text-white">İptal</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {movementsFor && (
        <div className="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-hidden flex flex-col">            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-700">
              <div>
                <div className="text-xs text-blue-400 uppercase tracking-[0.2em] font-semibold">Hareket Geçmişi</div>
                <div className="font-display text-lg font-bold">{movementsFor.name}</div>
              </div>
              <button onClick={() => setMovementsFor(null)} className="p-2 rounded-lg hover:bg-slate-800 text-slate-400"><X className="w-5 h-5" /></button>
            </div>
            <div className="p-6 overflow-auto">
              {movements.length === 0 ? (
                <div className="text-center text-slate-500 py-8">Bu tutucu için henüz hareket yok.</div>
              ) : (
                <table className="w-full text-sm">
                  <thead className="bg-slate-900/50 text-slate-400 text-xs uppercase tracking-wider">
                    <tr>
                      <th className="px-3 py-2 text-left">Tarih</th>
                      <th className="px-3 py-2 text-left">Tip</th>
                      <th className="px-3 py-2 text-right">Miktar</th>
                      <th className="px-3 py-2 text-left">Nereye / Kim</th>
                      <th className="px-3 py-2 text-left">Not</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-700">
                    {movements.map((m) => (
                      <tr key={m.id}>
                        <td className="px-3 py-2 font-mono-tab text-slate-400 whitespace-nowrap">{dateTimeTR(m.created_at)}</td>
                        <td className="px-3 py-2">
                          <span className={`inline-flex px-2 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider border ${m.type === "in" ? "text-emerald-400 bg-emerald-500/10 border-emerald-500/30" : "text-amber-400 bg-amber-500/10 border-amber-500/30"}`}>
                            {m.type === "in" ? "Takımhane" : "Tezgah"}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right font-mono-tab font-bold">{m.quantity}</td>
                        <td className="px-3 py-2 text-slate-300">
                          {m.type === "out" ? `${m.machine_code || ""} ${m.machine_name || ""}${m.personnel_name ? ` · ${m.personnel_name}` : ""}` : (m.supplier || "-")}
                        </td>
                        <td className="px-3 py-2 text-slate-500">{m.note || "-"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}
      {quickScrap && (
        <div className="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-labelledby="th-quick-scrap-title">
          <form onSubmit={submitQuickScrap} className="bg-slate-900 border border-orange-700/60 rounded-2xl w-full max-w-md overflow-hidden shadow-2xl">
            <div className="flex items-start justify-between px-6 py-4 border-b border-slate-700">
              <div>
                <div className="flex items-center gap-2 text-orange-400 uppercase tracking-[0.15em] text-xs font-black"><PackageX className="w-4 h-4" /><span id="th-quick-scrap-title">Hızlı hurda / kullanım dışı</span></div>
                <div className="font-display text-lg font-bold mt-1">{quickScrap.holder.name}</div>
                <div className="text-xs text-slate-500 mt-1">1 adet stoktan düşülecek; kayıt Hurda/Kullanım Dışı sayfasında detaylandırılabilir.</div>
              </div>
              <button type="button" onClick={() => setQuickScrap(null)} className="p-2 rounded-lg hover:bg-slate-800 text-slate-400" aria-label="Hızlı hurda penceresini kapat"><X className="w-5 h-5" /></button>
            </div>
            <div className="p-6 space-y-4">
              <label className="block text-xs font-semibold text-slate-400 uppercase tracking-wider">Hurda tarihi<input required type="date" value={quickScrap.scrap_date} onChange={(e) => setQuickScrap({ ...quickScrap, scrap_date: e.target.value })} className="mt-2 w-full h-11 bg-slate-950 border border-slate-700 rounded-lg px-3" /></label>
              <label className="block text-xs font-semibold text-slate-400 uppercase tracking-wider">Hurda nedeni<select required value={quickScrap.scrap_reason} onChange={(e) => setQuickScrap({ ...quickScrap, scrap_reason: e.target.value })} className="mt-2 w-full h-11 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">-- Neden seçin --</option>{QUICK_SCRAP_REASONS.map((reason) => <option key={reason} value={reason}>{reason}</option>)}</select></label>
              <label className="block text-xs font-semibold text-slate-400 uppercase tracking-wider">Kıran kişi<select required value={quickScrap.operator_personnel_id} onChange={(e) => setQuickScrap({ ...quickScrap, operator_personnel_id: e.target.value })} className="mt-2 w-full h-11 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">-- Personel seçin --</option>{personnel.map((person) => <option key={person.id} value={person.id}>{`${person.first_name || ""} ${person.last_name || ""}`.trim()}{person.department ? ` — ${person.department}` : ""}</option>)}</select></label>
              <label className="block text-xs font-semibold text-slate-400 uppercase tracking-wider">Kırdığı tezgâh no<select required value={quickScrap.machine_id} onChange={(e) => setQuickScrap({ ...quickScrap, machine_id: e.target.value })} className="mt-2 w-full h-11 bg-slate-950 border border-slate-700 rounded-lg px-3"><option value="">-- Tezgâh seçin --</option>{machines.map((machine) => <option key={machine.id} value={machine.id}>{machine.code} — {machine.name}</option>)}</select></label>
              <label className="block text-xs font-semibold text-slate-400 uppercase tracking-wider">İşlediği parça no<input required value={quickScrap.part_no} onChange={(e) => setQuickScrap({ ...quickScrap, part_no: e.target.value })} placeholder="Parça numarası" className="mt-2 w-full h-11 bg-slate-950 border border-slate-700 rounded-lg px-3" /></label>
              <div className="flex gap-3 pt-2"><button type="submit" disabled={quickScrapSaving} className="h-11 px-5 rounded-lg bg-orange-600 hover:bg-orange-500 text-white font-bold flex items-center gap-2 disabled:opacity-50"><PackageX className="w-4 h-4" />{quickScrapSaving ? "Kaydediliyor..." : "1 Adet Hurdaya Ayır"}</button><button type="button" onClick={() => setQuickScrap(null)} className="h-11 px-5 rounded-lg bg-slate-700 hover:bg-slate-600 text-white">İptal</button></div>
            </div>
          </form>
        </div>
      )}
      {showImport && <ToolHolderImport onClose={() => setShowImport(false)} onCommitted={load} />}
      {isAdmin && (
        <FloatingAddButton label="Yeni Tutucu" testid="th-fab-add" hint="Sayfanın neresinde olursanız olun yeni tutucu formunu açar"
          onClick={() => openNewForm(true)} />
      )}
    </div>
  );
}
