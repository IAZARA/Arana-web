<p align="center">
  <img src=".github/assets/arana-web-banner.png" alt="Banner de Araña Web" width="100%" />
</p>

<h1 align="center">Araña Web</h1>

<p align="center">
  Monitoreo local y configurable de contenido web con extracción, clasificación opcional, revisión humana y exportación a Excel.
</p>

<p align="center">
  <a href="https://github.com/IAZARA/Arana-web/actions/workflows/ci.yml"><img src="https://github.com/IAZARA/Arana-web/actions/workflows/ci.yml/badge.svg?branch=main" alt="Estado de CI" /></a>
  <a href="https://github.com/IAZARA/Arana-web/blob/main/LICENSE"><img src="https://img.shields.io/github/license/IAZARA/Arana-web" alt="Licencia MIT" /></a>
  <a href="https://github.com/IAZARA/Arana-web/blob/main/.github/workflows/ci.yml"><img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" /></a>
  <a href="https://github.com/IAZARA/Arana-web/blob/main/frontend/package.json"><img src="https://img.shields.io/badge/Node.js-20%2B-339933?logo=nodedotjs&logoColor=white" alt="Node.js 20 o posterior" /></a>
  <a href="https://github.com/IAZARA/Arana-web/blob/main/backend/requirements.txt"><img src="https://img.shields.io/badge/FastAPI-0.115.6-009688?logo=fastapi&logoColor=white" alt="FastAPI 0.115.6" /></a>
  <a href="https://github.com/IAZARA/Arana-web/blob/main/frontend/package.json"><img src="https://img.shields.io/badge/React-18.3.1-61DAFB?logo=react&logoColor=0b1f2a" alt="React 18.3.1" /></a>
</p>

Araña Web ayuda a seguir cualquier tema definido por la persona usuaria. Combina consultas configurables, fuentes guardadas y URLs manuales; extrae el contenido, propone datos estructurados y deja la decisión final en una bandeja de revisión humana. La aplicación corre de forma local y conserva sus datos en SQLite.

## Funciones principales

- Consultas configurables por ejecución, sin un tema predeterminado.
- Descubrimiento desde buscadores de noticias, RSS, fuentes guardadas y URLs manuales.
- Extracción de título, fecha, medio, descripción y texto de cada página.
- Clasificación con un proveedor de IA compatible o con el modo local.
- Cola de revisión con edición, aceptación, rechazo y detección de versiones similares.
- Aprendizaje local basado en decisiones humanas para priorizar futuras revisiones.
- Historial de procesos y diagnósticos redactados para no persistir secretos.
- Importación opcional y exportación de resultados aceptados a Excel.

Algunos ejemplos de uso son el seguimiento de tecnología, normativa, mercados, productos, eventos, investigación o menciones de marca.

## Arquitectura

```mermaid
flowchart LR
  A["Consultas, RSS y URLs"] --> B["Descubrimiento y extracción"]
  B --> C["Clasificación opcional"]
  C --> D["SQLite local"]
  D --> E["Revisión humana"]
  E --> F["Aprendizaje local"]
  F --> E
  E --> G["Excel"]
```

- `backend/`: API FastAPI, extracción, clasificación, persistencia, aprendizaje y Excel.
- `frontend/`: interfaz React + Vite para configurar, actualizar, revisar y exportar.
- `.env`: configuración local y credenciales; nunca debe versionarse.
- `exports/`: archivos generados localmente; está excluido de Git.

## Requisitos

- Python 3.12.
- Node.js 20 o posterior.
- Git.
- Opcional: un proveedor de IA compatible con `/chat/completions`.
- Opcional: Crawl4AI y un navegador compatible para extracción avanzada.

## Inicio rápido

Clona el repositorio y entra en el proyecto:

```bash
git clone https://github.com/IAZARA/Arana-web.git
cd arana-web
```

Desde la raíz del repositorio, crea la configuración local:

```powershell
Copy-Item .env.example .env
```

En Linux o macOS:

```bash
cp .env.example .env
```

Levanta el backend en una terminal.

Windows PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Linux o macOS:

