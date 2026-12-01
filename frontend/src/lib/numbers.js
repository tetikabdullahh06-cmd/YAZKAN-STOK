// Sayı alanları için yardımcılar.
// Amaç: adet/miktar girişlerinde ondalık (1,99 gibi) değer oluşmasını engellemek.
// Fare tekerleği ile kazara 0,01'lik değişimleri App.js'teki global koruma engeller.

// Sadece rakamları bırakır; ondalık ayırıcı ve işaretleri atar ("1.99" -> "199").
export function intOnly(value) {
  return String(value ?? "").replace(/[^0-9]/g, "");
}

// Değeri en yakın tam sayıya yuvarlar (boş/geçersiz değerlerde "").
export function toInt(value) {
  if (value === "" || value === null || value === undefined) return "";
  const num = Number(String(value).replace(",", "."));
  if (!Number.isFinite(num)) return "";
  return String(Math.round(num));
}
