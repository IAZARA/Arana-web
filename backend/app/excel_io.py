from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook

from .db import get_conn, init_db, json_dumps
from .excel_schema import ARTICLE_HEADERS, ENTITY_ALIAS_HEADERS, GEO_HEADERS, SOURCE_HEADERS
from .rules import derive_date_fields


def _cell_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _excel_safe(value: Any) -> Any:
    """Keep untrusted web text from becoming an Excel formula."""

    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def _positive_quantity(value: Any) -> float | None:
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        return None
    return quantity if math.isfinite(quantity) and quantity > 0 else None


def _meaningful_text(value: Any) -> str | None:
    if value is None:
        return None
    clean = str(value).strip()
    if clean.casefold() in {
        "sin dato",
        "sin datos",
        "sin especificar",
        "no especificado",
        "no especificada",
    }:
        return None
    return clean or None


def _sheet_rows(workbook, sheet_name: str) -> list[list[Any]]:
    if sheet_name not in workbook.sheetnames:
        return []
    return [
        [_cell_value(cell) for cell in row]
        for row in workbook[sheet_name].iter_rows(values_only=True)
    ]


def _last_article_number(codes: list[str]) -> int:
    maximum = 0
    for code in codes:
        match = re.search(r"(\d+)$", str(code or ""))
        if match:
            maximum = max(maximum, int(match.group(1)))
    return maximum


def database_has_import(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(*) AS count FROM imported_rows").fetchone()
    return bool(row and row["count"])


def import_workbook(
    path: Path | str,
    db_path: Path | str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"No se encontro el Excel: {path}")

    init_db(db_path)
    workbook = load_workbook(path, data_only=True)
    rows = _sheet_rows(workbook, "Articulos")
    if not rows:
        raise ValueError("El Excel no tiene la hoja Articulos")
    headers = [str(value).strip() if value is not None else "" for value in rows[0]]
    if headers != ARTICLE_HEADERS:
        raise ValueError(
            f"La hoja Articulos debe usar exactamente las {len(ARTICLE_HEADERS)} columnas publicadas"
        )

    with get_conn(db_path) as conn:
        if database_has_import(conn) and not force:
            count = int(conn.execute("SELECT COUNT(*) FROM imported_rows").fetchone()[0])
            return {"imported": False, "reason": "already_imported", "imported_rows": count}

        if force:
            conn.execute("DELETE FROM imported_rows")
            conn.execute("DELETE FROM articles WHERE imported_from_excel = 1")
            conn.execute("DELETE FROM entity_aliases")
            conn.execute("DELETE FROM geo_locations")
            conn.execute("DELETE FROM meta WHERE key = 'local_learning_model'")

        articles_by_code: dict[str, int] = {}
        article_codes: list[str] = []
        imported_count = 0
        for row_order, raw in enumerate(rows[1:], start=2):
            values = list(raw[: len(ARTICLE_HEADERS)])
            if not any(value is not None for value in values):
                continue
            row = {header: _cell_value(values[index]) for index, header in enumerate(ARTICLE_HEADERS)}
            article_code = _meaningful_text(row.get("Articulo_ID"))
            if article_code:
                article_codes.append(article_code)
            article_id = articles_by_code.get(article_code or "")
            if article_id is None:
                article_id = _insert_imported_article(conn, row)
                if article_code:
                    articles_by_code[article_code] = article_id
            else:
                _fill_missing_article_fields(conn, article_id, row)

            conn.execute(
                "INSERT INTO imported_rows(row_order, article_code, article_id, row_json) VALUES (?, ?, ?, ?)",
                (row_order, article_code, article_id, json_dumps(row)),
            )
            imported_count += 1
            _insert_entity_detail(conn, article_id, row)

        _import_entity_aliases(conn, _sheet_rows(workbook, "Alias_Entidades"))
        _import_sources(conn, _sheet_rows(workbook, "Fuentes"))
        _import_geo(conn, _sheet_rows(workbook, "Geografia"))
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('last_article_number', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(_last_article_number(article_codes)),),
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('source_excel_path', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(path),),
        )
        return {
            "imported": True,
            "imported_rows": imported_count,
            "unique_articles": len(articles_by_code)
            + sum(1 for raw in rows[1:] if any(value is not None for value in raw) and not raw[0]),
            "last_article_number": _last_article_number(article_codes),
        }


