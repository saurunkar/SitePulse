"""Database migration and seed runner for SitePulse Voice Copilot.

Supports:
1. PostgreSQL (Cloud SQL or local Docker Postgres) via DATABASE_URL.
2. Cloud Firestore (or Firestore Emulator via FIRESTORE_EMULATOR_HOST) for
   `aconex_tqs` and `shift_wiki` collections.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

DATABASE_DIR = Path(__file__).resolve().parent
SCHEMA_SQL = DATABASE_DIR / "schema.sql"
SEED_SQL = DATABASE_DIR / "seed.sql"
SEED_DATA_DIR = DATABASE_DIR / "seed_data"


async def init_postgres(database_url: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(database_url)
    try:
        schema_sql = SCHEMA_SQL.read_text(encoding="utf-8")
        seed_sql = SEED_SQL.read_text(encoding="utf-8")
        await conn.execute(schema_sql)
        await conn.execute(seed_sql)
        count = await conn.fetchval("SELECT COUNT(*) FROM instruments")
        print(f"[PostgreSQL] Schema applied & seeded. instruments count = {count}")
    finally:
        await conn.close()


async def init_firestore(project_id: str | None) -> None:
    from google.cloud import firestore

    database_name = os.getenv("FIRESTORE_DATABASE", "(default)")
    client = firestore.AsyncClient(project=project_id or None, database=database_name)
    try:
        tqs_file = SEED_DATA_DIR / "aconex_tqs.json"
        if tqs_file.exists():
            tqs = json.loads(tqs_file.read_text(encoding="utf-8"))
            for item in tqs:
                doc_ref = client.collection("aconex_tqs").document(item["tq_id"])
                snap = await doc_ref.get()
                if not snap.exists:
                    await doc_ref.set(item)

        wiki_file = SEED_DATA_DIR / "shift_wiki.json"
        if wiki_file.exists():
            notes = json.loads(wiki_file.read_text(encoding="utf-8"))
            for item in notes:
                doc_ref = client.collection("shift_wiki").document(item["note_id"])
                snap = await doc_ref.get()
                if not snap.exists:
                    await doc_ref.set(item)

        print("[Firestore] Collections `aconex_tqs` and `shift_wiki` verified & seeded.")
    finally:
        client.close()


async def main() -> None:
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        await init_postgres(database_url)
    else:
        print("[PostgreSQL] DATABASE_URL not set; skipping Postgres migration.")

    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    emulator_host = os.getenv("FIRESTORE_EMULATOR_HOST")
    if emulator_host or (project_id and project_id != "your-gcp-project-id"):
        try:
            await init_firestore(project_id)
        except Exception as exc:
            print(f"[Firestore] Skipped seeding ({exc}).")
    else:
        print("[Firestore] Neither FIRESTORE_EMULATOR_HOST nor valid GOOGLE_CLOUD_PROJECT set; skipping.")


if __name__ == "__main__":
    asyncio.run(main())
