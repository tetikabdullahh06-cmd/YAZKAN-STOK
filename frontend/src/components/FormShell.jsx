import { useEffect, useRef } from "react";
import { X } from "lucide-react";

/**
 * Formu olduğu yerde (sayfa içinde) ya da istenirse tam ekran modal içinde gösterir.
 * Böylece aynı form hem üstteki "Yeni ..." düğmesinden hem de sağ alttaki yüzen
 * düğmeden açılabilir; kod tekrarı olmaz.
 */
export default function FormShell({ modal, onClose, title, children }) {
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    if (!modal) return undefined;
    const onKey = (e) => {
      if (e.key === "Escape") closeRef.current?.();
    };
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prev;
      window.removeEventListener("keydown", onKey);
    };
  }, [modal]);

  if (!modal) return children;
  return (
    <div className="fixed inset-0 z-[60] overflow-y-auto bg-slate-950/70 backdrop-blur-sm p-2 md:p-6" role="dialog" aria-modal="true" aria-label={title}>
      <div className="mx-auto w-full max-w-5xl pb-10">
        <div className="sticky top-0 z-10 mb-3 flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-lg">
          <div className="font-black text-slate-900">{title}</div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-9 items-center gap-1 rounded-lg bg-slate-200 px-3 text-sm font-bold text-slate-800 hover:bg-slate-300"
          >
            <X className="w-4 h-4" /> Kapat
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