```bash
cd backend
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements-dev.txt
./.venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Levanta el frontend en otra terminal:

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Abre estas URLs:

- Aplicación: <http://127.0.0.1:5173>
- Documentación de la API: <http://127.0.0.1:8000/docs>
- Estado local: <http://127.0.0.1:8000/api/health>

## Uso básico

1. En **Actualizar**, escribe una o más consultas sobre el tema que quieras seguir.
2. Agrega fuentes recurrentes o pega URLs puntuales si necesitas ampliar la búsqueda.
3. Ejecuta una actualización y espera a que termine la extracción.
4. Revisa el texto original y corrige los campos propuestos.
5. Acepta o rechaza cada elemento. La aplicación no aprueba contenido automáticamente.
6. Descarga el Excel cuando la cola esté lista.

## Configuración

Las rutas relativas se resuelven desde la raíz del repositorio. Los valores iniciales de [`.env.example`](.env.example) permiten ejecutar la aplicación sin una clave externa.

| Variable | Uso |
| --- | --- |
| `ARANA_WEB_DB_PATH` | Ruta de la base SQLite local. |
| `ARANA_WEB_EXCEL_PATH` | Ruta opcional de un Excel compatible para importar. |
| `ARANA_WEB_AUTO_IMPORT_EXCEL` | Importa ese archivo al iniciar cuando la base está vacía. |
| `AI_PROVIDER` | `local`, `openai-compatible`, `azure-openai-v1` o `azure-openai-legacy`. |
| `AI_MODEL` | Modelo para un proveedor compatible. |
| `AI_BASE_URL` | URL base del proveedor compatible. |
| `AI_API_KEY` | Clave del proveedor; puede quedar vacía en modo local. |
| `AZURE_OPENAI_ENDPOINT` | Endpoint de Azure OpenAI, si corresponde. |
| `AZURE_OPENAI_DEPLOYMENT` | Deployment de Azure OpenAI. |
| `AZURE_OPENAI_API_KEY` | Clave de Azure OpenAI. |
| `CRAWL4AI_ENABLED` | Activa la extracción opcional con Crawl4AI. |
| `CRAWL4AI_CHANNEL` | Canal del navegador, por ejemplo `chrome`. |
| `CRAWL4AI_TIMEOUT_MS` | Tiempo máximo de extracción por URL. |
| `FRONTEND_ORIGIN` | Origen local permitido para la interfaz. |

### IA opcional

El modo local no envía contenido a un proveedor de IA:

```env
AI_PROVIDER=local
```

Para un servicio compatible con OpenAI:

```env
AI_PROVIDER=openai-compatible
AI_BASE_URL=https://api.openai.com/v1
AI_MODEL=nombre-del-modelo
AI_API_KEY=
```

Si configuras un servicio externo, revisa sus políticas de privacidad y tratamiento de datos antes de enviar contenido. La aplicación no muestra nuevamente las claves guardadas y redacta credenciales de los diagnósticos.

### Crawl4AI opcional

El extractor HTML integrado funciona sin dependencias adicionales. Para habilitar Crawl4AI:

```powershell
cd backend
.\.venv\Scripts\python -m pip install -r requirements-crawl4ai.txt
.\.venv\Scripts\python -m playwright install chromium
```

Después define `CRAWL4AI_ENABLED=true` en `.env`.

## Datos y Excel

SQLite guarda los elementos descubiertos, fuentes, decisiones, grupos de versiones, diagnósticos y el modelo local. El Excel de salida es independiente del tema consultado: incluye los registros aceptados y excluye los pendientes o rechazados. La importación inicial es opcional: deja `ARANA_WEB_AUTO_IMPORT_EXCEL=false` para comenzar con una base vacía.

La versión 1 utiliza un esquema temático neutral y un archivo SQLite nuevo. No transforma automáticamente bases o libros de versiones anteriores; consérvalos como respaldo y comienza con la ruta `ARANA_WEB_DB_PATH` incluida en `.env.example`.

Los archivos `.env`, bases locales, exportaciones, registros de ejecución y builds están excluidos mediante `.gitignore`.

## Seguridad y uso responsable

Araña Web está diseñada para uso local. La API no incluye autenticación para una exposición pública.

- Mantén FastAPI enlazado a `127.0.0.1` y no publiques sus puertos directamente en Internet.
- Conserva las claves únicamente en `.env` y verifica `git status` antes de cada commit.
- El backend limita esquemas, redirecciones y tamaño de respuesta, resuelve DNS y bloquea destinos locales o no públicos para reducir riesgos SSRF.
- Las protecciones técnicas no otorgan permiso para recolectar contenido. Respeta `robots.txt`, términos de servicio (ToS), derechos de autor y legislación aplicable.
- Configura consultas específicas, límites de frecuencia (`rate limits`) y pausas adecuadas para no sobrecargar sitios de terceros.
- Verifica siempre la fuente original. La IA y el aprendizaje local priorizan la revisión; no sustituyen el criterio humano.

## Pruebas

Backend:

```bash
cd backend
python -m pytest -q
```

Frontend:

```bash
cd frontend
npm ci
npm test
npm run build
```

La integración continua ejecuta ambas suites y verifica el tamaño del paquete JavaScript en cada `push` y pull request.

## Contribuir

1. Crea una rama para el cambio.
2. Mantén las consultas y ejemplos independientes de un dominio particular.
3. Agrega o actualiza pruebas.
4. Ejecuta las suites del backend y frontend.
5. Abre un pull request con el problema, la solución y la validación realizada.

No incluyas credenciales, bases de datos, exportaciones ni contenido de terceros sin permiso.

## Licencia

Este proyecto se distribuye bajo la [licencia MIT](LICENSE).
