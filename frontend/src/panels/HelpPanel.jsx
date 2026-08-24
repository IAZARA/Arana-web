import { BookOpenText, Bot, Check, Copy, FileSpreadsheet, Filter, Globe2, RefreshCw, ShieldCheck, Workflow, X } from "lucide-react";
import docFeedbackLoop from "../assets/documentation/doc-feedback-loop.png";
import docFlowPipeline from "../assets/documentation/doc-flow-pipeline.png";

const FLOW = [
  { icon: RefreshCw, title: "1. Actualizar", text: "Descubre enlaces, extrae el contenido y registra cada etapa por URL." },
  { icon: Filter, title: "2. Priorizar", text: "Filtra, ordena y agrupa versiones similares sin eliminar noticias." },
  { icon: Check, title: "3. Revisar", text: "La aceptación es individual. El rechazo por lote exige un motivo común." },
  { icon: FileSpreadsheet, title: "4. Exportar", text: "Solo el histórico y las noticias aceptadas llegan al Excel final." },
];

export default function HelpPanel({ health, stats }) {
  return (
    <section className="panel docs-panel help-v1">
      <div className="docs-hero">
        <div className="docs-hero-copy">
          <span className="docs-kicker"><BookOpenText size={16} /> Manual de Araña Web</span>
          <h2>Una cola clara para decidir mejor</h2>
          <p>Araña Web organiza contenido, explica cada actualización y mantiene la decisión final en manos humanas.</p>
          <div className="docs-hero-meta">
            <div className="doc-mini-stat"><ShieldCheck size={18} /><span>Estado</span><strong>{health?.ok ? "Operativo" : "Sin conexión"}</strong><small>Servidor local</small></div>
            <div className="doc-mini-stat"><Filter size={18} /><span>Por revisar</span><strong>{stats?.pending ?? 0}</strong><small>Artículos pendientes</small></div>
            <div className="doc-mini-stat"><Bot size={18} /><span>Clasificación</span><strong>{health?.ai_configured ? "IA activa" : "Reglas locales"}</strong><small>Siempre revisable</small></div>
          </div>
        </div>
        <figure className="docs-hero-visual"><img src={docFlowPipeline} alt="Flujo visual desde fuentes hasta la base exportada" loading="lazy" /></figure>
      </div>

      <section className="docs-section">
        <div className="docs-section-head"><span><Workflow size={18} /> Rutina recomendada</span><h3>De la web a una decisión trazable</h3><p>La interfaz muestra el próximo paso y deja visible por qué cada elemento está en la cola.</p></div>
        <div className="docs-step-grid">
          {FLOW.map(({ icon: Icon, title, text }) => <article className="docs-step-card" key={title}><Icon size={22} /><strong>{title}</strong><p>{text}</p></article>)}
        </div>
      </section>

      <section className="docs-section">
        <div className="docs-prose">
          <div className="docs-section-head"><span><Bot size={18} /> Señales de prioridad</span><h3>Confianza IA y afinidad temática no son una aprobación</h3><p>Usalas para ordenar el trabajo. Abrí la fuente, contrastá el texto y corregí los campos antes de aceptar.</p></div>
          <div className="docs-model-list">
            <div className="docs-model-item"><strong>Filtros combinables</strong><p>Fecha, país, entidad, fuente, confianza, afinidad y posibles duplicados.</p></div>
            <div className="docs-model-item"><strong>Vistas guardadas</strong><p>Guardá combinaciones frecuentes en esta PC para recuperarlas con un clic.</p></div>
            <div className="docs-model-item"><strong>Detalle bajo demanda</strong><p>El texto completo se descarga solo cuando abrís una noticia.</p></div>
          </div>
        </div>
      </section>

      <section className="docs-visual-split feedback">
        <div className="docs-prose">
          <div className="docs-section-head"><span><Copy size={18} /> Versiones similares</span><h3>Confirmar duplicados de forma segura</h3><p>El sistema propone un artículo principal y muestra medio, fecha y similitud de las versiones relacionadas.</p></div>
          <ol className="docs-checklist">
            <li>Compará títulos, medios y fechas.</li>
            <li>Confirmá solo cuando relatan el mismo hecho.</li>
            <li>Las copias reciben el motivo <code>duplicate</code>.</li>
            <li>Ese descarte no penaliza fuentes ni entrena negativamente al modelo.</li>
          </ol>
          <div className="docs-signal-row"><span><Check size={15} /> Aceptación individual</span><span><X size={15} /> Rechazo por lote con motivo</span><span><Globe2 size={15} /> Todo queda local</span></div>
        </div>
        <figure className="docs-image-panel"><img src={docFeedbackLoop} alt="Ciclo de revisión y aprendizaje humano" loading="lazy" /></figure>
      </section>
    </section>
  );
}
