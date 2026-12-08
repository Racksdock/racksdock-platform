"""Rental revenue, worked out from the two public ledgers: the hours tenants rented, times the platform's hourly price.

A rental is a tenant lease, from the moment its server was active until the lease was released. The time the node's host was
unreachable inside it (the outage ledger) is taken out: that time is not billed. The verifier's own sessions are not rentals.
Nothing here reads accounts or billing data, so anyone can redo the sum from `GET /v1/leases` and `GET /v1/outages`.

The figures cover everything up to the last midnight UTC, so they change once a day."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from ..models import HostOutage, Lease


def _ts(v: str) -> dt.datetime:
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))


def _iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def rental_revenue(s, price_cents: int, now: dt.datetime | None = None) -> dict:
    """Rented time and revenue up to the last midnight UTC before `now`: in total, per node (retired nodes included: their
    leases stay in the ledger) and per UTC day from the first rental on, days without a rental included. Every figure is a
    sum of the same pieces (one lease inside one day), so the days and the nodes each add up to the total. Seconds are exact;
    revenue is seconds x price / 3600, rounded to the cent."""
    now = now or dt.datetime.now(dt.UTC)
    as_of = now.astimezone(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    one_day = dt.timedelta(days=1)
    away: dict[str, list[tuple[dt.datetime, dt.datetime]]] = {}
    for o in s.scalars(select(HostOutage)).all():
        away.setdefault(o.node_id, []).append((_ts(o.started_at), _ts(o.ended_at) if o.ended_at else as_of))
    nodes: dict[str, dict] = {}
    days: dict[dt.datetime, int] = {}
    q = select(Lease).where(Lease.mode == "tenant", Lease.is_validator.is_(False), Lease.active_at.is_not(None)).order_by(Lease.created_at)
    for lease in s.scalars(q).all():
        start = _ts(lease.active_at)
        end = min(_ts(lease.released_at), as_of) if lease.released_at else as_of
        if end <= start:
            continue  # it began after the cut (it counts from tomorrow), or it never ran
        row = nodes.setdefault(lease.node_id, {"node_id": lease.node_id, "rentals": 0, "rented_seconds": 0})
        row["rentals"] += 1
        day = start.astimezone(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        while day < end:  # the lease, one UTC day at a time
            a, b = max(start, day), min(end, day + one_day)
            seconds = (b - a).total_seconds() - sum(max(0.0, (min(b, y) - max(a, x)).total_seconds()) for x, y in away.get(lease.node_id, []))
            seconds = max(0, round(seconds))
            row["rented_seconds"] += seconds
            days[day] = days.get(day, 0) + seconds
            day += one_day

    def figures(seconds: int) -> dict:
        return {"rented_seconds": seconds, "rented_hours": round(seconds / 3600, 2), "revenue_cents": round(seconds * price_cents / 3600)}

    rows = sorted(({**r, **figures(r["rented_seconds"])} for r in nodes.values()), key=lambda r: (-r["rented_seconds"], r["node_id"]))
    series, day = [], min(days, default=as_of)
    while day < as_of:
        series.append({"date": day.date().isoformat(), **figures(days.get(day, 0))})
        day += one_day
    return {"as_of": _iso(as_of), "next_update": _iso(as_of + one_day), "hourly_price_cents": price_cents,
            "rentals": sum(r["rentals"] for r in rows), **figures(sum(r["rented_seconds"] for r in rows)), "nodes": rows, "days": series}
