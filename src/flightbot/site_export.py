"""Donnees du site (PWA) : meta.json, deals.json (alertes annoncees) et live.json (derniers prix releves)."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

from .analyze import Deal
from .config import Config
from .links import google_flights_url, skyscanner_url
from .notify import TIER_STYLE
from .periods import active_windows, badge
from .planner import Task
from .search import Offer
from .store import Store

DEALS_DAYS = 14
LIVE_HOURS = 48
LIVE_LIMIT = 400
PERIOD_DAYS = 7  # meilleurs prix releves pour chaque periode sur les N derniers jours
PERIOD_LIMIT = 20  # destinations par periode
PERIOD_SCAN = 20000  # observations relues au plus


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def deal_id(deal: Deal, ts: float) -> str:
    return f"{deal.task.origin}-{deal.task.dest}-{int(ts)}"


def deal_to_dict(deal: Deal, cfg: Config, ts: float) -> dict:
    t, o = deal.task, deal.offer
    dates = [
        {
            "depart": t.depart.isoformat(), "ret": t.ret.isoformat(), "stay": t.stay, "price": deal.price,
            "airlines": list(o.airlines), "stops": o.stops, "sky": skyscanner_url(t.origin, t.dest, t.depart, t.ret),
        }
    ] + [
        {
            "depart": a.depart.isoformat(), "ret": a.ret.isoformat(), "stay": a.stay, "price": a.price,
            "airlines": list(a.airlines), "stops": a.stops, "sky": skyscanner_url(t.origin, t.dest, a.depart, a.ret),
        }
        for a in deal.alternatives
    ]
    return {
        "id": deal_id(deal, ts),
        "ts": iso(ts),
        "tier": deal.tier,
        "label": TIER_STYLE[deal.tier][1],
        "origin": t.origin,
        "dest": t.dest,
        "kind": t.kind,
        "price": deal.price,
        "ref": deal.ref,
        "ref_source": deal.ref_source,
        "pct": round(deal.pct_off, 1),
        "saving": deal.saving,
        "best": {"airlines": list(o.airlines), "stops": o.stops, "minutes": o.flight_minutes, "route": o.route},
        "dates": dates,
        "google": google_flights_url(t.origin, t.dest, t.depart, t.ret),
        "sample": deal.sample,
        "periods": badge(deal.periods),
    }


def observation_to_dict(task: Task, offer: Offer, ref: int, source: str, pct: float, ts: float) -> dict:
    return {
        "ts": iso(ts),
        "origin": task.origin,
        "dest": task.dest,
        "depart": task.depart.isoformat(),
        "ret": task.ret.isoformat(),
        "price": offer.price,
        "ref": ref,
        "ref_source": source,
        "pct": round(pct, 1),
        "airlines": list(offer.airlines),
        "stops": offer.stops,
        "sky": skyscanner_url(task.origin, task.dest, task.depart, task.ret),
    }


def build_meta(cfg: Config, store: Store, now: float, vapid_public: str = "") -> dict:
    last = store.get_meta("last_scan")
    since = now - cfg.history.window_days * 86400
    calib = store.calibration(since, cfg.history.min_samples, cfg.history.dest_min_samples)
    return {
        "version": 1,
        "generated_at": iso(now),
        "last_scan": json.loads(last) if last else None,
        "origins": {
            code: {
                "name": name,
                "country": cfg.origin_country.get(code, ""),
                "note": cfg.origin_note.get(code, ""),
                "kinds": list(cfg.origin_kinds.get(code, ("short", "long"))),
            }
            for code, name in cfg.origins.items()
        },
        "destinations": {
            d.code: {"name": d.name, "country": d.country, "kind": d.kind, "ref": d.ref_price} for d in cfg.destinations
        },
        "thresholds": {
            "good": cfg.thresholds.good_pct, "great": cfg.thresholds.great_pct, "error": cfg.thresholds.error_pct,
        },
        "calibration": {
            **calib,
            "routes_total": len(cfg.routes()),
            "dests_total": len(cfg.destinations),
            "min_route": cfg.history.min_samples,
            "min_dest": cfg.history.dest_min_samples,
        },
        "vapidPublicKey": vapid_public,
    }


def build_periods(cfg: Config, store: Store, now: float) -> list[dict]:
    """Prochaines periodes de vacances + le prix le plus bas releve par destination dans chacune."""
    today = datetime.fromtimestamp(now, tz=timezone.utc).date()
    windows = active_windows(cfg, today)
    if not windows:
        return []
    obs = store.recent_observations(now - PERIOD_DAYS * 86400, PERIOD_SCAN)
    out = []
    for w in windows:
        best: dict[str, dict] = {}
        for o in obs:
            try:
                dep, ret = date.fromisoformat(o["depart"]), date.fromisoformat(o["ret"])
                dest, price = o["dest"], int(o["price"])
            except (KeyError, TypeError, ValueError):
                continue
            if w.contains(dep, ret) and (dest not in best or price < int(best[dest]["price"])):
                best[dest] = o
        out.append({
            "id": w.period.id, "name": w.period.name, "emoji": w.period.emoji,
            "first": w.first.isoformat(), "last": w.last.isoformat(),
            "best": sorted(best.values(), key=lambda o: int(o["price"]))[:PERIOD_LIMIT],
        })
    return out


def export_site(cfg: Config, store: Store, out_dir: str | Path, now: float | None = None, vapid_public: str = "") -> dict:
    now = time.time() if now is None else now
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "meta.json": build_meta(cfg, store, now, vapid_public),
        "deals.json": store.recent_deals(now - DEALS_DAYS * 86400),
        "live.json": store.recent_observations(now - LIVE_HOURS * 3600, LIVE_LIMIT),
        "periods.json": build_periods(cfg, store, now),
    }
    for name, data in files.items():
        (out / name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {name: len(data) if isinstance(data, list) else 1 for name, data in files.items()}
