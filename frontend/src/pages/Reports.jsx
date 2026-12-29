import { useCallback, useEffect, useState } from "react";
import * as XLSX from "xlsx";
import api, { API } from "@/lib/api";
import { toast } from "sonner";
import {
  AlertTriangle, CalendarRange, FileDown, Loader2, Package, PackageX,
  Settings2, ShieldCheck, Users, Wrench,
} from "lucide-react";

function isoDay(offsetDays = 0) {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return d.toISOString().slice(0, 10);
}

const REPORT_TYPES = [
  { key: "by_product", label: "Ürün Bazlı", icon: Package, tone: "text-blue-400 border-blue-500/40 bg-blue-500/10" },
  { key: "by_personnel", label: "Personel Bazlı", icon: Users, tone: "text-emerald-400 border-emerald-500/40 bg-emerald-500/10" },
  { key: "by_machine", label: "Tezgah Bazlı", icon: Settings2, tone: "text-amber-400 border-amber-500/40 bg-amber-500/10" },
];

const WEEKLY_SHEETS = [
  ["ÖZET", "Dönem özeti, stok grupları ve sayfa dizini"],
  ["STOK DURUMU", "Stokta olanlar · Kritik stok · Stoğu bitenler"],
  ["KULLANIM DETAYI", "Her ürün çıkışı: tarih, personel, tezgâh, üretim"],
  ["PERSONEL BAZLI", "Personel × tezgâh × ürün toplamları"],
  ["TEZGAH BAZLI", "Tezgâh × ürün toplamları"],
  ["ÜRÜN BAZLI", "Ürün toplamı ve kalan stok"],
  ["ELDİVEN", "Dönem içindeki eldiven hareketleri"],
  ["TUTUCU HAREKETLERİ", "Takım tutucu giriş / çıkış / hurda"],
  ["KIRILAN - HURDA", "Hurdaya ayrılan takım ve tutucular"],
];

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

