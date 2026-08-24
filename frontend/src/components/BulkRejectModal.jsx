import { useEffect, useRef, useState } from "react";
import { CircleAlert, RefreshCw, X } from "lucide-react";

export function BulkRejectModal({ count, busy, error, onClose, onConfirm }) {
  const [reason, setReason] = useState("");
  const inputRef = useRef(null);
  const modalRef = useRef(null);
  const busyRef = useRef(busy);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    busyRef.current = busy;
    onCloseRef.current = onClose;
  }, [busy, onClose]);

  useEffect(() => {
    const previousFocus = document.activeElement;
    const focusId = window.requestAnimationFrame(() => inputRef.current?.focus());
    function handleKeyDown(event) {
      if (event.key === "Escape" && !busyRef.current) {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !modalRef.current) return;
      const focusable = [...modalRef.current.querySelectorAll('button:not(:disabled), textarea:not(:disabled), input:not(:disabled), select:not(:disabled), a[href]')];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.cancelAnimationFrame(focusId);
      document.removeEventListener("keydown", handleKeyDown);
      previousFocus?.focus?.();
    };
  }, []);

  return (
    <div className="decision-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <section className="decision-modal reject bulk-reject-modal" role="dialog" aria-modal="true" aria-labelledby="bulk-reject-title" ref={modalRef}>
        <header>
          <div className="decision-modal-icon"><X size={23} /></div>
          <div><span>Acción por lote</span><h2 id="bulk-reject-title">Rechazar {count} noticias</h2></div>
          <button type="button" onClick={onClose} disabled={busy} aria-label="Cerrar"><X size={18} /></button>
        </header>
        <form onSubmit={(event) => { event.preventDefault(); if (reason.trim()) onConfirm(reason.trim()); }}>
          <p>El mismo motivo quedará registrado en todas. Revisá la selección antes de confirmar.</p>
          <label><span>Motivo común del rechazo</span><textarea ref={inputRef} value={reason} onChange={(event) => setReason(event.target.value)} required placeholder="Ej. contenido fuera de los temas configurados" /></label>
          {error && <div className="decision-modal-error" role="alert"><CircleAlert size={16} /> {error}</div>}
          <footer>
            <button type="button" onClick={onClose} disabled={busy}>Cancelar</button>
            <button type="submit" className="confirm-reject" disabled={busy || !reason.trim()}>{busy ? <RefreshCw className="spin" size={16} /> : <X size={16} />}{busy ? "Guardando" : "Confirmar rechazo"}</button>
          </footer>
        </form>
      </section>
    </div>
  );
}
