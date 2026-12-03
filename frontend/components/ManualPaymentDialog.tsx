"use client";

import { useState } from "react";

import { AdminModal } from "@/components/settings/AdminModal";
import type { PaymentEventItem } from "@/lib/backend-api";
import { formatMoneyInput, padMoneyInput, parseMoney } from "@/lib/money";

/** «Внести оплату» / правка ручной оплаты на закладке «История оплат». Комментарий и сумма
 * обязательны; дата и время ставятся при создании. Существующую строку можно изменить или удалить
 * (с подтверждением). Права проверяет и сервер (право «Ручная оплата ЗН»). */
export function ManualPaymentDialog({
  workOrderId,
  entry,
  onClose,
  onChanged,
}: {
  workOrderId: string;
  /** Редактируемая ручная оплата; без неё - новая. */
  entry: PaymentEventItem | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [amountText, setAmountText] = useState(entry ? padMoneyInput(formatMoneyInput(entry.amount)) : "");
  const [comment, setComment] = useState(entry?.comment ?? "");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const base = `/api/work-orders/${workOrderId}/payments`;

  const send = async (method: "POST" | "PUT" | "DELETE") => {
    setSaving(true);
    setError(null);
    try {
      const url = method === "POST" ? base : `${base}/${entry?.id}`;
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: method === "DELETE" ? undefined : JSON.stringify({ amount: parseMoney(amountText), comment }),
      });
      if (!res.ok) {
        const data = (await res.json().catch(() => null)) as { error?: string } | null;
        throw new Error(data?.error ?? "Не удалось сохранить");
      }
      onChanged();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить");
      setSaving(false);
    }
  };

  const save = () => {
    const amount = parseMoney(amountText);
    if (!comment.trim()) return setError("Введите комментарий");
    if (amount === null || amount === 0) return setError("Введите сумму");
    void send(entry ? "PUT" : "POST");
  };

  return (
    <AdminModal open title={entry ? "Оплата (ручной ввод)" : "Внести оплату"} onClose={() => !saving && onClose()}>
      <div className="admin-form-grid">
        <div className="admin-form-field">
          <label htmlFor="manual-payment-comment">Комментарий *</label>
          <textarea
            id="manual-payment-comment"
            rows={4}
            maxLength={500}
            value={comment}
            disabled={saving}
            autoFocus
            onChange={(event) => setComment(event.target.value)}
          />
        </div>
        <div className="admin-form-field">
          <label htmlFor="manual-payment-amount">Сумма, ₽ *</label>
          <input
            id="manual-payment-amount"
            inputMode="decimal"
            value={amountText}
            disabled={saving}
            placeholder="0,00"
            onChange={(event) => setAmountText(formatMoneyInput(event.target.value))}
            onBlur={() => setAmountText((text) => padMoneyInput(text))}
          />
        </div>
        {entry && (
          <div className="cash-dialog-meta">
            Создал: <strong>{entry.created_by_name ?? "—"}</strong>
          </div>
        )}
        {error && <p className="admin-form-error">{error}</p>}
        {confirmDelete && (
          <p className="admin-form-error">Удалить эту оплату? Действие попадёт в журнал изменений.</p>
        )}
      </div>

      <div className="admin-form-actions">
        {entry &&
          (confirmDelete ? (
            <button type="button" className="admin-btn admin-btn-danger" onClick={() => void send("DELETE")} disabled={saving}>
              Да, удалить
            </button>
          ) : (
            <button type="button" className="admin-btn admin-btn-danger" onClick={() => setConfirmDelete(true)} disabled={saving}>
              Удалить
            </button>
          ))}
        <span className="admin-form-actions-spacer" />
        <button type="button" className="admin-btn" onClick={onClose} disabled={saving}>
          Отмена
        </button>
        <button type="button" className="admin-btn admin-btn-primary" onClick={save} disabled={saving}>
          {saving ? "Сохранение…" : "Ок"}
        </button>
      </div>
    </AdminModal>
  );
}
