import { CheckSquare, Copy, ExternalLink, Square } from "lucide-react";

function percentage(value) {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? Math.round(numeric * 100) : null;
}

function groupFor(row) {
  return row.story_group ?? (row.story_group_id ? {
    id: row.story_group_id,
    status: row.story_group_status,
    member_count: row.story_group_member_count ?? (row.duplicate_count === null || row.duplicate_count === undefined ? 2 : Number(row.duplicate_count) + 1),
    max_similarity: row.max_similarity ?? row.story_group_similarity,
  } : null);
}

export function ReviewCards({ rows, selectedIds, onToggle, onOpen, selectable = false }) {
  return (
    <div className="review-card-list" aria-label="Noticias">
      {rows.map((row) => {
        const checked = selectedIds.has(row.id);
        const group = groupFor(row);
        return (
          <article className={checked ? "review-card is-selected" : "review-card"} key={row.id}>
            <div className="review-card-topline">
              {selectable && (
                <label className="review-select-control">
                  <input type="checkbox" checked={checked} onChange={() => onToggle(row.id)} />
                  {checked ? <CheckSquare size={18} /> : <Square size={18} />}
                  <span className="sr-only">Seleccionar {row.title}</span>
                </label>
              )}
              <span className={`badge badge-${row.status}`}>{row.status === "pending" ? "Pendiente" : row.status === "accepted" ? "Aceptada" : "Rechazada"}</span>
              {group && (
                <span className="duplicate-chip">
                  <Copy size={13} /> {group.member_count ?? 2} versiones
                  {percentage(group.max_similarity) !== null && ` · ${percentage(group.max_similarity)}%`}
                </span>
              )}
            </div>
            <button type="button" className="review-card-main" onClick={() => onOpen(row)}>
              <strong>{row.title}</strong>
              <span>{[row.media, row.publication_date, row.country_origin].filter(Boolean).join(" · ") || "Sin metadatos"}</span>
            </button>
            <div className="review-card-signals">
              <span><small>Confianza IA</small><strong>{percentage(row.confidence) ?? 0}%</strong></span>
              <span><small>Afinidad</small><strong>{percentage(row.learning_score) ?? "—"}{percentage(row.learning_score) !== null ? "%" : ""}</strong></span>
              <button type="button" onClick={() => onOpen(row)}>Abrir detalle <ExternalLink size={14} /></button>
            </div>
          </article>
        );
      })}
    </div>
  );
}

export function BulkReviewBar({ selectedCount, duplicateReady, onReject, onConfirmDuplicates, onClear, busy = false }) {
  if (!selectedCount) return null;
  return (
    <div className="bulk-review-bar" role="region" aria-label="Acciones sobre selección">
      <div><CheckSquare size={18} /><strong>{selectedCount}</strong><span>seleccionadas</span></div>
      <p>La selección múltiple solo permite un rechazo común o confirmar un grupo duplicado.</p>
      <div>
        <button type="button" onClick={onClear} disabled={busy}>Cancelar selección</button>
        <button type="button" className="bulk-reject" onClick={onReject} disabled={busy}>Rechazar selección</button>
        <button type="button" className="primary" onClick={onConfirmDuplicates} disabled={busy || !duplicateReady} title={duplicateReady ? "Confirmar grupo duplicado" : "Seleccioná noticias del mismo grupo duplicado"}>
          <Copy size={16} /> Confirmar duplicados
        </button>
      </div>
    </div>
  );
}
