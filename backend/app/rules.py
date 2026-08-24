from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from collections import Counter
from typing import Any

MONTHS_ES = [
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]


def strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", strip_accents(value).lower()).strip()


def query_parts(query: str) -> tuple[bool, list[str]]:
    """Split a query into an exact quoted phrase or unordered required terms."""

    clean = " ".join(str(query).split())
    quoted = len(clean) >= 2 and clean[0] == clean[-1] and clean[0] in {"\"", "'"}
    content = clean[1:-1].strip() if quoted else clean
    if not content:
        return quoted, []
    if quoted:
        return True, [content]
    return False, re.findall(r"\w+", content, flags=re.UNICODE)


def clean_queries(queries: Iterable[str] | None) -> list[str]:
    """Normalize an execution's search terms without storing global topic state."""

    if queries is None:
        return []
    values = [queries] if isinstance(queries, str) else queries
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        clean = " ".join(str(raw).split())
        quoted, parts = query_parts(clean)
        key = f"{'phrase' if quoted else 'terms'}:{' '.join(normalize_text(part) for part in parts)}"
        if not parts or key in seen:
            continue
        seen.add(key)
        cleaned.append(clean)
    return cleaned


def keyword_match(text: str, queries: Iterable[str] | None = None) -> bool:
    """Match one query: quoted phrases exactly, unquoted words in any order."""

    normalized = normalize_text(text)
    if not normalized:
        return False
    for query in clean_queries(queries):
        quoted, parts = query_parts(query)
        terms = [normalize_text(part) for part in parts if normalize_text(part)]
        if quoted and terms and re.search(rf"(?<!\w){re.escape(terms[0])}(?!\w)", normalized):
            return True
        if not quoted and terms and all(
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized) for term in terms
        ):
            return True
    return False


def split_keywords(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in re.split(r"[,;|]", raw) if part.strip()]


def derive_date_fields(date_text: str | None) -> dict[str, Any]:
    from datetime import date, datetime

    parsed: date | None = None
    if date_text:
        raw = str(date_text).strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                parsed = datetime.strptime(raw[:19], fmt).date()
                break
            except ValueError:
                continue
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
            except ValueError:
                parsed = None
    if parsed is None:
        return {
            "Fecha": None,
            "Dia": None,
            "Semana": None,
            "Quincena": None,
            "Mes_Largo": None,
            "Trimestre": None,
            "Año": None,
        }

    return {
        "Fecha": parsed.isoformat(),
        "Dia": parsed.day,
        "Semana": parsed.isocalendar().week,
        "Quincena": 1 if parsed.day <= 15 else 2,
        "Mes_Largo": MONTHS_ES[parsed.month - 1],
        "Trimestre": f"T{((parsed.month - 1) // 3) + 1}",
        "Año": parsed.year,
    }


def next_article_code(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_article_number'").fetchone()
    last_number = int(row["value"]) if row else 0
    next_number = last_number + 1
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('last_article_number', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(next_number),),
    )
    return f"A{next_number:07d}"


def detect_country(conn: sqlite3.Connection, text: str, fallback: str | None = None) -> dict[str, str | None]:
    normalized = normalize_text(text)
    rows = conn.execute(
        "SELECT country_origin, country_full, alpha2, iso_3166_2, continent, region, geo FROM geo_locations"
    ).fetchall()

    def payload(row: sqlite3.Row) -> dict[str, str | None]:
        region_text = normalize_text(f"{row['continent'] or ''} {row['region'] or ''}")
        continent_code = next(
            (
                code
                for code, markers in (
                    ("SA", ("america del sur", "south america", "sudamerica")),
                    ("NA", ("america del norte", "north america", "america central", "caribe")),
                    ("EU", ("europa", "europe")),
                    ("AS", ("asia",)),
                    ("AF", ("africa",)),
                    ("OC", ("oceania", "oceanía")),
                    ("AN", ("antart", "antarct")),
                )
                if any(marker in region_text for marker in markers)
            ),
            None,
        )
        return {
            "country_origin": row["country_origin"],
            "continent_code": continent_code,
            "region": row["continent"],
            "sub_region": row["region"],
            "country": row["country_origin"],
            "alpha2": row["alpha2"],
            "iso_3166_2": row["iso_3166_2"],
            "geo_country": row["geo"],
        }

    if fallback:
        normalized_fallback = normalize_text(fallback)
        for row in rows:
            candidates = [row["country_origin"], row["country_full"]]
            if any(candidate and normalize_text(candidate) == normalized_fallback for candidate in candidates):
                return payload(row)

    for row in rows:
        candidates = [row["country_origin"], row["country_full"]]
        if any(candidate and normalize_text(candidate) in normalized for candidate in candidates):
            return payload(row)

    if fallback:
        return {
            "country_origin": fallback,
            "continent_code": None,
            "region": None,
            "sub_region": None,
            "country": fallback,
            "alpha2": None,
            "iso_3166_2": None,
            "geo_country": None,
        }
    return {
        "country_origin": "Sin especificar",
        "continent_code": None,
        "region": None,
        "sub_region": None,
        "country": "Sin especificar",
        "alpha2": None,
        "iso_3166_2": None,
        "geo_country": None,
    }


