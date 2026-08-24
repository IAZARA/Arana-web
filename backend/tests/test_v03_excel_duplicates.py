from __future__ import annotations

import json
from pathlib import Path

from openpyxl import load_workbook

from app.db import get_conn, init_db
from app.excel_io import export_workbook
from app.excel_schema import ARTICLE_HEADERS


def _insert_article(
    conn,
    *,
    code: str | None,
    title: str,
    status: str,
    imported_from_excel: int,
) -> int:
    conn.execute(
        """
        INSERT INTO articles(article_code, title, status, imported_from_excel)
        VALUES (?, ?, ?, ?)
        """,
        (code, title, status, imported_from_excel),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _imported_row(code: str | None, title: str) -> str:
    values = {header: None for header in ARTICLE_HEADERS}
    values["Articulo_ID"] = code
    values["Titulo"] = title
    return json.dumps(values)


def _confirmed_group(conn, primary_id: int, copy_id: int) -> None:
    conn.execute(
        """
        INSERT INTO story_groups(primary_article_id, status, max_similarity, confirmed_by, confirmed_at)
        VALUES (?, 'confirmed', 0.97, 'Ana', CURRENT_TIMESTAMP)
        """,
        (primary_id,),
    )
    group_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.executemany(
        """
        INSERT INTO story_group_members(group_id, article_id, similarity, is_primary)
        VALUES (?, ?, ?, ?)
        """,
        [
            (group_id, primary_id, 1.0, 1),
            (group_id, copy_id, 0.97, 0),
        ],
    )


def test_confirmed_copies_are_excluded_from_historic_and_accepted_excel_rows(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "excel-duplicates.sqlite3"
    output_path = tmp_path / "export.xlsx"
    init_db(db_path)
    with get_conn(db_path) as conn:
        historic_primary_id = _insert_article(
            conn,
            code="H-PRIMARY",
            title="Historica principal",
            status="historic",
            imported_from_excel=1,
        )
        historic_copy_id = _insert_article(
            conn,
            code="H-COPY",
            title="Historica copia confirmada",
            status="historic",
            imported_from_excel=1,
        )
        conn.executemany(
            "INSERT INTO imported_rows(row_order, article_code, article_id, row_json) VALUES (?, ?, ?, ?)",
            [
                (1, "H-PRIMARY", historic_primary_id, _imported_row("H-PRIMARY", "Historica principal")),
                (2, "H-COPY", historic_copy_id, _imported_row("H-COPY", "Historica copia confirmada")),
            ],
        )
        _confirmed_group(conn, historic_primary_id, historic_copy_id)

        null_primary_id = _insert_article(
            conn,
            code=None,
            title="Historica sin codigo principal",
            status="historic",
            imported_from_excel=1,
        )
        null_copy_id = _insert_article(
            conn,
            code=None,
            title="Historica sin codigo copia confirmada",
            status="historic",
            imported_from_excel=1,
        )
        conn.executemany(
            "INSERT INTO imported_rows(row_order, article_code, article_id, row_json) VALUES (?, NULL, ?, ?)",
            [
                (3, null_primary_id, _imported_row(None, "Historica sin codigo principal")),
                (4, null_copy_id, _imported_row(None, "Historica sin codigo copia confirmada")),
            ],
        )
        _confirmed_group(conn, null_primary_id, null_copy_id)

        accepted_primary_id = _insert_article(
            conn,
            code="A-PRIMARY",
            title="Aceptada principal",
            status="accepted",
            imported_from_excel=0,
        )
        accepted_copy_id = _insert_article(
            conn,
            code="A-COPY",
            title="Aceptada copia confirmada",
            status="accepted",
            imported_from_excel=0,
        )
        _confirmed_group(conn, accepted_primary_id, accepted_copy_id)

        _insert_article(
            conn,
            code="A-UNRELATED",
            title="Aceptada sin grupo",
            status="accepted",
            imported_from_excel=0,
        )

    export_workbook(output_path, db_path)

    workbook = load_workbook(output_path, read_only=True)
    rows = list(workbook["Articulos"].iter_rows(values_only=True))
    title_index = ARTICLE_HEADERS.index("Titulo")
    exported_titles = [row[title_index] for row in rows[1:]]
    assert exported_titles == [
        "Historica principal",
        "Historica sin codigo principal",
        "Aceptada principal",
        "Aceptada sin grupo",
    ]
    assert "Historica copia confirmada" not in exported_titles
    assert "Historica sin codigo copia confirmada" not in exported_titles
    assert "Aceptada copia confirmada" not in exported_titles
