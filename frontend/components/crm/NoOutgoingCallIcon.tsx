/** Перечёркнутая телефонная трубка: карточку перевели в «Отказ», а исходящего звонка клиенту с её
 * последнего изменения не было (product ask, 2026-12-26). */
export function NoOutgoingCallIcon() {
  const title = "Отказ без исходящего звонка клиенту: после последнего изменения карточки ему не звонили";
  return (
    <span className="no-call-icon" title={title} role="img" aria-label={title}>
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z" />
        <line x1="3" y1="3" x2="21" y2="21" stroke="var(--down, #dc2626)" strokeWidth="2.4" />
      </svg>
    </span>
  );
}
