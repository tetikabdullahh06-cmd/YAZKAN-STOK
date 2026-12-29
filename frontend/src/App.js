import { lazy, Suspense, useEffect } from "react";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import { AuthProvider } from "@/context/AuthContext";
import { Toaster } from "sonner";
import Layout from "@/components/Layout";
import ProtectedRoute from "@/components/ProtectedRoute";

// Sayfa kodlarını ilk açılışta tek pakete doldurmak yerine route açıldığında yükle.
// Bu, özellikle Excel/görsel kullanan büyük sayfalarda ilk açılışı ve geçişleri hızlandırır.
const Login = lazy(() => import("@/pages/Login"));
const Register = lazy(() => import("@/pages/Register"));
const ForgotPassword = lazy(() => import("@/pages/ForgotPassword"));
const ResetPassword = lazy(() => import("@/pages/ResetPassword"));
const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Products = lazy(() => import("@/pages/Products"));
const Personnel = lazy(() => import("@/pages/Personnel"));
const Machines = lazy(() => import("@/pages/Machines"));
const StockIn = lazy(() => import("@/pages/StockIn"));
const StockOut = lazy(() => import("@/pages/StockOut"));
const Movements = lazy(() => import("@/pages/Movements"));
const CriticalStock = lazy(() => import("@/pages/CriticalStock"));
const Reports = lazy(() => import("@/pages/Reports"));
const Suppliers = lazy(() => import("@/pages/Suppliers"));
const Orders = lazy(() => import("@/pages/Orders"));
const TakimTutucular = lazy(() => import("@/pages/TakimTutucular"));
const HurdaTutucular = lazy(() => import("@/pages/HurdaTutucular"));
const Sharpening = lazy(() => import("@/pages/Sharpening"));
const ToolTrials = lazy(() => import("@/pages/ToolTrials"));
const Recipes = lazy(() => import("@/pages/Recipes"));
const Settings = lazy(() => import("@/pages/Settings"));
const ConsumptionDetail = lazy(() => import("@/pages/ConsumptionDetail"));
const Gloves = lazy(() => import("@/pages/Gloves"));

export default function App() {
  // Fare tekerleği sayı kutusunun üzerindeyken değeri değiştirmesin (2 -> 1,99 sorunu).
  // Tekerlek kaydırması sayfa kaydırması olarak çalışsın, alan odaktan çıksın.
  useEffect(() => {
    const guard = () => {
      const el = document.activeElement;
      if (el && el.tagName === "INPUT" && el.type === "number") el.blur();
    };
    document.addEventListener("wheel", guard, { passive: true });
    document.addEventListener("mousewheel", guard, { passive: true });
    return () => {
      document.removeEventListener("wheel", guard);
      document.removeEventListener("mousewheel", guard);
    };
  }, []);

  return (
    <AuthProvider>
      <BrowserRouter>
        <Suspense fallback={<div className="min-h-screen flex items-center justify-center bg-slate-950 text-slate-300 font-semibold">Sayfa yükleniyor...</div>}>
          <Routes>
            <Route path="/giris" element={<Login />} />
            <Route path="/kayit" element={<Register />} />
            <Route path="/sifremi-unuttum" element={<ForgotPassword />} />
            <Route path="/sifre-sifirla" element={<ResetPassword />} />
            <Route path="/" element={<ProtectedRoute><Layout /></ProtectedRoute>}>
              <Route index element={<Dashboard />} />
              <Route path="urunler" element={<Products />} />
              <Route path="personel" element={<Personnel />} />
              <Route path="tezgahlar" element={<Machines />} />
              <Route path="takim-tutucular" element={<TakimTutucular />} />
              <Route path="hurda-tutucular" element={<HurdaTutucular />} />
              <Route path="tedarikciler" element={<Suppliers />} />
              <Route path="siparisler" element={<Orders />} />
              <Route path="stok-giris" element={<StockIn />} />
              <Route path="bileme" element={<Sharpening />} />
              <Route path="denemeler" element={<ToolTrials />} />
              <Route path="receteler" element={<Recipes />} />
              <Route path="stok-cikis" element={<StockOut />} />
              <Route path="hareketler" element={<Movements />} />
              <Route path="kritik-stok" element={<CriticalStock />} />
              <Route path="raporlar" element={<Reports />} />
              <Route path="ayarlar" element={<Settings />} />
              <Route path="eldiven" element={<Gloves />} />
              <Route path="tuketim-detay/:kind/:id" element={<ConsumptionDetail />} />
            </Route>
          </Routes>
        </Suspense>
      </BrowserRouter>
      <Toaster position="top-right" theme="dark" richColors closeButton />
    </AuthProvider>
  );
}