def detect_language(text: str, url: str | None = None) -> str:
    normalized = normalize_text(text)
    host = (url or "").lower()
    if ".br" in host or ".pt" in host:
        return "PT"
    if any(suffix in host for suffix in (".uk", ".us", ".au", ".nz")):
        return "EN"
    padded = f" {normalized} "
    portuguese_hints = (
        " foram ",
        " nao ",
        " uma ",
        " os ",
        " dos ",
        " das ",
        " com ",
        " tambem ",
        " pela ",
        " pelos ",
    )
    spanish_hints = (
        " fueron ",
        " una ",
        " un ",
        " la ",
        " el ",
        " los ",
        " las ",
        " del ",
        " con ",
        " tambien ",
        " desde ",
    )
    english_hints = (
        " the ",
        " and ",
        " with ",
        " for ",
        " was ",
        " were ",
        " from ",
        " this ",
        " that ",
    )
    portuguese_score = sum(hint in padded for hint in portuguese_hints)
    spanish_score = sum(hint in padded for hint in spanish_hints)
    english_score = sum(hint in padded for hint in english_hints)
    scores = {"PT": portuguese_score, "ES": spanish_score, "EN": english_score}
    language, score = max(scores.items(), key=lambda item: item[1])
    return language if score else "UN"


QUANTITY_PATTERN = re.compile(
    r"(?P<num>(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?))\s*"
    r"(?P<unit>kg|kilos?|kilogramos?|g|gr|gramos?|pastillas?|dosis|frascos?|ampollas?|unidades|tabletas|comprimidos|porciones?|porções?|porcoes?|tabletes?|litros?|ml|bolsas?|envoltorios?)",
    re.IGNORECASE,
)


def _parse_localized_number(raw: str) -> float:
    separators = [index for index, char in enumerate(raw) if char in ".,"]
    if not separators:
        return float(raw)
    if len(separators) == 1:
        separator = raw[separators[0]]
        decimals = len(raw) - separators[0] - 1
        normalized = raw.replace(separator, "") if decimals == 3 else raw.replace(separator, ".")
        return float(normalized)

    last_separator = separators[-1]
    decimal_digits = len(raw) - last_separator - 1
    parts = re.split(r"[.,]", raw)
    if decimal_digits == 3 and all(len(part) == 3 for part in parts[1:]):
        return float(raw.replace(".", "").replace(",", ""))
    integer_part = re.sub(r"[.,]", "", raw[:last_separator])
    fractional_part = raw[last_separator + 1 :]
    return float(f"{integer_part}.{fractional_part}")


def _quantity_matches(text: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for match in QUANTITY_PATTERN.finditer(text or ""):
        number = _parse_localized_number(match.group("num"))
        if number <= 0:
            continue
        unit = match.group("unit").strip()
        normalized_unit = {
            "g": "Gramos",
            "gr": "Gramos",
            "gramo": "Gramos",
            "gramos": "Gramos",
            "kg": "KG",
            "kilo": "KG",
            "kilos": "KG",
            "kilogramo": "KG",
            "kilogramos": "KG",
        }.get(normalize_text(unit), unit.capitalize())
        results.append({"quantity": number, "unit": normalized_unit, "start": match.start(), "end": match.end()})
    return results


def extract_quantities(text: str) -> list[tuple[float, str]]:
    return [(float(item["quantity"]), str(item["unit"])) for item in _quantity_matches(text)]


def feedback_weight(accepted: int, rejected: int) -> float:
    total = accepted + rejected
    if total == 0:
        return 0
    return round((accepted - rejected) / total, 4)


def summarize_feedback(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT kind, key, accepted_count, rejected_count, weight FROM feedback_stats ORDER BY ABS(weight) DESC, key LIMIT 100"
    ).fetchall()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["kind"], []).append(dict(row))
    return grouped


def update_feedback_counter(
    conn: sqlite3.Connection,
    kind: str,
    key: str,
    accepted: bool,
    delta: int = 1,
) -> None:
    if not key or delta == 0:
        return
    if delta not in {-1, 1}:
        raise ValueError("delta debe ser -1 o 1")
    current = conn.execute(
        "SELECT accepted_count, rejected_count FROM feedback_stats WHERE kind = ? AND key = ?",
        (kind, key),
    ).fetchone()
    accepted_count = int(current["accepted_count"]) if current else 0
    rejected_count = int(current["rejected_count"]) if current else 0
    if accepted:
        accepted_count = max(0, accepted_count + delta)
    else:
        rejected_count = max(0, rejected_count + delta)
    if accepted_count + rejected_count == 0:
        conn.execute("DELETE FROM feedback_stats WHERE kind = ? AND key = ?", (kind, key))
        return
    conn.execute(
        """
        INSERT INTO feedback_stats(kind, key, accepted_count, rejected_count, weight)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(kind, key) DO UPDATE SET
          accepted_count = excluded.accepted_count,
          rejected_count = excluded.rejected_count,
          weight = excluded.weight
        """,
        (kind, key, accepted_count, rejected_count, feedback_weight(accepted_count, rejected_count)),
    )


def common_keywords_from_rows(rows: list[dict[str, Any]]) -> list[str]:
    counter: Counter[str] = Counter()
    for row in rows:
        counter.update(split_keywords(row.get("keywords")))
    return [keyword for keyword, _ in counter.most_common(12)]
