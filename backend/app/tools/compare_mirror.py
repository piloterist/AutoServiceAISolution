"""Сверка рабочей базы (Timeweb) и локального зеркала: строки по таблицам и файлы.

    python -m app.tools.compare_mirror     # в контейнере зеркала: docker compose run --rm compare

Рабочая база только ЧИТАЕТСЯ. Зеркало отстаёт до 10 минут, поэтому у таблиц с временем создания
(created_at) в рабочей базе считаются строки, созданные не позже времени последнего обновления
зеркала: так сравнение честное. Таблицы без такого поля (редактируемые справочники) сравниваются
как есть, небольшая разница в них может быть просто отставанием.

Файлы: кадры боксов и фото заявок, на которые ссылается база зеркала, должны лежать на локальном
диске (STORAGE_LOCAL_DIR). Итог: OK или список расхождений; код выхода 1 при расхождениях.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import psycopg

from app.core.config import get_settings
from app.core.mirror import read_status
from app.services import file_store

LEAD_PHOTO_PREFIX = "/api/leads/"
SKIP_TABLES = {"alembic_version"}


def _url(raw: str) -> str:
    return raw.replace("postgresql+psycopg", "postgresql", 1)


def _tables(conn: psycopg.Connection) -> dict[str, bool]:
    """{таблица: есть ли created_at}."""
    rows = conn.execute(
        "select t.table_name, bool_or(c.column_name = 'created_at') "
        "from information_schema.tables t left join information_schema.columns c "
        "on c.table_schema = t.table_schema and c.table_name = t.table_name "
        "where t.table_schema = 'public' and t.table_type = 'BASE TABLE' group by 1 order by 1"
    ).fetchall()
    return {name: bool(has) for name, has in rows}


def compare_rows(
    source: psycopg.Connection, mirror: psycopg.Connection, until: datetime | None
) -> list[dict]:
    mirror_tables = _tables(mirror)
    report = []
    for table, has_created in _tables(source).items():
        if table in SKIP_TABLES:
            continue
        if table not in mirror_tables:
            report.append({"table": table, "source": None, "mirror": None, "note": "нет в зеркале"})
            continue
        where, params = "", ()
        if has_created and until is not None:
            where, params = " where created_at <= %s", (until,)
        cloud = source.execute(f'select count(*) from "{table}"{where}', params).fetchone()[0]
        local = mirror.execute(f'select count(*) from "{table}"{where}', params).fetchone()[0]
        report.append(
            {
                "table": table,
                "source": cloud,
                "mirror": local,
                "exact": has_created and until is not None,
                "diff": local - cloud,
            }
        )
    return report


def compare_files(mirror: psycopg.Connection) -> dict:
    refs: dict[str, list[str]] = {"bays": [], "leads": []}
    for (path,) in mirror.execute(
        "select snapshot_path from bay_events where snapshot_path is not null"
    ):
        refs["bays"].append(path)
    for _lead_id, photos in mirror.execute(
        "select id, photos from website_leads where photos is not null"
    ):
        for item in photos or []:
            if item.startswith(LEAD_PHOTO_PREFIX):
                tail = item.removeprefix(LEAD_PHOTO_PREFIX).replace("/photos/", "/", 1)
                refs["leads"].append(f"disk:/Leads/{tail}")
    result = {}
    for kind, paths in refs.items():
        missing = [p for p in paths if not file_store.has_local(p)]
        result[kind] = {"expected": len(paths), "missing": len(missing), "examples": missing[:5]}
    root = get_settings().storage_local_dir
    result["calls_files_on_disk"] = (
        sum(1 for _ in Path(root).glob("Calls/**/*") if _.is_file()) if root else None
    )
    return result


def main() -> int:
    source_url = os.environ.get("SOURCE_DATABASE_URL")
    if not source_url:
        print("SOURCE_DATABASE_URL is not set")
        return 2
    status = read_status(get_settings().mirror_status_file)
    until = datetime.fromisoformat(status["refreshed_at"]) if status.get("refreshed_at") else None
    with (
        psycopg.connect(_url(source_url), connect_timeout=15) as source,
        psycopg.connect(_url(get_settings().database_url), connect_timeout=15) as mirror,
    ):
        source.read_only = True
        rows = compare_rows(source, mirror, until)
        files = compare_files(mirror)

    bad_rows = [r for r in rows if r.get("note") or (r.get("exact") and r["diff"] != 0)]
    soft_rows = [r for r in rows if not r.get("note") and not r.get("exact") and r["diff"] != 0]
    print(f"Зеркало обновлено: {status.get('refreshed_at', 'нет данных')}")
    print(
        f"Таблиц сверено: {len(rows)}; точных расхождений: {len(bad_rows)}; "
        f"мягких (без created_at): {len(soft_rows)}"
    )
    for r in bad_rows:
        print(
            f"  РАСХОЖДЕНИЕ {r['table']}: рабочая {r.get('source')} / "
            f"зеркало {r.get('mirror')} {r.get('note', '')}"
        )
    for r in soft_rows:
        print(
            f"  разница (возможно отставание) {r['table']}: "
            f"рабочая {r['source']} / зеркало {r['mirror']}"
        )
    for kind in ("bays", "leads"):
        info = files[kind]
        mark = "OK" if info["missing"] == 0 else "НЕ ХВАТАЕТ"
        print(f"Файлы {kind}: нужно {info['expected']}, нет на диске {info['missing']} - {mark}")
        for example in info["examples"]:
            print(f"    нет: {example}")
    print(f"Файлов архива звонков на диске: {files['calls_files_on_disk']}")
    failed = bool(bad_rows) or any(files[k]["missing"] for k in ("bays", "leads"))
    print("ИТОГ: " + ("есть расхождения" if failed else "OK"))
    report = Path("/mirror/compare.json")
    if report.parent.is_dir() and os.access(report.parent, os.W_OK):
        report.write_text(
            json.dumps(
                {"rows": rows, "files": files, "ok": not failed}, default=str, ensure_ascii=False
            )
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
