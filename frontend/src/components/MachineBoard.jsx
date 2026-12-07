import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import api from "@/lib/api";
import {
  ChevronDown, ChevronUp, Clock, LayoutGrid, List, Loader2, RefreshCw, Search, Wrench,
} from "lucide-react";

const VIEW_KEY = "yazkan.machineBoard.view";

function pad(n) { return String(n).padStart(2, "0"); }

function elapsed(boundAt) {
  if (!boundAt) return { text: "-", tone: "text-slate-500", minutes: null };
  const start = new Date(boundAt).getTime();
  if (Number.isNaN(start)) return { text: "-", tone: "text-slate-500", minutes: null };
  const minutes = Math.max(0, Math.floor((Date.now() - start) / 60000));
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  let text;
  if (minutes < 1) text = "az önce";
  else if (minutes < 60) text = `${minutes} dk önce`;
  else if (hours < 24) text = `${hours} sa ${minutes % 60} dk önce`;
  else text = `${days} gün ${hours % 24} sa önce`;
  const tone = days >= 3 ? "text-rose-400" : hours >= 19 ? "text-amber-400" : "text-emerald-400";
  return { text, tone, minutes };
}

function stamp(boundAt) {
  if (!boundAt) return { day: "-", time: "" };
  const d = new Date(boundAt);
  if (Number.isNaN(d.getTime())) return { day: "-", time: "" };
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const isYesterday = d.toDateString() === yesterday.toDateString();
  const day = sameDay ? "Bugün" : isYesterday ? "Dün" : `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()}`;
  return { day, time: `${pad(d.getHours())}:${pad(d.getMinutes())}` };
}

function toolLabel(tool) {
  return tool.code ? `${tool.name} · ${tool.code}` : tool.name;
}

