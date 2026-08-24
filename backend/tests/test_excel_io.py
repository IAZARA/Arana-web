from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
import pytest

from app.db import get_conn, init_db
from app.excel_io import _excel_safe, export_workbook, import_workbook
from app.excel_schema import (
    ARTICLE_HEADERS,
    ENTITY_ALIAS_HEADERS,
    GEO_HEADERS,
    SOURCE_HEADERS,
)


def _sample_workbook(path: Path) -> None:
    workbook = Workbook()
    articles = workbook.active
    articles.title = "Articulos"
    articles.append(ARTICLE_HEADERS)
    values = {header: None for header in ARTICLE_HEADERS}
    values.update(
        {
            "Articulo_ID": "AW0000001",
            "Fecha_Publicacion": "2025-01-06 00:00:00",
            "Titulo": "Parque solar amplía su capacidad en Cartagena",
            "Descripcion": "La instalación sumó 150 paneles fotovoltaicos.",
            "Fuente": "Medio Ejemplo",
            "URL": "https://example.com/energia/a",
            "Pais_Origen": "Colombia",
            "Codigo_Continente": "SA",
            "Idioma": "ES",
            "Categoria": "Energia",
            "Relevancia": "Alta",
            "Frecuencia": "Media",
            "Impacto": "Alto",
            "Palabras_Clave": "energia solar, paneles",
            "Ubicacion": "Cartagena",
            "Tipo_Entidad": "Infraestructura",
            "Entidad": "Panel solar",
            "Cantidad": 150,
            "Unidad": "unidades",
            "Actor": "Empresa de energia",
            "Ubicacion_Entidad": "Puerto de Cartagena",
            "Region": "America",
            "Subregion": "America del Sur",
            "Pais": "Colombia",
            "Provincia": "Bolivar",
            "Distrito": "Cartagena",
            "Codigo_Pais": "CO",
            "Codigo_Subdivision": "CO-BOL",
            "Geo_Pais": "4.5709, -74.2973",
        }
    )
    articles.append([values[header] for header in ARTICLE_HEADERS])

    aliases = workbook.create_sheet("Alias_Entidades")
    aliases.append(ENTITY_ALIAS_HEADERS)
    aliases.append(["Infraestructura", "panel fotovoltaico", "Panel solar"])

    sources = workbook.create_sheet("Fuentes")
    sources.append(SOURCE_HEADERS)
    sources.append(["Medio Ejemplo", "https://example.com", True, 0.75])

    geography = workbook.create_sheet("Geografia")
    geography.append(GEO_HEADERS)
    geography.append(
        [
            "Republica de Colombia",
            "Colombia",
            "CO",
            "COL",
            "CO-BOL",
            "America",
            "America del Sur",
            "4.5709, -74.2973",
        ]
    )
    workbook.save(path)


def test_import_and_export_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "source.xlsx"
    db = tmp_path / "arana-web.sqlite3"
    output = tmp_path / "export.xlsx"
    _sample_workbook(source)
    init_db(db)

    result = import_workbook(source, db)

    assert result == {
        "imported": True,
        "imported_rows": 1,
        "unique_articles": 1,
        "last_article_number": 1,
    }
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM entity_details").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM entity_aliases").fetchone()[0] == 1
        imported_link = conn.execute(
            "SELECT article_id FROM imported_rows WHERE row_order = 2"
        ).fetchone()["article_id"]
    assert imported_link is not None

    export_workbook(output, db)
    exported = load_workbook(output, read_only=True)
    headers = list(next(exported["Articulos"].iter_rows(values_only=True)))
    assert headers == ARTICLE_HEADERS
    assert exported["Articulos"].max_row == 2
    assert exported["Alias_Entidades"].max_row == 2


def test_force_import_invalidates_the_learning_model(tmp_path: Path) -> None:
    source = tmp_path / "source.xlsx"
    db = tmp_path / "arana-web.sqlite3"
    _sample_workbook(source)
    init_db(db)
    import_workbook(source, db)
    with get_conn(db) as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('local_learning_model', '{\"version\": \"stale\"}')"
        )

    import_workbook(source, db, force=True)

    with get_conn(db) as conn:
        model = conn.execute(
            "SELECT value FROM meta WHERE key = 'local_learning_model'"
        ).fetchone()
    assert model is None


def test_untrusted_excel_text_cannot_become_a_formula() -> None:
    assert _excel_safe('=HYPERLINK("https://example.com")') == "'=HYPERLINK(\"https://example.com\")"
    assert _excel_safe("  +SUM(1,2)") == "'  +SUM(1,2)"
    assert _excel_safe("Titulo seguro") == "Titulo seguro"


def test_reference_sheets_escape_untrusted_formula_text(tmp_path: Path) -> None:
    db = tmp_path / "arana-web.sqlite3"
    output = tmp_path / "export.xlsx"
    init_db(db)
    with get_conn(db) as conn:
        conn.execute(
            "INSERT INTO entity_aliases(entity_type, alias, canonical) VALUES (?, ?, ?)",
            ("=1+1", "alias", "canonico"),
        )
        conn.execute(
            "INSERT INTO sources(name, url) VALUES (?, ?)",
            ("+SUM(1,2)", "https://example.com/feed"),
        )
        conn.execute(
            "INSERT INTO geo_locations(country_full, country_origin, alpha2) VALUES (?, ?, ?)",
            ("@SUM(1,2)", "Pais de prueba", "XX"),
        )

    export_workbook(output, db)
    exported = load_workbook(output, data_only=False)

    assert exported["Alias_Entidades"]["A2"].value == "'=1+1"
    assert exported["Fuentes"]["A2"].value == "'+SUM(1,2)"
    assert exported["Geografia"]["A2"].value == "'@SUM(1,2)"


def test_invalid_force_import_does_not_delete_existing_data(tmp_path: Path) -> None:
    source = tmp_path / "source.xlsx"
    invalid = tmp_path / "invalid.xlsx"
    db = tmp_path / "arana-web.sqlite3"
    _sample_workbook(source)
    init_db(db)
    import_workbook(source, db)
    workbook = Workbook()
    workbook.active.title = "Otra hoja"
    workbook.save(invalid)

    with pytest.raises(ValueError):
        import_workbook(invalid, db, force=True)

    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM imported_rows").fetchone()[0] == 1