def _insert_imported_article(conn: sqlite3.Connection, row: dict[str, Any]) -> int:
    conn.execute(
        """
        INSERT INTO articles(
          article_code, title, description, publication_date, media, url, canonical_url,
          country_origin, continent_code, language, category, relevance, frequency, impact,
          keywords, location, status, confidence, imported_from_excel
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'historic', 1, 1)
        """,
        (
            row.get("Articulo_ID"),
            row.get("Titulo") or "Articulo importado",
            row.get("Descripcion"),
            row.get("Fecha_Publicacion"),
            row.get("Fuente"),
            row.get("URL"),
            row.get("URL") or None,
            row.get("Pais_Origen"),
            row.get("Codigo_Continente"),
            row.get("Idioma"),
            row.get("Categoria") or "General",
            row.get("Relevancia") or "Media",
            row.get("Frecuencia") or "Media",
            row.get("Impacto") or "Media",
            row.get("Palabras_Clave"),
            row.get("Ubicacion"),
        ),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _fill_missing_article_fields(
    conn: sqlite3.Connection,
    article_id: int,
    row: dict[str, Any],
) -> None:
    current = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
    if not current:
        return
    mapping = {
        "title": "Titulo",
        "description": "Descripcion",
        "publication_date": "Fecha_Publicacion",
        "media": "Fuente",
        "url": "URL",
        "canonical_url": "URL",
        "country_origin": "Pais_Origen",
        "continent_code": "Codigo_Continente",
        "language": "Idioma",
        "category": "Categoria",
        "relevance": "Relevancia",
        "frequency": "Frecuencia",
        "impact": "Impacto",
        "keywords": "Palabras_Clave",
        "location": "Ubicacion",
    }
    updates = {
        column: row[source]
        for column, source in mapping.items()
        if not current[column] and row.get(source)
    }
    if updates:
        clause = ", ".join(f"{column} = ?" for column in updates)
        conn.execute(
            f"UPDATE articles SET {clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*updates.values(), article_id),
        )


def _insert_entity_detail(conn: sqlite3.Connection, article_id: int, row: dict[str, Any]) -> None:
    if not row.get("Entidad") and not row.get("Tipo_Entidad"):
        return
    conn.execute(
        """
        INSERT INTO entity_details(
          article_id, entity_type, entity_name, quantity, unit, actor, location,
          region, sub_region, country, province, district, alpha2, iso_3166_2,
          geo_country, geo_province, geo_district
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            article_id,
            row.get("Tipo_Entidad"),
            row.get("Entidad"),
            _positive_quantity(row.get("Cantidad")),
            _meaningful_text(row.get("Unidad")),
            row.get("Actor"),
            row.get("Ubicacion_Entidad"),
            row.get("Region"),
            row.get("Subregion"),
            row.get("Pais"),
            row.get("Provincia"),
            row.get("Distrito"),
            row.get("Codigo_Pais"),
            row.get("Codigo_Subdivision"),
            row.get("Geo_Pais"),
            row.get("Geo_Provincia"),
            row.get("Geo_Distrito"),
        ),
    )


def _records(rows: list[list[Any]], expected_headers: list[str]) -> list[dict[str, Any]]:
    if not rows:
        return []
    headers = [str(value).strip() if value is not None else "" for value in rows[0]]
    if headers != expected_headers:
        return []
    return [
        {header: raw[index] if index < len(raw) else None for index, header in enumerate(headers)}
        for raw in rows[1:]
    ]


def _import_entity_aliases(conn: sqlite3.Connection, rows: list[list[Any]]) -> None:
    for row in _records(rows, ENTITY_ALIAS_HEADERS):
        entity_type = _meaningful_text(row.get("Tipo_Entidad"))
        alias = _meaningful_text(row.get("Alias"))
        canonical = _meaningful_text(row.get("Nombre_Canonico")) or alias
        if entity_type and alias and canonical:
            conn.execute(
                """
                INSERT INTO entity_aliases(entity_type, alias, canonical)
                VALUES (?, ?, ?)
                ON CONFLICT(entity_type, alias) DO UPDATE SET canonical = excluded.canonical
                """,
                (entity_type, alias, canonical),
            )


def _import_sources(conn: sqlite3.Connection, rows: list[list[Any]]) -> None:
    for row in _records(rows, SOURCE_HEADERS):
        name = _meaningful_text(row.get("Nombre"))
        url = _meaningful_text(row.get("URL"))
        if not name or not url:
            continue
        enabled = str(row.get("Habilitada") or "true").strip().casefold() not in {"0", "false", "no"}
        try:
            trust = max(0.0, min(1.0, float(row.get("Confianza") or 0.5)))
        except (TypeError, ValueError):
            trust = 0.5
        conn.execute(
            """
            INSERT INTO sources(name, url, enabled, trust_score)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
              name = excluded.name, enabled = excluded.enabled, trust_score = excluded.trust_score
            """,
            (name, url, int(enabled), trust),
        )


def _import_geo(conn: sqlite3.Connection, rows: list[list[Any]]) -> None:
    for row in _records(rows, GEO_HEADERS):
        country = _meaningful_text(row.get("Pais_Origen"))
        if not country:
            continue
        conn.execute(
            """
            INSERT INTO geo_locations(
              country_full, country_origin, alpha2, alpha3, iso_3166_2, continent, region, geo
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(country_origin, alpha2) DO UPDATE SET
              country_full = excluded.country_full,
              alpha3 = excluded.alpha3,
              iso_3166_2 = excluded.iso_3166_2,
              continent = excluded.continent,
              region = excluded.region,
              geo = excluded.geo
            """,
            (
                row.get("Pais_Completo"),
                country,
                row.get("Codigo_Pais"),
                row.get("Codigo_Pais_Alpha3"),
                row.get("Codigo_Subdivision"),
                row.get("Continente"),
                row.get("Region"),
                row.get("Geo"),
            ),
        )


def _eligible_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
          a.*, d.id AS entity_detail_id, d.entity_type, d.entity_name, d.quantity,
          d.unit, d.actor, d.location AS entity_location, d.region, d.sub_region,
          d.country, d.province, d.district, d.alpha2, d.iso_3166_2,
          d.geo_country, d.geo_province, d.geo_district
        FROM articles a
        LEFT JOIN entity_details d ON d.article_id = a.id
        WHERE a.status IN ('historic', 'accepted')
          AND NOT EXISTS (
            SELECT 1
            FROM story_group_members member
            JOIN story_groups story ON story.id = member.group_id
            WHERE member.article_id = a.id
              AND member.is_primary = 0
              AND story.status = 'confirmed'
          )
        ORDER BY a.id, d.id
        """
    ).fetchall()


def _export_row(item: sqlite3.Row) -> dict[str, Any]:
    return {
        "Articulo_ID": item["article_code"],
        "Fecha_Publicacion": item["publication_date"],
        "Titulo": item["title"],
        "Descripcion": item["description"],
        "Fuente": item["media"],
        "URL": item["url"] or item["canonical_url"],
        "Pais_Origen": item["country_origin"],
        "Codigo_Continente": item["continent_code"],
        "Idioma": item["language"],
        "Categoria": item["category"],
        "Relevancia": item["relevance"],
        "Frecuencia": item["frequency"],
        "Impacto": item["impact"],
        "Palabras_Clave": item["keywords"],
        "Ubicacion": item["location"],
        "Tipo_Entidad": item["entity_type"],
        "Entidad": item["entity_name"],
        "Cantidad": item["quantity"],
        "Unidad": item["unit"],
        "Actor": item["actor"],
        "Ubicacion_Entidad": item["entity_location"],
        "Region": item["region"],
        "Subregion": item["sub_region"],
        "Pais": item["country"],
        "Provincia": item["province"],
        "Distrito": item["district"],
        "Codigo_Pais": item["alpha2"],
        "Codigo_Subdivision": item["iso_3166_2"],
        "Geo_Pais": item["geo_country"],
        "Geo_Provincia": item["geo_province"],
        "Geo_Distrito": item["geo_district"],
        **derive_date_fields(item["publication_date"]),
    }


def _append_reference_sheets(workbook: Workbook, conn: sqlite3.Connection) -> None:
    alias_sheet = workbook.create_sheet("Alias_Entidades")
    alias_sheet.append(ENTITY_ALIAS_HEADERS)
    for row in conn.execute(
        "SELECT entity_type, alias, canonical FROM entity_aliases ORDER BY entity_type, alias"
    ):
        alias_sheet.append(
            [_excel_safe(value) for value in (row["entity_type"], row["alias"], row["canonical"])]
        )

    source_sheet = workbook.create_sheet("Fuentes")
    source_sheet.append(SOURCE_HEADERS)
    for row in conn.execute("SELECT name, url, enabled, trust_score FROM sources ORDER BY name"):
        source_sheet.append(
            [_excel_safe(value) for value in (row["name"], row["url"], bool(row["enabled"]), row["trust_score"])]
        )

    geo_sheet = workbook.create_sheet("Geografia")
    geo_sheet.append(GEO_HEADERS)
    for row in conn.execute(
        "SELECT country_full, country_origin, alpha2, alpha3, iso_3166_2, continent, region, geo "
        "FROM geo_locations ORDER BY country_origin"
    ):
        geo_sheet.append([_excel_safe(value) for value in row])


def export_workbook(output_path: Path | str, db_path: Path | str | None = None) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Articulos"
    sheet.append(ARTICLE_HEADERS)
    with get_conn(db_path) as conn:
        for item in _eligible_rows(conn):
            row = _export_row(item)
            sheet.append([_excel_safe(row.get(header)) for header in ARTICLE_HEADERS])
        _append_reference_sheets(workbook, conn)

    for column in sheet.columns:
        width = min(max(len(str(column[0].value or "")) + 2, 12), 42)
        sheet.column_dimensions[column[0].column_letter].width = width
    sheet.freeze_panes = "A2"
    workbook.save(output_path)
    return output_path


def article_rows_for_grid(db_path: Path | str | None = None) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    with get_conn(db_path) as conn:
        for row_number, item in enumerate(_eligible_rows(conn), start=1):
            row = {header: _export_row(item).get(header) for header in ARTICLE_HEADERS}
            row["__row_id"] = f"article-{item['id']}-{item['entity_detail_id'] or row_number}"
            row["__row_number"] = row_number
            rows.append(row)
    return {"columns": ARTICLE_HEADERS, "rows": rows, "total": len(rows)}
