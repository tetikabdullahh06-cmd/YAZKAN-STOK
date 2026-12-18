import { Plus } from "lucide-react";

/**
 * Sayfa aşağı kaydırılmış olsa da görünen "yeni kayıt" düğmesi.
 * Mobilde alt menünün üstünde küçük yuvarlak düğme olarak durur (ekranı kapatmaz),
 * geniş ekranlarda yazılı etiketiyle sağ altta sabitlenir.
 */
export default function FloatingAddButton({ label = "Yeni Kayıt", onClick, testid, hint }) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={testid}
      title={hint || label}
      aria-label={label}
      className="fixed bottom-24 right-4 md:bottom-24 md:right-6 z-40 inline-flex h-14 w-14 md:w-auto items-center justify-center md:justify-start gap-2 rounded-full bg-gradient-to-r from-blue-600 to-cyan-500 md:pl-4 md:pr-5 text-white font-black shadow-2xl shadow-blue-900/40 transition-all hover:from-blue-500 hover:to-cyan-400 active:scale-95"
    >
      <Plus className="w-6 h-6" strokeWidth={2.6} />
      <span className="hidden md:inline text-sm md:text-base whitespace-nowrap">{label}</span>
    </button>
  );
}
