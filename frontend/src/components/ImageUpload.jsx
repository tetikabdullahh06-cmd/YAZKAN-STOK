import { useEffect, useRef, useState } from "react";
import { Camera, ImagePlus, Loader2, X, Maximize2 } from "lucide-react";
import api from "@/lib/api";
import { toast } from "sonner";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const COMPRESS_OVER_BYTES = 1.2 * 1024 * 1024;
const MAX_DIMENSION = 1800;

async function loadBitmap(file) {
  if (typeof createImageBitmap === "function") {
    try { return await createImageBitmap(file); } catch { /* Safari bazı sürümlerde desteklemez */ }
  }
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => { URL.revokeObjectURL(url); resolve(image); };
    image.onerror = () => { URL.revokeObjectURL(url); reject(new Error("Görsel okunamadı")); };
    image.src = url;
  });
}

/** Telefon kamerasıyla çekilen büyük fotoğrafları yükleme sınırına sığdırır. */
async function prepareImage(file) {
  if (file.size <= COMPRESS_OVER_BYTES) return file;
  try {
    const source = await loadBitmap(file);
    const width = source.width || source.naturalWidth;
    const height = source.height || source.naturalHeight;
    if (!width || !height) return file;
    const scale = Math.min(1, MAX_DIMENSION / Math.max(width, height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext("2d");
    if (!context) return file;
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    const mime = file.type === "image/png" ? "image/png" : "image/jpeg";
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, mime, 0.86));
    if (!blob || blob.size >= file.size) return file;
    const extension = mime === "image/png" ? ".png" : ".jpg";
    return new File([blob], file.name.replace(/\.[^.]+$/, "") + extension, { type: mime });
  } catch {
    return file;
  }
}

export function ImageLightbox({ src, alt = "Görsel", children, fullLoader }) {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState("");
  const [loading, setLoading] = useState(false);
  const requestedRef = useRef("");
  useEffect(() => { setFull(""); requestedRef.current = ""; }, [src]);
  useEffect(() => {
    if (!open || !fullLoader || full || requestedRef.current === src) return undefined;
    requestedRef.current = src;
    let active = true;
    setLoading(true);
    Promise.resolve()
      .then(fullLoader)
      .then((url) => { if (active && url) setFull(url); })
      .catch(() => { if (active) requestedRef.current = ""; })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open, src, fullLoader, full]);
  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", onKeyDown);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", onKeyDown); document.body.style.overflow = previous; };
  }, [open]);
  if (!src) return children || null;
  return <>
    <button type="button" onClick={() => setOpen(true)} aria-label={`${alt} görselini büyüt`} className="group relative inline-flex cursor-zoom-in focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-cyan-400 rounded-lg">
      {children || <img src={src} alt={alt} className="max-w-full" />}
      <span className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg bg-slate-950/0 text-white opacity-0 transition-all duration-200 group-hover:bg-slate-950/35 group-hover:opacity-100"><Maximize2 className="h-5 w-5 drop-shadow" /></span>
    </button>
    {open && <div role="dialog" aria-modal="true" aria-label={`${alt} büyük görünüm`} className="fixed inset-0 z-[10000] flex items-center justify-center bg-slate-950/90 p-4 md:p-8 backdrop-blur-sm" onClick={() => setOpen(false)}>
      <div className="relative flex max-h-[92vh] max-w-[96vw] items-center justify-center" onClick={(event) => event.stopPropagation()}>
        <img src={full || src} alt={alt} data-testid="image-lightbox-img" className="max-h-[88vh] max-w-[94vw] rounded-xl object-contain shadow-2xl" />
        {loading && <span className="pointer-events-none absolute bottom-2 left-2 flex items-center gap-2 rounded-full bg-slate-900/80 px-3 py-1 text-xs font-bold text-white"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Tam çözünürlük yükleniyor...</span>}
        <button type="button" onClick={() => setOpen(false)} aria-label="Büyük görseli kapat" className="absolute -right-2 -top-2 flex h-10 w-10 items-center justify-center rounded-full bg-white text-slate-900 shadow-xl hover:bg-cyan-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-cyan-400"><X className="h-5 w-5" /></button>
      </div>
      <div className="pointer-events-none absolute bottom-4 left-0 right-0 text-center text-sm font-bold text-white/90">Kapatmak için görsel dışına veya ESC tuşuna basın</div>
    </div>}
  </>;
}