function WeeklyTab() {
  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [downloading, setDownloading] = useState(false);

  const loadPreview = useCallback(async () => {
    setLoading(true);
    try {
      const r = await api.get("/reports/weekly/preview");
      setPreview(r.data);
    } catch {
      toast.error("Haftalık rapor özeti alınamadı");
    }
    setLoading(false);
  }, []);

  useEffect(() => { loadPreview(); }, [loadPreview]);

  const download = async () => {
    setDownloading(true);
    try {
      const token = localStorage.getItem("access_token");
      const r = await fetch(`${API}/reports/weekly`, {
        credentials: "include",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!r.ok) throw new Error();
      const blob = await r.blob();
      downloadBlob(blob, `haftalik-rapor_${preview?.period_to || isoDay(0)}.xlsx`);
      toast.success("Haftalık rapor indirildi");
    } catch {
      toast.error("Haftalık rapor indirilemedi");
    }
    setDownloading(false);
  };

  const cards = preview ? [
    { label: "Stokta olan", value: preview.in_stock, icon: Package, tone: "text-emerald-400" },
    { label: "Kritik stok", value: preview.critical, icon: AlertTriangle, tone: "text-amber-400" },
    { label: "Stoğu biten", value: preview.out_of_stock, icon: PackageX, tone: "text-rose-400" },
    { label: "Ürün çıkışı", value: `${preview.usage_count} kayıt`, icon: FileDown, tone: "text-blue-400" },
    { label: "Eldiven kullanımı", value: `${preview.glove_count} kayıt`, icon: ShieldCheck, tone: "text-sky-400" },
    { label: "Tutucu hareketi", value: preview.toolholder_count, icon: Wrench, tone: "text-violet-400" },
    { label: "Kırılan / hurda", value: preview.scrap_count, icon: AlertTriangle, tone: "text-rose-400" },
  ] : [];

  return (
    <div className="space-y-6">
      <div className="bg-slate-800/60 border border-slate-700 rounded-2xl p-6 space-y-5">
        <div className="flex items-start gap-4 flex-wrap">
          <div className="w-14 h-14 rounded-xl bg-blue-500/10 border border-blue-500/40 flex items-center justify-center shrink-0">
            <CalendarRange className="w-7 h-7 text-blue-400" />
          </div>
          <div className="flex-1 min-w-[240px]">
            <h2 className="font-display text-2xl font-bold">Kayan haftalık rapor</h2>
            <p className="text-slate-400 text-sm mt-1">
              Tarih girmenize gerek yok. Her indirişte son 8 gün otomatik hesaplanır:
              bugün <span className="text-slate-200 font-semibold">1 Aralık</span> ise{" "}
              <span className="text-slate-200 font-semibold">23 Kasım – 1 Aralık</span>, yarın{" "}
              <span className="text-slate-200 font-semibold">24 Kasım – 2 Aralık</span> aralığı raporlanır.
            </p>
          </div>
          <button onClick={download} disabled={downloading} data-testid="weekly-download"
            className="h-14 px-6 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold flex items-center gap-2 active:scale-95 shadow-lg shadow-emerald-900/40 disabled:opacity-50">
            {downloading ? <Loader2 className="w-5 h-5 animate-spin" /> : <FileDown className="w-5 h-5" />}
            Haftalık Raporu İndir (Excel)
          </button>
        </div>

        {preview && (
          <div className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-slate-950 border border-slate-700 text-sm">
            <span className="text-slate-500 uppercase tracking-wider text-xs font-semibold">Dönem</span>
            <span className="font-mono-tab font-bold text-blue-300">{preview.period_label}</span>
          </div>
        )}

        {loading && !preview ? (
          <div className="flex items-center gap-2 text-slate-400 text-sm">
            <Loader2 className="w-4 h-4 animate-spin" /> Dönem özeti hazırlanıyor…
          </div>
        ) : (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {cards.map((c) => (
              <div key={c.label} className="rounded-xl bg-slate-900/50 border border-slate-700 px-4 py-3">
                <div className="flex items-center gap-2 text-xs uppercase tracking-wider text-slate-500 font-semibold">
                  <c.icon className={`w-4 h-4 ${c.tone}`} /> {c.label}
                </div>
                <div className={`mt-2 text-2xl font-black font-mono-tab ${c.tone}`}>{c.value}</div>
              </div>
            ))}
          </div>
        )}

        <div className="rounded-xl bg-slate-900/40 border border-slate-700 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-700 text-xs uppercase tracking-wider text-slate-400 font-semibold">
            Excel içeriği — 9 sayfa
          </div>
          <div className="divide-y divide-slate-800">
            {WEEKLY_SHEETS.map(([name, desc]) => (
              <div key={name} className="px-4 py-2 flex items-center gap-3 text-sm">
                <span className="w-44 shrink-0 font-semibold text-slate-200">{name}</span>
                <span className="text-slate-500">{desc}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export default function Reports() {
  const [tab, setTab] = useState("period");
  const [dateFrom, setDateFrom] = useState(isoDay(-365));
  const [dateTo, setDateTo] = useState(isoDay(0));
  const [reportType, setReportType] = useState("by_product");
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [stockCountDownloading, setStockCountDownloading] = useState(false);

  const applyPreset = (days) => { setDateFrom(isoDay(-days)); setDateTo(isoDay(0)); };

  const run = async () => {
    setLoading(true);
    try {
      const r = await api.get("/reports/summary", { params: { date_from: dateFrom, date_to: dateTo } });
      setSummary(r.data);
    } catch { toast.error("Rapor alınamadı"); }
    setLoading(false);
  };

  const downloadExcel = async () => {
    setDownloading(true);
    try {
      const token = localStorage.getItem("access_token");
      const r = await fetch(`${API}/reports/excel?date_from=${dateFrom}&date_to=${dateTo}`, {
        credentials: "include",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!r.ok) throw new Error();
      const blob = await r.blob();
      downloadBlob(blob, `rapor_${dateFrom}_${dateTo}.xlsx`);
      toast.success("Excel indirildi");
    } catch { toast.error("Excel indirilemedi"); }
    setDownloading(false);
  };

  const downloadGeneralStockCount = async () => {
    setStockCountDownloading(true);
    try {
      const [productsResponse, holdersResponse] = await Promise.all([
        api.get("/products"),
        api.get("/toolholders"),
      ]);
      const productRows = (productsResponse.data || []).map((item) => ({
        "İsim": item.name || "",
        "Güncel Adet": item.current_stock ?? 0,
      }));
      const holderRows = (holdersResponse.data || []).map((item) => ({
        "İsim": item.name || "",
        "Güncel Adet": item.current_stock ?? 0,
      }));
      const workbook = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(workbook, XLSX.utils.json_to_sheet(productRows), "Ürünler");
      XLSX.utils.book_append_sheet(workbook, XLSX.utils.json_to_sheet(holderRows), "Takım Tutucular");
      XLSX.writeFile(workbook, `genel-stok-sayim-${isoDay(0)}.xlsx`);
      toast.success("Genel stok sayım Excel'i indirildi");
    } catch {
      toast.error("Genel stok sayım Excel'i oluşturulamadı");
    } finally {
      setStockCountDownloading(false);
    }
  };

  const rows = summary?.[reportType] || [];
  const sorted = [...rows].sort((a, b) => (b.qty || 0) - (a.qty || 0));
  const active = REPORT_TYPES.find((t) => t.key === reportType);

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <div className="text-xs text-blue-400 uppercase tracking-[0.2em] font-semibold mb-2">Analiz</div>
          <h1 className="font-display text-4xl font-black">Raporlar</h1>
        </div>
        <button type="button" onClick={downloadGeneralStockCount} disabled={stockCountDownloading} data-testid="general-stock-count-download"
          className="h-12 px-5 rounded-lg bg-cyan-700 hover:bg-cyan-600 text-white font-bold flex items-center gap-2 active:scale-95 shadow-lg shadow-cyan-900/30 disabled:opacity-50">
          {stockCountDownloading ? <Loader2 className="w-5 h-5 animate-spin" /> : <FileDown className="w-5 h-5" />}
          Genel Stok Sayım Raporu
        </button>
      </div>

      <div className="flex gap-2 border-b border-slate-700">
        {[
          { key: "period", label: "Dönem Raporu" },
          { key: "weekly", label: "Haftalık Rapor" },
        ].map((t) => (
          <button key={t.key} onClick={() => setTab(t.key)} data-testid={`rep-tab-${t.key}`}
            className={`px-5 py-3 text-sm font-bold -mb-px border-b-2 transition-colors ${
              tab === t.key
                ? "border-blue-500 text-blue-300"
                : "border-transparent text-slate-500 hover:text-slate-300"
            }`}>
            {t.label}
          </button>
        ))}
      </div>

      {tab === "weekly" ? <WeeklyTab /> : (
        <>
          <div className="flex items-end justify-between flex-wrap gap-4">
            <div className="text-sm text-slate-400">Tarih aralığı seçerek dönem raporu alın.</div>
            <button onClick={downloadExcel} disabled={downloading} data-testid="reports-excel"
              className="h-14 px-6 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold flex items-center gap-2 active:scale-95 shadow-lg shadow-emerald-900/40 disabled:opacity-50">
              {downloading ? <Loader2 className="w-5 h-5 animate-spin" /> : <FileDown className="w-5 h-5" />}
              Excel İndir
            </button>
          </div>

          <div className="bg-slate-800/60 border border-slate-700 rounded-2xl p-6 space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Rapor Türü</label>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {REPORT_TYPES.map((t) => (
                  <button key={t.key} onClick={() => setReportType(t.key)} data-testid={`rep-type-${t.key}`}
                    className={`h-16 px-4 rounded-lg border-2 flex items-center gap-3 transition-all ${
                      reportType === t.key
                        ? `${t.tone} border-current`
                        : "bg-slate-900/40 border-slate-700 text-slate-400 hover:border-slate-600"
                    }`}>
                    <t.icon className="w-5 h-5 shrink-0" strokeWidth={2.2} />
                    <span className="font-semibold">{t.label}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="flex gap-2 flex-wrap">
              <button onClick={() => applyPreset(0)} className="h-10 px-4 rounded-lg bg-slate-700 hover:bg-slate-600 text-sm font-semibold">Bugün</button>
              <button onClick={() => applyPreset(7)} className="h-10 px-4 rounded-lg bg-slate-700 hover:bg-slate-600 text-sm font-semibold">Son 7 Gün</button>
              <button onClick={() => applyPreset(30)} className="h-10 px-4 rounded-lg bg-slate-700 hover:bg-slate-600 text-sm font-semibold">Son 30 Gün</button>
              <button onClick={() => applyPreset(90)} className="h-10 px-4 rounded-lg bg-slate-700 hover:bg-slate-600 text-sm font-semibold">Son 90 Gün</button>
              <button onClick={() => applyPreset(365)} className="h-10 px-4 rounded-lg bg-blue-700 hover:bg-blue-600 text-sm font-semibold text-white">Son 1 Yıl</button>
            </div>
            <div className="flex gap-4 flex-wrap items-end">
              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Başlangıç (en fazla 1 yıl geriye)</label>
                <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} data-testid="rep-from" className="h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Bitiş</label>
                <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} data-testid="rep-to" className="h-12 bg-slate-950 border border-slate-700 rounded-lg px-3" />
              </div>
              <button onClick={run} disabled={loading} data-testid="rep-run"
                className="h-12 px-6 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold flex items-center gap-2 disabled:opacity-50">
                {loading && <Loader2 className="w-4 h-4 animate-spin" />} Raporu Getir
              </button>
            </div>
          </div>

          {summary && (
            <div data-testid="rep-result" className="bg-slate-800/60 border border-slate-700 rounded-2xl overflow-hidden">
              <div className="px-6 py-4 border-b border-slate-700 flex items-center gap-2">
                <active.icon className="w-5 h-5 text-blue-400" />
                <h3 className="font-display text-lg font-bold">{active.label}</h3>
                <div className="ml-auto text-xs text-slate-500">{sorted.length} kayıt</div>
              </div>
              {sorted.length === 0 ? (
                <div className="p-10 text-center text-slate-500">Seçili aralıkta çıkış hareketi yok.</div>
              ) : (
                <table className="w-full">
                  <thead className="bg-slate-900/50">
                    <tr className="text-left text-slate-400 uppercase tracking-wider text-xs">
                      <th className="px-6 py-3">#</th>
                      <th className="px-6 py-3">İsim</th>
                      <th className="px-6 py-3 text-right">Toplam Miktar</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-700">
                    {sorted.map((row, i) => (
                      <tr key={i} className="h-14 hover:bg-slate-700/40">
                        <td className="px-6 font-mono-tab text-slate-500">{i + 1}</td>
                        <td className="px-6 font-medium">{row.name}</td>
                        <td className="px-6 text-right font-mono-tab font-bold text-emerald-400">{row.qty}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {reportType === "by_personnel" && (summary.details || []).length > 0 && (
                <div className="border-t border-slate-700 overflow-auto">
                  <div className="px-6 py-4 font-bold text-emerald-300">Personel kullanım ayrıntısı</div>
                  <table className="w-full text-sm min-w-[760px]"><thead className="bg-slate-900/50"><tr className="text-left text-slate-400 uppercase tracking-wider text-xs"><th className="px-6 py-3">Personel</th><th className="px-6 py-3">Tezgâh</th><th className="px-6 py-3">Kullanılan uç / ürün</th><th className="px-6 py-3">Üretim / işlenen ürün</th><th className="px-6 py-3 text-right">Miktar</th></tr></thead><tbody className="divide-y divide-slate-700">{summary.details.map((d, i) => <tr key={i} className="hover:bg-slate-700/40"><td className="px-6 py-3 font-semibold">{d.personnel}</td><td className="px-6 py-3">{d.machine}</td><td className="px-6 py-3">{d.code ? `${d.code} — ` : ""}{d.tool}</td><td className="px-6 py-3">{d.production_product}</td><td className="px-6 py-3 text-right font-bold text-emerald-400">{d.qty}</td></tr>)}</tbody></table>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
