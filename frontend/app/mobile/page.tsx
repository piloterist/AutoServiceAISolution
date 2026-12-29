import { MobilePlateForm } from "@/components/mobile/MobilePlateForm";

// Зависит от вошедшего пользователя - не пререндерим.
export const dynamic = "force-dynamic";

/** ESP Mobile: единственная закладка роли «Механик» - ввод/фото госномера и поиск заказ-наряда. */
export default function MobilePage() {
  return (
    <div className="mobile-page">
      <MobilePlateForm />
    </div>
  );
}