export default function ImageUpload({ value, onChange, label = "Görsel" }) {
  const [uploading, setUploading] = useState(false);
  const onFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) return toast.error("Lütfen bir görsel dosyası seçin");
    setUploading(true);
    try {
      const prepared = await prepareImage(file);
      if (prepared.size > MAX_UPLOAD_BYTES) return toast.error("Görsel boyutu en fazla 5 MB olabilir");
      const data = new FormData(); data.append("file", prepared);
      const response = await api.post("/images/upload", data, { headers: { "Content-Type": "multipart/form-data" } });
      onChange(response.data.image_url); toast.success("Görsel yüklendi");
    } catch (error) { toast.error(error.response?.data?.detail || "Görsel yüklenemedi"); }
    finally { setUploading(false); }
  };
  const disabled = uploading;
  return <div>
    <label className="block text-sm font-black text-slate-800 mb-2">{label}</label>
    <div className="flex flex-wrap items-center gap-3">
      <label className={`inline-flex items-center gap-2 px-4 h-11 rounded-lg font-black cursor-pointer ${disabled ? "bg-slate-400 text-white" : "bg-slate-900 hover:bg-slate-700 text-white"}`}>
        {uploading ? <Loader2 className="w-4 h-4 animate-spin" /> : <ImagePlus className="w-4 h-4" />}
        {uploading ? "Yükleniyor..." : "Galeriden Seç"}
        <input type="file" accept="image/jpeg,image/png,image/webp" onChange={onFile} disabled={disabled} className="hidden" />
      </label>
      <label className={`inline-flex items-center gap-2 px-4 h-11 rounded-lg font-black cursor-pointer ${disabled ? "bg-slate-400 text-white" : "bg-cyan-700 hover:bg-cyan-600 text-white"}`}>
        {uploading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Camera className="w-4 h-4" />}
        Kameradan Çek
        <input type="file" accept="image/*" capture="environment" onChange={onFile} disabled={disabled} className="hidden" />
      </label>
      {value && <div className="relative group w-16 h-16 rounded-lg overflow-hidden border-2 border-slate-300 bg-slate-100">
        <ImageLightbox src={value} alt={label}><img src={value} alt={label} className="w-full h-full object-cover" /></ImageLightbox>
        <button type="button" onClick={() => onChange("")} className="absolute top-0 right-0 hidden group-hover:flex bg-red-700 text-white rounded-bl p-1" aria-label="Görseli kaldır"><X className="w-3 h-3" /></button>
      </div>}
    </div>
  </div>;
}

export function ImageHover({ src, alt = "Görsel", fullLoader }) {
  const [preview, setPreview] = useState(null);
  if (!src) return null;
  const showPreview = (event) => {
    const rect = event.currentTarget.getBoundingClientRect(); const size = 224;
    const left = Math.min(Math.max(8, rect.left), Math.max(8, window.innerWidth - size - 8));
    const top = rect.bottom + size + 8 <= window.innerHeight ? rect.bottom + 8 : Math.max(8, rect.top - size - 8);
    setPreview({ left, top });
  };
  return <span className="relative inline-flex align-middle ml-2">
    <ImageLightbox src={src} alt={alt} fullLoader={fullLoader}><img src={src} alt={alt} onMouseEnter={showPreview} onMouseLeave={() => setPreview(null)} className="w-9 h-9 rounded-md object-cover border border-slate-300 cursor-zoom-in" /></ImageLightbox>
    {preview && <span onMouseEnter={() => setPreview(preview)} onMouseLeave={() => setPreview(null)} style={{ position: "fixed", zIndex: 9999, left: preview.left, top: preview.top, width: 224, height: 224 }} className="pointer-events-auto rounded-xl overflow-hidden border-2 border-white shadow-2xl bg-white p-1">
      <ImageLightbox src={src} alt={alt} fullLoader={fullLoader}><img src={src} alt={alt} className="w-full h-full object-contain" /></ImageLightbox>
    </span>}
  </span>;
}
