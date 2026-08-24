import { Check, Copy, ExternalLink, RefreshCw } from "lucide-react";

function percent(value) {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? `${Math.round(numeric * 100)}%` : "—";
}

export function DuplicateGroupCard({ group, onConfirm, busy = false, disabledReason = "" }) {
  if (!group) return null;
  const members = group.members ?? [];
  const confirmed = group.status === "confirmed";
  return (
    <section className={confirmed ? "duplicate-group-card is-confirmed" : "duplicate-group-card"} aria-label="Posibles versiones de la noticia">
      <header>
        <span><Copy size={17} /> {confirmed ? "Grupo duplicado confirmado" : "Posibles versiones de la misma noticia"}</span>
        <strong>{group.member_count ?? members.length} versiones</strong>
      </header>
      <p>{confirmed ? "Las copias quedaron descartadas como duplicadas sin afectar el aprendizaje ni la confianza de sus fuentes." : "Compará medio, fecha y similitud. Ninguna versión se descarta hasta que confirmes."}</p>
      <ol>
        {members.map((member) => (
          <li key={member.id}>
            <div>
              <strong>{member.title}</strong>
              <span>{[member.media, member.publication_date].filter(Boolean).join(" · ")}</span>
            </div>
            <span className={member.is_primary ? "group-primary" : "group-similarity"}>
              {member.is_primary ? "Principal" : percent(member.similarity)}
            </span>
            {(member.canonical_url || member.url) && <a href={member.canonical_url || member.url} target="_blank" rel="noreferrer" aria-label={`Abrir fuente de ${member.title}`}><ExternalLink size={15} /></a>}
          </li>
        ))}
      </ol>
      {!confirmed && <>
        {disabledReason && <span className="duplicate-confirm-warning" role="status">{disabledReason}</span>}
        <button type="button" className="confirm-duplicate" onClick={onConfirm} disabled={busy || Boolean(disabledReason)} title={disabledReason || undefined}>
          {busy ? <RefreshCw className="spin" size={16} /> : <Check size={16} />}
          {busy ? "Confirmando" : "Confirmar grupo y descartar copias"}
        </button>
      </>}
    </section>
  );
}