function ToolChip({ tool, compact = false }) {
  const isHolder = tool.kind === "toolholder";
  return (
    <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-semibold max-w-[215px] ${isHolder
      ? "bg-violet-500/10 border-violet-500/40 text-violet-700"
      : "bg-slate-900 border-slate-700 text-slate-700"}`} title={toolLabel(tool)}>
      <span className="truncate">{tool.name}</span>
      {tool.code && <span className="mono text-[10px] text-slate-500 shrink-0">{tool.code}</span>}
      {Number(tool.quantity) > 1 && <span className="mono text-[10px] text-cyan-700 shrink-0">×{tool.quantity}</span>}
      {!compact && isHolder && <span className="text-[9px] uppercase tracking-wider text-violet-500 shrink-0">tutucu</span>}
    </span>
  );
}

export default function MachineBoard() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [query, setQuery] = useState("");
  const [range, setRange] = useState("all");
  const [expanded, setExpanded] = useState({});
  const [view, setView] = useState(() => {
    try {
      const stored = localStorage.getItem(VIEW_KEY);
      if (stored === "cards" || stored === "table") return stored;
    } catch { /* yoksay */ }
    return typeof window !== "undefined" && window.innerWidth < 768 ? "cards" : "table";
  });

  const load = useCallback(async (soft = false) => {
    if (soft) setRefreshing(true);
    try {
      const res = await api.get("/dashboard/machines");
      setData(res.data);
    } catch {
      /* sessiz: panelin geri kalanını etkilemesin */
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const timer = setInterval(() => load(true), 60000);
    return () => clearInterval(timer);
  }, [load]);

  const switchView = (next) => {
    setView(next);
    setExpanded({});
    try { localStorage.setItem(VIEW_KEY, next); } catch { /* yoksay */ }
  };

  const items = data?.items || [];
  const summary = data?.summary || { active_machines: 0, bound_recipes: 0, tools: 0, toolholders: 0 };

  const visible = useMemo(() => {
    const q = query.trim().toLocaleLowerCase("tr-TR");
    const startOfToday = new Date();
    startOfToday.setHours(0, 0, 0, 0);
    const weekAgo = Date.now() - 7 * 24 * 60 * 60 * 1000;
    return items.filter((row) => {
      const bound = row.bound_at ? new Date(row.bound_at).getTime() : 0;
      if (range === "today" && bound < startOfToday.getTime()) return false;
      if (range === "old" && (!bound || bound > weekAgo)) return false;
      if (!q) return true;
      const haystack = [
        row.machine_code, row.machine_name, row.machine_type,
        row.workpiece_name, row.recipe_name, row.operation_no, row.bound_by,
        ...(row.tools || []).map((t) => `${t.name} ${t.code} ${t.tool_no || ""}`),
      ].join(" ").toLocaleLowerCase("tr-TR");
      return haystack.includes(q);
    });
  }, [items, query, range]);

  const toggle = (id) => setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));

  const header = (
    <div className="px-5 py-4 border-b border-slate-700 flex items-center gap-3 flex-wrap">
      <div className="w-10 h-10 rounded-lg bg-cyan-500/15 border border-cyan-500/40 flex items-center justify-center">
        <Wrench className="w-5 h-5 text-cyan-300" />
      </div>
      <div className="flex-1 min-w-[220px]">
        <h3 className="font-display text-xl font-bold">Tezgâhlarda Ne Var?</h3>
        <p className="text-xs text-slate-400 mt-0.5">Reçetesi tezgâha bağlanmış işler: hangi parça işleniyor, hangi takımlar takılı.</p>
      </div>
      <div className="flex items-center gap-2 flex-wrap">
        <span data-testid="machine-board-active" className="inline-flex items-center gap-1.5 h-8 px-3 rounded-full bg-emerald-500/10 border border-emerald-500/40 text-emerald-300 text-xs font-bold">
          <span className={`w-1.5 h-1.5 rounded-full ${summary.active_machines ? "bg-emerald-400" : "bg-slate-500"}`} />
          {summary.active_machines} tezgâh çalışıyor
        </span>
        <span data-testid="machine-board-tools" className="inline-flex items-center h-8 px-3 rounded-full bg-cyan-500/10 border border-cyan-500/40 text-cyan-300 text-xs font-bold">
          {summary.tools} takım{summary.toolholders ? ` · ${summary.toolholders} tutucu` : ""} takılı
        </span>
        <div className="flex gap-1 p-1 rounded-lg bg-slate-950 border border-slate-700" data-testid="machine-board-view">
          <button type="button" onClick={() => switchView("table")} title="Tablo görünümü" data-testid="machine-board-view-table"
            className={`h-7 px-2.5 rounded-md text-xs font-bold flex items-center gap-1 ${view === "table" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-slate-200"}`}>
            <List className="w-3.5 h-3.5" /> Tablo
          </button>
          <button type="button" onClick={() => switchView("cards")} title="Kart görünümü" data-testid="machine-board-view-cards"
            className={`h-7 px-2.5 rounded-md text-xs font-bold flex items-center gap-1 ${view === "cards" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-slate-200"}`}>
            <LayoutGrid className="w-3.5 h-3.5" /> Kart
          </button>
        </div>
        <button type="button" onClick={() => load(true)} title="Yenile" data-testid="machine-board-refresh"
          className="h-8 w-8 rounded-lg bg-slate-700 hover:bg-slate-600 flex items-center justify-center">
          {refreshing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
        </button>
        <Link to="/receteler" className="h-8 px-3 rounded-lg bg-slate-700 hover:bg-slate-600 text-white text-xs font-bold flex items-center gap-1">Reçeteler →</Link>
      </div>
    </div>
  );

  const toolbar = (
    <div className="px-5 py-3 border-b border-slate-700/70 flex items-center gap-3 flex-wrap">
      <div className="relative flex-1 min-w-[240px] max-w-[460px]">
        <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
        <input value={query} onChange={(e) => setQuery(e.target.value)} data-testid="machine-board-search"
          placeholder="Tezgâh, parça, reçete veya takım adı ara… (örn. Ø14 matkap)"
          className="w-full h-10 bg-slate-950 border border-slate-700 rounded-lg pl-9 pr-3 text-sm outline-none focus:border-cyan-500" />
      </div>
      <div className="ml-auto flex gap-1 p-1 rounded-lg bg-slate-950 border border-slate-700">
        {[["all", "Tümü"], ["today", "Bugün bağlanan"], ["old", "7 günden eski"]].map(([key, label]) => (
          <button key={key} type="button" onClick={() => setRange(key)} data-testid={`machine-board-range-${key}`}
            className={`h-8 px-3 rounded-md text-xs font-bold ${range === key ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-slate-200 hover:bg-cyan-500/10"}`}>{label}</button>
        ))}
      </div>
    </div>
  );

  const empty = (
    <div className="px-5 py-10 text-center" data-testid="machine-board-empty">
      <div className="text-sm font-bold text-slate-700">{items.length ? "Aramanıza uygun bağlı iş yok" : "Şu an hiçbir tezgâha bağlı takım yok"}</div>
      <div className="text-xs text-slate-500 mt-1">
        {items.length
          ? "Arama veya filtreyi değiştirin."
          : "Reçeteler sayfasından bir reçeteyi tezgâha bağlayınca burada satır olarak görünür."}
      </div>
      {!items.length && (
        <Link to="/receteler" className="inline-flex mt-3 h-9 px-4 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-bold items-center">Reçetelere git</Link>
      )}
    </div>
  );

  const detail = (row) => (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-1.5" data-testid={`machine-board-tools-${row.recipe_id}`}>
      {(row.tools || []).map((tool, i) => (
        <div key={`${tool.kind}-${tool.code}-${tool.name}-${i}`} className="flex items-center justify-between gap-2 bg-slate-900 border border-slate-700 rounded-md px-2.5 py-1.5 text-[12px] text-slate-700">
          <span className="truncate">
            <span className="text-slate-500 mono mr-1.5">{i + 1}</span>{tool.name}
          </span>
          <span className="mono text-[10px] text-slate-500 shrink-0">
            {tool.kind === "toolholder" ? "tutucu" : (tool.code || "-")}{Number(tool.quantity) > 1 ? ` · ${tool.quantity}` : ""}
          </span>
        </div>
      ))}
    </div>
  );

  return (
    <div data-testid="machine-board" className="bg-slate-800/60 border border-slate-700 rounded-2xl overflow-hidden">
      {header}
      {toolbar}

      {loading ? (
        <div className="px-5 py-10 flex items-center justify-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Yükleniyor…</div>
      ) : !visible.length ? empty : view === "table" ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[1000px]">
            <thead className="bg-slate-900/60 text-[11px] uppercase tracking-wider text-slate-400">
              <tr className="text-left">
                <th className="px-4 py-3 w-[200px]">Tezgâh</th>
                <th className="px-4 py-3 w-[160px]">İşlenen parça</th>
                <th className="px-4 py-3 w-[210px]">Reçete / Operasyon</th>
                <th className="px-4 py-3">Takılı takımlar</th>
                <th className="px-4 py-3 w-[130px]">Bağlanma</th>
                <th className="px-4 py-3 w-[130px]">Bağlayan</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-700/70">
              {visible.map((row) => {
                const el = elapsed(row.bound_at);
                const st = stamp(row.bound_at);
                const open = !!expanded[row.recipe_id];
                return (
                  <Fragment key={row.recipe_id}>
                    <tr data-testid={`machine-board-row-${row.recipe_id}`} className={open ? "bg-cyan-500/5" : "hover:bg-slate-700/30"}>
                      <td className="px-4 py-3 align-top">
                        <div className="flex items-center gap-2">
                          {row.machine_code && <span className="mono text-[11px] font-bold text-cyan-300 bg-cyan-500/10 border border-cyan-500/40 rounded px-1.5 py-0.5 whitespace-nowrap">{row.machine_code}</span>}
                          <div className="font-semibold leading-tight">{row.machine_name || "-"}</div>
                        </div>
                        {row.machine_type && <div className="text-[11px] text-slate-500 mt-0.5">{row.machine_type}</div>}
                      </td>
                      <td className="px-4 py-3 align-top">
                        <div className="font-bold text-[15px]">{row.workpiece_name || "-"}</div>
                        {row.execution_no > 1 && <div className="text-[11px] text-slate-500">{row.execution_no}. bağlama</div>}
                      </td>
                      <td className="px-4 py-3 align-top">
                        <div className="font-semibold leading-tight">{row.recipe_name}</div>
                        <div className="text-[11px] text-slate-500">Op. {row.operation_no || "-"}</div>
                      </td>
                      <td className="px-4 py-3 align-top">
                        <div className="flex flex-wrap gap-1.5">
                          {(row.tools || []).slice(0, 3).map((tool, i) => <ToolChip key={`${tool.code}-${i}`} tool={tool} />)}
                          {(row.tools || []).length > 3 && (
                            <button type="button" onClick={() => toggle(row.recipe_id)} data-testid={`machine-board-expand-${row.recipe_id}`}
                              className="text-[11px] font-bold text-cyan-300 bg-cyan-500/10 border border-cyan-500/40 rounded-md px-2 py-1 inline-flex items-center gap-1">
                              {(row.tools.length - 3)} takım daha {open ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                            </button>
                          )}
                        </div>
                        <div className="mt-1.5 text-[11px] text-slate-500">
                          Toplam <span className="text-slate-200 font-bold">{row.tool_count} takım</span>
                          {row.toolholder_count ? ` · ${row.toolholder_count} tutucu` : ""}
                        </div>
                      </td>
                      <td className="px-4 py-3 align-top">
                        <div className="mono text-[13px]">{st.day} {st.time}</div>
                        <div className={`text-[11px] font-semibold ${el.tone}`}>{el.text}</div>
                      </td>
                      <td className="px-4 py-3 align-top text-[13px]">{row.bound_by || "-"}</td>
                    </tr>
                    {open && (
                      <tr className="bg-slate-900/60">
                        <td colSpan={6} className="px-4 py-3">
                          {detail(row)}
                          <div className="mt-2 flex items-center gap-3 text-[11px]">
                            <Link to="/receteler" className="text-cyan-300 font-bold hover:underline">Reçeteyi aç</Link>
                            <span className="text-slate-600">|</span>
                            <span className="text-slate-500">Takım iadesi Reçeteler sayfasından yapılır</span>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="p-4 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {visible.map((row) => {
            const el = elapsed(row.bound_at);
            const st = stamp(row.bound_at);
            const open = !!expanded[row.recipe_id];
            return (
              <div key={row.recipe_id} data-testid={`machine-board-card-${row.recipe_id}`}
                className="rounded-xl border border-slate-700 bg-slate-900/50 hover:border-cyan-500/50 transition-colors p-3.5 flex flex-col gap-2">
                <div className="flex items-center gap-2">
                  {row.machine_code && <span className="mono text-[11px] font-bold text-cyan-300 bg-cyan-500/10 border border-cyan-500/40 rounded px-1.5 py-0.5 whitespace-nowrap">{row.machine_code}</span>}
                  <div className="font-semibold text-[13px] leading-tight truncate">{row.machine_name || "-"}</div>
                </div>
                <div>
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-bold">İşlenen parça</div>
                  <div className="text-lg font-black leading-tight">{row.workpiece_name || "-"}</div>
                  <div className="text-[11px] text-slate-400">{row.recipe_name} · Op. {row.operation_no || "-"}{row.execution_no > 1 ? ` · ${row.execution_no}. bağlama` : ""}</div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(row.tools || []).slice(0, open ? 99 : 3).map((tool, i) => <ToolChip key={`${tool.code}-${i}`} tool={tool} compact />)}
                  {(row.tools || []).length > 3 && (
                    <button type="button" onClick={() => toggle(row.recipe_id)} data-testid={`machine-board-card-expand-${row.recipe_id}`}
                      className="text-[11px] font-bold text-cyan-300 bg-cyan-500/10 border border-cyan-500/40 rounded-md px-2 py-1 inline-flex items-center gap-1">
                      {open ? "Daralt" : `${row.tools.length - 3} takım daha`} {open ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </button>
                  )}
                </div>
                <div className="mt-auto pt-2 border-t border-slate-700/70 flex items-center justify-between text-[11px]">
                  <span className="text-slate-400 flex items-center gap-1"><Clock className="w-3 h-3" />{st.day} {st.time}</span>
                  <span className={`font-semibold ${el.tone}`}>{el.text}</span>
                </div>
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>{row.bound_by || "-"}</span>
                  <span><span className="text-slate-200 font-bold">{row.tool_count}</span> takım{row.toolholder_count ? ` · ${row.toolholder_count} tutucu` : ""}</span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="px-5 py-2.5 border-t border-slate-700/70 text-[11px] text-slate-500 flex items-center justify-between gap-3 flex-wrap">
        <span>{summary.bound_recipes} bağlı iş · Boş tezgâhlar listede görünmez · Takım iadesi yapılınca satır kalkar</span>
        <span>60 saniyede bir kendiliğinden yenilenir</span>
      </div>
    </div>
  );
}
