"""Etat persistant (SQLite) : historique des prix, rotation des routes, anti-doublon des alertes."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS routes (
    origin TEXT NOT NULL,
    dest TEXT NOT NULL,
    last_scanned REAL NOT NULL,
    last_min INTEGER,
    PRIMARY KEY (origin, dest)
);
CREATE TABLE IF NOT EXISTS prices (
    ts REAL NOT NULL,
    origin TEXT NOT NULL,
    dest TEXT NOT NULL,
    min_price INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prices_route ON prices(origin, dest, ts);
CREATE INDEX IF NOT EXISTS idx_prices_dest ON prices(dest, ts);
CREATE TABLE IF NOT EXISTS alerts (
    key TEXT PRIMARY KEY,
    last_price INTEGER NOT NULL,
    last_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
-- Pour le site : alertes annoncees (une ligne par route annoncee) et flux des derniers prix releves
CREATE TABLE IF NOT EXISTS deal_log (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS obs_log (
    ts REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obs_ts ON obs_log(ts);
"""


class Store:
    def __init__(self, path: str | Path):
        p = Path(path)
        if str(path) != ":memory:":
            p.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # --- rotation des routes -------------------------------------------------
    def route_state(self) -> dict[tuple[str, str], tuple[float, int | None]]:
        """(origine, destination) -> (dernier scan, dernier prix minimum ou None si aucune offre)."""
        rows = self._db.execute("SELECT origin, dest, last_scanned, last_min FROM routes")
        return {(o, d): (ts, last_min) for o, d, ts, last_min in rows}

    def record_scan(
        self, origin: str, dest: str, min_price: int | None, now: float | None = None, record_price: bool = True
    ) -> None:
        """`record_price=False` : la route est marquee "vue" mais le prix n'entre pas dans l'historique.

        Sert aux dates voisines re-scannees apres un bon prix : elles sont choisies *parce qu'elles sont
        bon marche*, donc les compter biaiserait le "prix habituel" vers le bas.
        """
        ts = time.time() if now is None else now
        # `record_price=False` sans prix (periode lointaine, date voisine) : ne pas faire passer la route pour vide
        keep_min = min_price is None and not record_price
        self._db.execute(
            "INSERT INTO routes(origin, dest, last_scanned, last_min) VALUES(?,?,?,?) "
            "ON CONFLICT(origin, dest) DO UPDATE SET last_scanned=excluded.last_scanned, "
            + ("last_min=routes.last_min" if keep_min else "last_min=excluded.last_min"),
            (origin, dest, ts, min_price),
        )
        if min_price is not None and record_price:
            self._db.execute(
                "INSERT INTO prices(ts, origin, dest, min_price) VALUES(?,?,?,?)", (ts, origin, dest, min_price)
            )
        self._db.commit()

    # --- historique ----------------------------------------------------------
    def history(self, origin: str, dest: str, since_ts: float) -> list[int]:
        rows = self._db.execute(
            "SELECT min_price FROM prices WHERE origin=? AND dest=? AND ts>=?", (origin, dest, since_ts)
        )
        return [r[0] for r in rows]

    def history_dest(self, dest: str, since_ts: float) -> list[int]:
        """Prix observes vers `dest`, toutes origines confondues."""
        rows = self._db.execute("SELECT min_price FROM prices WHERE dest=? AND ts>=?", (dest, since_ts))
        return [r[0] for r in rows]

    # --- anti-doublon des alertes -------------------------------------------
    def should_alert(
        self, key: str, price: int, now: float, realert_after_hours: float, rebound_drop_pct: float
    ) -> bool:
        row = self._db.execute("SELECT last_price, last_ts FROM alerts WHERE key=?", (key,)).fetchone()
        if row is None:
            return True
        last_price, last_ts = row
        if price <= last_price * (1 - rebound_drop_pct / 100.0):
            return True  # le prix a encore baisse de facon notable
        return (now - last_ts) >= realert_after_hours * 3600

    def mark_alerted(self, key: str, price: int, now: float) -> None:
        self._db.execute(
            "INSERT INTO alerts(key, last_price, last_ts) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET last_price=excluded.last_price, last_ts=excluded.last_ts",
            (key, price, now),
        )
        self._db.commit()

    # --- divers ---------------------------------------------------------------
    def get_meta(self, k: str) -> str | None:
        row = self._db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def set_meta(self, k: str, v: str) -> None:
        self._db.execute(
            "INSERT INTO meta(k, v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v)
        )
        self._db.commit()

    # --- journal pour le site -------------------------------------------------
    def log_deal(self, deal_id: str, ts: float, payload: dict) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO deal_log(id, ts, payload) VALUES(?,?,?)",
            (deal_id, ts, json.dumps(payload, ensure_ascii=False)),
        )
        self._db.commit()

    def recent_deals(self, since_ts: float) -> list[dict]:
        rows = self._db.execute("SELECT payload FROM deal_log WHERE ts >= ? ORDER BY ts DESC", (since_ts,))
        return [json.loads(r[0]) for r in rows]

    def log_observation(self, ts: float, payload: dict) -> None:
        self._db.execute("INSERT INTO obs_log(ts, payload) VALUES(?,?)", (ts, json.dumps(payload, ensure_ascii=False)))
        self._db.commit()

    def recent_observations(self, since_ts: float, limit: int) -> list[dict]:
        rows = self._db.execute(
            "SELECT payload FROM obs_log WHERE ts >= ? ORDER BY ts DESC LIMIT ?", (since_ts, limit)
        )
        return [json.loads(r[0]) for r in rows]

    def calibration(self, since_ts: float, min_route: int, min_dest: int) -> dict:
        """Combien de routes / destinations ont assez d'historique pour un prix habituel observe."""
        routes = self._db.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM prices WHERE ts >= ? GROUP BY origin, dest HAVING COUNT(*) >= ?)",
            (since_ts, min_route),
        ).fetchone()[0]
        dests = self._db.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM prices WHERE ts >= ? GROUP BY dest HAVING COUNT(*) >= ?)",
            (since_ts, min_dest),
        ).fetchone()[0]
        total = self._db.execute("SELECT COUNT(*) FROM prices WHERE ts >= ?", (since_ts,)).fetchone()[0]
        return {"routes_with_history": routes, "dests_with_history": dests, "observations": total}

    def prune(self, now: float | None = None) -> None:
        ts = time.time() if now is None else now
        self._db.execute("DELETE FROM prices WHERE ts < ?", (ts - 200 * 86400,))
        self._db.execute("DELETE FROM alerts WHERE last_ts < ?", (ts - 30 * 86400,))
        self._db.execute("DELETE FROM deal_log WHERE ts < ?", (ts - 30 * 86400,))
        self._db.execute("DELETE FROM obs_log WHERE ts < ?", (ts - 3 * 86400,))
        self._db.commit()
