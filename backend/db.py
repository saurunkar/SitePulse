"""Async data access layer for SitePulse Voice Copilot.

Supports:
- PostgreSQL (Cloud SQL / Docker Postgres) via `asyncpg` for relational reference tables:
  `instruments`, `teamcenter_ecns`, `rulestream_ce_matrices`, `sap_inventory`.
- Cloud Firestore (or Firestore Emulator) via `google.cloud.firestore.AsyncClient` for
  operational collections: `aconex_tqs`, `shift_wiki`, `sap_reservations`.
- Automatic SQLite + in-memory JSON fallback seeded from `/database` when running locally
  without external Postgres or Firestore.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import Settings, settings

logger = logging.getLogger("sitepulse.db")

ROOT_DIR = Path(__file__).resolve().parent.parent
DATABASE_DIR = ROOT_DIR / "database"
SEED_DATA_DIR = DATABASE_DIR / "seed_data"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DatabaseManager:
    """Unified async repository over PostgreSQL + Firestore with local fallback."""

    def __init__(self, cfg: Settings | None = None) -> None:
        self.cfg = cfg or settings
        self._pg_pool: Any = None
        self._sqlite_conn: sqlite3.Connection | None = None
        self._firestore_client: Any = None
        self._mem_tqs: list[dict[str, Any]] = []
        self._mem_wiki: list[dict[str, Any]] = []
        self._mem_reservations: list[dict[str, Any]] = []
        self.postgres_backend: str = "uninitialized"
        self.firestore_backend: str = "uninitialized"

    async def initialize(self) -> None:
        await self._init_relational_store()
        await self._init_operational_store()

    async def close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
        if self._sqlite_conn is not None:
            self._sqlite_conn.close()
            self._sqlite_conn = None
        if self._firestore_client is not None:
            self._firestore_client.close()
            self._firestore_client = None

    async def _init_relational_store(self) -> None:
        dsn = self.cfg.resolved_database_url()
        if dsn:
            try:
                import asyncpg

                self._pg_pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10)
                async with self._pg_pool.acquire() as conn:
                    schema_sql = (DATABASE_DIR / "schema.sql").read_text(encoding="utf-8")
                    seed_sql = (DATABASE_DIR / "seed.sql").read_text(encoding="utf-8")
                    await conn.execute(schema_sql)
                    await conn.execute(seed_sql)
                self.postgres_backend = "postgresql"
                logger.info("Connected to PostgreSQL and verified schema/seed.")
                return
            except Exception as exc:
                logger.warning("PostgreSQL connection failed (%s).", exc)
                if not self.cfg.allow_local_fallback:
                    raise

        # Local SQLite fallback with identical relational schema
        self._sqlite_conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._sqlite_conn.row_factory = sqlite3.Row
        sqlite_schema = """
        CREATE TABLE IF NOT EXISTS instruments (
            tag_id TEXT PRIMARY KEY,
            system_unit TEXT NOT NULL,
            terminal_block TEXT,
            calibrated_range TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS teamcenter_ecns (
            ecn_id TEXT PRIMARY KEY,
            tag_id TEXT REFERENCES instruments(tag_id),
            revision_label TEXT NOT NULL,
            deviation_details TEXT,
            approved_substitute TEXT
        );
        CREATE TABLE IF NOT EXISTS rulestream_ce_matrices (
            interlock_id TEXT PRIMARY KEY,
            tag_id TEXT REFERENCES instruments(tag_id),
            voting_logic TEXT NOT NULL,
            fail_safe_action TEXT
        );
        CREATE TABLE IF NOT EXISTS sap_inventory (
            material_code TEXT PRIMARY KEY,
            tag_id TEXT REFERENCES instruments(tag_id),
            on_site_qty INTEGER NOT NULL DEFAULT 0,
            temp_store_qty INTEGER NOT NULL DEFAULT 0,
            bin_location TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sop_documents (
            doc_id TEXT PRIMARY KEY,
            tag_id TEXT REFERENCES instruments(tag_id),
            title TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            revision TEXT NOT NULL,
            content TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS site_chat_logs (
            chat_id TEXT PRIMARY KEY,
            tag_id TEXT REFERENCES instruments(tag_id),
            channel TEXT NOT NULL,
            author TEXT NOT NULL,
            message_text TEXT NOT NULL,
            logged_at TEXT
        );
        """
        self._sqlite_conn.executescript(sqlite_schema)
        seed_sql = (DATABASE_DIR / "seed.sql").read_text(encoding="utf-8")
        # Strip SQL comments and run standard INSERT ... ON CONFLICT statements (supported in SQLite 3.24+)
        self._sqlite_conn.executescript(seed_sql)
        self._sqlite_conn.commit()
        self.postgres_backend = "sqlite_fallback"
        logger.info("Initialized local SQLite fallback seeded from database/seed.sql.")

    async def _init_operational_store(self) -> None:
        tqs_seed = json.loads((SEED_DATA_DIR / "aconex_tqs.json").read_text(encoding="utf-8"))
        wiki_seed = json.loads((SEED_DATA_DIR / "shift_wiki.json").read_text(encoding="utf-8"))

        use_fs = self.cfg.use_firestore or bool(self.cfg.firestore_emulator_host)
        if use_fs:
            try:
                from google.cloud import firestore

                project = self.cfg.gcp_project_id or "sitepulse-local"
                self._firestore_client = firestore.AsyncClient(
                    project=project,
                    database=self.cfg.firestore_database or "(default)",
                )
                for item in tqs_seed:
                    ref = self._firestore_client.collection("aconex_tqs").document(item["tq_id"])
                    if not (await ref.get()).exists:
                        await ref.set(item)
                for item in wiki_seed:
                    ref = self._firestore_client.collection("shift_wiki").document(item["note_id"])
                    if not (await ref.get()).exists:
                        await ref.set(item)
                self.firestore_backend = "firestore"
                logger.info("Connected to Cloud Firestore (project=%s).", project)
                return
            except Exception as exc:
                logger.warning("Firestore initialization failed (%s).", exc)
                if not self.cfg.allow_local_fallback:
                    raise

        self._mem_tqs = list(tqs_seed)
        self._mem_wiki = list(wiki_seed)
        self._mem_reservations = []
        self.firestore_backend = "memory_fallback"
        logger.info("Initialized in-memory Firestore fallback seeded from database/seed_data.")

    # ------------------------------------------------------------------
    # Relational Query Methods (PostgreSQL / SQLite fallback)
    # ------------------------------------------------------------------

    async def query_pid_and_plm(self, query: str) -> dict[str, Any]:
        """Search instruments & Teamcenter ECNs by tag_id, ECN ID, unit, or substitute."""
        q = (query or "").strip()
        pattern = f"%{q}%"

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT i.tag_id, i.system_unit, i.terminal_block, i.calibrated_range, i.updated_at,
                           e.ecn_id, e.revision_label, e.deviation_details, e.approved_substitute
                    FROM instruments i
                    LEFT JOIN teamcenter_ecns e ON i.tag_id = e.tag_id
                    WHERE i.tag_id ILIKE $1
                       OR i.system_unit ILIKE $1
                       OR COALESCE(e.ecn_id, '') ILIKE $1
                       OR COALESCE(e.approved_substitute, '') ILIKE $1
                       OR COALESCE(e.deviation_details, '') ILIKE $1
                    ORDER BY i.tag_id
                    """,
                    pattern,
                )
                records = [dict(r) for r in rows]
        else:
            assert self._sqlite_conn is not None
            cur = self._sqlite_conn.execute(
                """
                SELECT i.tag_id, i.system_unit, i.terminal_block, i.calibrated_range, i.updated_at,
                       e.ecn_id, e.revision_label, e.deviation_details, e.approved_substitute
                FROM instruments i
                LEFT JOIN teamcenter_ecns e ON i.tag_id = e.tag_id
                WHERE UPPER(i.tag_id) LIKE UPPER(?)
                   OR UPPER(i.system_unit) LIKE UPPER(?)
                   OR UPPER(COALESCE(e.ecn_id, '')) LIKE UPPER(?)
                   OR UPPER(COALESCE(e.approved_substitute, '')) LIKE UPPER(?)
                   OR UPPER(COALESCE(e.deviation_details, '')) LIKE UPPER(?)
                ORDER BY i.tag_id
                """,
                (pattern, pattern, pattern, pattern, pattern),
            )
            records = [dict(r) for r in cur.fetchall()]

        for rec in records:
            if rec.get("updated_at") is not None:
                rec["updated_at"] = str(rec["updated_at"])

        if not records:
            return {
                "found": False,
                "query": q,
                "source": "Digitized P&ID Index & Siemens Teamcenter PLM",
                "message": f"No instrument or Teamcenter ECN matched '{q}'.",
                "records": [],
            }
        return {
            "found": True,
            "query": q,
            "source": "Digitized P&ID Index & Siemens Teamcenter PLM",
            "records": records,
        }

    async def check_rule_stream_ce(self, query: str) -> dict[str, Any]:
        """Validate Cause & Effect interlock voting logic and fail-safe actions."""
        q = (query or "").strip()
        pattern = f"%{q}%"

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT r.interlock_id, r.tag_id, r.voting_logic, r.fail_safe_action,
                           i.system_unit, i.calibrated_range
                    FROM rulestream_ce_matrices r
                    JOIN instruments i ON r.tag_id = i.tag_id
                    WHERE r.tag_id ILIKE $1
                       OR r.interlock_id ILIKE $1
                       OR i.system_unit ILIKE $1
                    ORDER BY r.interlock_id
                    """,
                    pattern,
                )
                records = [dict(r) for r in rows]
        else:
            assert self._sqlite_conn is not None
            cur = self._sqlite_conn.execute(
                """
                SELECT r.interlock_id, r.tag_id, r.voting_logic, r.fail_safe_action,
                       i.system_unit, i.calibrated_range
                FROM rulestream_ce_matrices r
                JOIN instruments i ON r.tag_id = i.tag_id
                WHERE UPPER(r.tag_id) LIKE UPPER(?)
                   OR UPPER(r.interlock_id) LIKE UPPER(?)
                   OR UPPER(i.system_unit) LIKE UPPER(?)
                ORDER BY r.interlock_id
                """,
                (pattern, pattern, pattern),
            )
            records = [dict(r) for r in cur.fetchall()]

        if not records:
            return {
                "found": False,
                "query": q,
                "source": "RuleStream C&E Matrix",
                "message": f"No Cause & Effect interlock found for '{q}'.",
                "interlocks": [],
            }
        return {
            "found": True,
            "query": q,
            "source": "RuleStream C&E Matrix",
            "interlocks": records,
        }

    async def check_sap_inventory(self, query: str) -> dict[str, Any]:
        """Check SAP MM laydown yard stock, temporary store stock, and bin locations."""
        q = (query or "").strip()
        pattern = f"%{q}%"

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT s.material_code, s.tag_id, s.on_site_qty, s.temp_store_qty, s.bin_location,
                           i.system_unit, e.approved_substitute, e.ecn_id
                    FROM sap_inventory s
                    LEFT JOIN instruments i ON s.tag_id = i.tag_id
                    LEFT JOIN teamcenter_ecns e ON s.tag_id = e.tag_id
                    WHERE s.material_code ILIKE $1
                       OR s.tag_id ILIKE $1
                       OR s.bin_location ILIKE $1
                       OR COALESCE(e.approved_substitute, '') ILIKE $1
                       OR COALESCE(i.system_unit, '') ILIKE $1
                    ORDER BY s.material_code
                    """,
                    pattern,
                )
                records = [dict(r) for r in rows]
        else:
            assert self._sqlite_conn is not None
            cur = self._sqlite_conn.execute(
                """
                SELECT s.material_code, s.tag_id, s.on_site_qty, s.temp_store_qty, s.bin_location,
                       i.system_unit, e.approved_substitute, e.ecn_id
                FROM sap_inventory s
                LEFT JOIN instruments i ON s.tag_id = i.tag_id
                LEFT JOIN teamcenter_ecns e ON s.tag_id = e.tag_id
                WHERE UPPER(s.material_code) LIKE UPPER(?)
                   OR UPPER(s.tag_id) LIKE UPPER(?)
                   OR UPPER(s.bin_location) LIKE UPPER(?)
                   OR UPPER(COALESCE(e.approved_substitute, '')) LIKE UPPER(?)
                   OR UPPER(COALESCE(i.system_unit, '')) LIKE UPPER(?)
                ORDER BY s.material_code
                """,
                (pattern, pattern, pattern, pattern, pattern),
            )
            records = [dict(r) for r in cur.fetchall()]

        for r in records:
            r["total_available_qty"] = int(r["on_site_qty"]) + int(r["temp_store_qty"])

        if not records:
            return {
                "found": False,
                "query": q,
                "source": "SAP MM Site Inventory",
                "message": f"No SAP MM material record matched '{q}'.",
                "inventory": [],
            }
        return {
            "found": True,
            "query": q,
            "source": "SAP MM Site Inventory",
            "inventory": records,
        }

    async def search_field_knowledge(self, query: str) -> dict[str, Any]:
        """Search unstructured SOP documents, site chat logs, Aconex TQs, and shift handover wiki."""
        q = (query or "").strip()
        pattern = f"%{q}%"

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                doc_rows = await conn.fetch(
                    """
                    SELECT doc_id, tag_id, title, doc_type, revision, content
                    FROM sop_documents
                    WHERE COALESCE(tag_id, '') ILIKE $1
                       OR doc_id ILIKE $1
                       OR title ILIKE $1
                       OR content ILIKE $1
                    ORDER BY doc_id
                    """,
                    pattern,
                )
                chat_rows = await conn.fetch(
                    """
                    SELECT chat_id, tag_id, channel, author, message_text, logged_at
                    FROM site_chat_logs
                    WHERE COALESCE(tag_id, '') ILIKE $1
                       OR channel ILIKE $1
                       OR message_text ILIKE $1
                    ORDER BY logged_at DESC
                    """,
                    pattern,
                )
                docs = [dict(r) for r in doc_rows]
                chats = [dict(r) for r in chat_rows]
        else:
            assert self._sqlite_conn is not None
            doc_cur = self._sqlite_conn.execute(
                """
                SELECT doc_id, tag_id, title, doc_type, revision, content
                FROM sop_documents
                WHERE UPPER(COALESCE(tag_id, '')) LIKE UPPER(?)
                   OR UPPER(doc_id) LIKE UPPER(?)
                   OR UPPER(title) LIKE UPPER(?)
                   OR UPPER(content) LIKE UPPER(?)
                ORDER BY doc_id
                """,
                (pattern, pattern, pattern, pattern),
            )
            chat_cur = self._sqlite_conn.execute(
                """
                SELECT chat_id, tag_id, channel, author, message_text, logged_at
                FROM site_chat_logs
                WHERE UPPER(COALESCE(tag_id, '')) LIKE UPPER(?)
                   OR UPPER(channel) LIKE UPPER(?)
                   OR UPPER(message_text) LIKE UPPER(?)
                ORDER BY logged_at DESC
                """,
                (pattern, pattern, pattern),
            )
            docs = [dict(r) for r in doc_cur.fetchall()]
            chats = [dict(r) for r in chat_cur.fetchall()]

        for c in chats:
            if c.get("logged_at") is not None:
                c["logged_at"] = str(c["logged_at"])

        all_tqs = await self.list_aconex_tqs()
        all_wiki = await self.list_shift_wiki()
        q_low = q.lower()

        matched_tqs = [
            tq
            for tq in all_tqs
            if not q_low
            or q_low in str(tq.get("tag_id", "")).lower()
            or q_low in str(tq.get("tq_id", "")).lower()
            or q_low in str(tq.get("query_text", "")).lower()
        ]
        matched_wiki = [
            n
            for n in all_wiki
            if not q_low
            or q_low in str(n.get("note_id", "")).lower()
            or q_low in str(n.get("area", "")).lower()
            or q_low in str(n.get("note_text", "")).lower()
            or any(
                tok in str(n.get("note_text", "")).lower() or tok in str(n.get("area", "")).lower()
                for tok in q_low.replace("-", " ").split()
                if len(tok) >= 3
            )
        ]

        found = bool(docs or chats or matched_tqs or matched_wiki)
        return {
            "found": found,
            "query": q,
            "sources_searched": ["SOP Documents", "Site Chat Logs", "Aconex TQs", "Shift Handover Wiki"],
            "sop_documents": docs,
            "site_chat_logs": chats,
            "aconex_tqs": matched_tqs,
            "shift_wiki": matched_wiki,
        }

    async def reserve_sap_stock(
        self, material_code: str | None = None, tag_id: str | None = None, quantity: int = 1
    ) -> dict[str, Any]:
        """Reserve quantity from SAP MM inventory (prefers on_site_qty, then temp_store_qty)."""
        qty = max(1, int(quantity))
        mat = (material_code or "").strip().upper()
        tag = (tag_id or "").strip().upper()

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                async with conn.transaction():
                    if mat:
                        row = await conn.fetchrow(
                            "SELECT * FROM sap_inventory WHERE UPPER(material_code) = $1 FOR UPDATE",
                            mat,
                        )
                    else:
                        row = await conn.fetchrow(
                            "SELECT * FROM sap_inventory WHERE UPPER(tag_id) = $1 FOR UPDATE",
                            tag,
                        )
                    if not row:
                        return {"reserved": False, "error": f"Material not found (material_code={mat}, tag_id={tag})."}

                    on_site = int(row["on_site_qty"])
                    temp_store = int(row["temp_store_qty"])
                    if on_site + temp_store < qty:
                        return {
                            "reserved": False,
                            "error": f"Insufficient stock for {row['material_code']}: available={on_site + temp_store}, requested={qty}.",
                        }

                    take_site = min(on_site, qty)
                    take_temp = qty - take_site
                    updated = await conn.fetchrow(
                        """
                        UPDATE sap_inventory
                        SET on_site_qty = on_site_qty - $1,
                            temp_store_qty = temp_store_qty - $2
                        WHERE material_code = $3
                        RETURNING material_code, tag_id, on_site_qty, temp_store_qty, bin_location
                        """,
                        take_site,
                        take_temp,
                        row["material_code"],
                    )
                    item = dict(updated)
        else:
            assert self._sqlite_conn is not None
            if mat:
                row = self._sqlite_conn.execute(
                    "SELECT * FROM sap_inventory WHERE UPPER(material_code) = ?", (mat,)
                ).fetchone()
            else:
                row = self._sqlite_conn.execute(
                    "SELECT * FROM sap_inventory WHERE UPPER(tag_id) = ?", (tag,)
                ).fetchone()
            if not row:
                return {"reserved": False, "error": f"Material not found (material_code={mat}, tag_id={tag})."}

            on_site = int(row["on_site_qty"])
            temp_store = int(row["temp_store_qty"])
            if on_site + temp_store < qty:
                return {
                    "reserved": False,
                    "error": f"Insufficient stock for {row['material_code']}: available={on_site + temp_store}, requested={qty}.",
                }
            take_site = min(on_site, qty)
            take_temp = qty - take_site
            self._sqlite_conn.execute(
                """
                UPDATE sap_inventory
                SET on_site_qty = on_site_qty - ?,
                    temp_store_qty = temp_store_qty - ?
                WHERE material_code = ?
                """,
                (take_site, take_temp, row["material_code"]),
            )
            self._sqlite_conn.commit()
            updated = self._sqlite_conn.execute(
                "SELECT material_code, tag_id, on_site_qty, temp_store_qty, bin_location FROM sap_inventory WHERE material_code = ?",
                (row["material_code"],),
            ).fetchone()
            item = dict(updated)

        reservation_id = f"RES-{uuid.uuid4().hex[:6].upper()}"
        reservation = {
            "reservation_id": reservation_id,
            "material_code": item["material_code"],
            "tag_id": item["tag_id"],
            "reserved_qty": qty,
            "bin_location": item["bin_location"],
            "remaining_on_site_qty": item["on_site_qty"],
            "remaining_temp_store_qty": item["temp_store_qty"],
            "status": "RESERVED",
            "created_at": _utc_iso(),
        }
        if self._firestore_client is not None:
            await self._firestore_client.collection("sap_reservations").document(reservation_id).set(reservation)
        else:
            self._mem_reservations.insert(0, reservation)

        return {"reserved": True, "reservation": reservation}

    # ------------------------------------------------------------------
    # Operational Write & Read Methods (Firestore / In-memory fallback)
    # ------------------------------------------------------------------

    async def create_aconex_tq(
        self,
        tag_id: str,
        query_text: str,
        priority: str = "HIGH",
        action_type: str = "RAISE_TQ",
    ) -> dict[str, Any]:
        tq_id = f"TQ-2026-{uuid.uuid4().hex[:4].upper()}"
        doc = {
            "tq_id": tq_id,
            "tag_id": tag_id.upper().strip(),
            "action_type": action_type.upper(),
            "priority": priority.upper(),
            "status": "DISPATCHED",
            "query_text": query_text.strip(),
            "created_at": _utc_iso(),
        }
        if self._firestore_client is not None:
            await self._firestore_client.collection("aconex_tqs").document(tq_id).set(doc)
        else:
            self._mem_tqs.insert(0, doc)
        return doc

    async def create_shift_wiki_note(self, area: str, note_text: str) -> dict[str, Any]:
        note_id = f"NOTE-{uuid.uuid4().hex[:4].upper()}"
        doc = {
            "note_id": note_id,
            "area": area.strip(),
            "note_text": note_text.strip(),
            "created_at": _utc_iso(),
        }
        if self._firestore_client is not None:
            await self._firestore_client.collection("shift_wiki").document(note_id).set(doc)
        else:
            self._mem_wiki.insert(0, doc)
        return doc

    async def list_aconex_tqs(self) -> list[dict[str, Any]]:
        if self._firestore_client is not None:
            docs = self._firestore_client.collection("aconex_tqs").stream()
            items = [d.to_dict() async for d in docs]
            return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)
        return list(self._mem_tqs)

    async def list_shift_wiki(self) -> list[dict[str, Any]]:
        if self._firestore_client is not None:
            docs = self._firestore_client.collection("shift_wiki").stream()
            items = [d.to_dict() async for d in docs]
            return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)
        return list(self._mem_wiki)

    async def list_reservations(self) -> list[dict[str, Any]]:
        if self._firestore_client is not None:
            docs = self._firestore_client.collection("sap_reservations").stream()
            items = [d.to_dict() async for d in docs]
            return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)
        return list(self._mem_reservations)

    async def list_all_instruments(self) -> list[dict[str, Any]]:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT i.tag_id, i.system_unit, i.terminal_block, i.calibrated_range,
                           e.ecn_id, e.revision_label, e.approved_substitute,
                           r.interlock_id, r.voting_logic,
                           s.material_code, s.on_site_qty, s.temp_store_qty, s.bin_location
                    FROM instruments i
                    LEFT JOIN teamcenter_ecns e ON i.tag_id = e.tag_id
                    LEFT JOIN rulestream_ce_matrices r ON i.tag_id = r.tag_id
                    LEFT JOIN sap_inventory s ON i.tag_id = s.tag_id
                    ORDER BY i.tag_id
                    """
                )
                return [dict(r) for r in rows]

        assert self._sqlite_conn is not None
        cur = self._sqlite_conn.execute(
            """
            SELECT i.tag_id, i.system_unit, i.terminal_block, i.calibrated_range,
                   e.ecn_id, e.revision_label, e.approved_substitute,
                   r.interlock_id, r.voting_logic,
                   s.material_code, s.on_site_qty, s.temp_store_qty, s.bin_location
            FROM instruments i
            LEFT JOIN teamcenter_ecns e ON i.tag_id = e.tag_id
            LEFT JOIN rulestream_ce_matrices r ON i.tag_id = r.tag_id
            LEFT JOIN sap_inventory s ON i.tag_id = s.tag_id
            ORDER BY i.tag_id
            """
        )
        return [dict(r) for r in cur.fetchall()]
