"""The careers-page runs: discover each company's hiring system once, then read its jobs daily.

Both take their dependencies (HTTP client, store) as arguments. Network work runs on a few
threads; everything that touches the store happens on the calling thread afterwards.
"""

import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from agent.company_keys import company_key
from agent.discover import KNOWN, discover, slugs_for
from agent.feeds import Job, can_read, read_jobs
from agent.job_filter import relevant
from agent.store import ID, KIND, Store

COMPANY, ROLE = "company", "role"
# Column names in the owner's Companies tab.
COL_NAME, COL_TIER, COL_URL, COL_CONNECTION = (
    "Company Name",
    "Tier",
    "Careers Page URL",
    "connection",
)
TIERS = ("A", "B", "C")
RETRY_AFTER_DAYS = 7


def companies_from_tab(rows: list[list[str]]) -> list[dict[str, str]]:
    """Companies from the sheet's Companies tab, matched by column name, with a known tier."""
    if not rows:
        return []
    header = [cell.strip() for cell in rows[0]]
    at = {name: header.index(name) for name in (COL_NAME, COL_TIER) if name in header}
    if len(at) < 2:
        raise ValueError(
            f"The Companies tab needs '{COL_NAME}' and '{COL_TIER}' columns"
        )
    optional = {
        name: header.index(name) for name in (COL_URL, COL_CONNECTION) if name in header
    }
    companies, seen = [], set()
    for row in rows[1:]:
        row = row + [""] * (len(header) - len(row))
        name, tier = row[at[COL_NAME]].strip(), row[at[COL_TIER]].strip().upper()
        key = company_key(name)
        if not key or tier not in TIERS or key in seen:
            continue
        seen.add(key)
        companies.append(
            {
                "key": key,
                "name": name,
                "tier": tier,
                "careers_url": row[optional[COL_URL]].strip()
                if COL_URL in optional
                else "",
                "connection": (
                    row[optional[COL_CONNECTION]].strip()
                    if COL_CONNECTION in optional
                    else ""
                ),
            }
        )
    return companies


def companies_from_file(path: Path) -> list[dict[str, str]]:
    """Extra companies from a TOML file of [[company]] entries (name, tier, careers_url)."""
    if not path.exists():
        return []
    with path.open("rb") as file:
        entries = tomllib.load(file).get("company", [])
    companies = []
    for entry in entries:
        name, tier = (
            str(entry.get("name", "")).strip(),
            str(entry.get("tier", "")).upper(),
        )
        key = company_key(name)
        if key and tier in TIERS:
            companies.append(
                {
                    "key": key,
                    "name": name,
                    "tier": tier,
                    "careers_url": str(entry.get("careers_url", "")).strip(),
                    "connection": "",
                }
            )
    return companies


def merge_companies(*lists: list[dict[str, str]]) -> list[dict[str, str]]:
    """Companies from several sources, each once; an earlier source wins over a later one."""
    merged: dict[str, dict[str, str]] = {}
    for companies in lists:
        for company in companies:
            merged.setdefault(company["key"], company)
    return list(merged.values())


def managed_companies(store: Store, *sources: list[dict[str, str]]) -> list[dict[str, str]]:
    """Combine seed lists with dashboard records; dashboard edits and inactive flags win."""
    seeded = {item["key"]: item for item in merge_companies(*sources)}
    for key, saved in _records(store, COMPANY).items():
        if key in seeded:
            seeded[key] = {**seeded[key], **{field: saved[field] for field in
                ("name", "tier", "careers_url", "connection", "active") if field in saved}}
        else:
            seeded[key] = {"key": key, **saved}
    return [item for item in seeded.values() if item.get("active", True)]


def _records(store: Store, kind: str) -> dict[str, dict[str, Any]]:
    return {
        record[ID]: {k: v for k, v in record.items() if k not in (KIND, ID)}
        for record in store.list(kind)
    }


def discover_companies(
    http,
    store: Store,
    companies: list[dict[str, str]],
    today: date,
    *,
    redo: bool = False,
    dry_run: bool = True,
    workers: int = 8,
    pages_from=None,
    max_pages: int | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Company records by key, with a recipe for each. A company that already has a recipe is
    not looked at again unless `redo`; its tier, URL and connection are still refreshed."""
    known = _records(store, COMPANY)
    retry_before = (today - timedelta(days=RETRY_AFTER_DAYS)).isoformat()

    def needs_a_look(company: dict[str, str]) -> bool:
        record = known.get(company["key"], {})
        if redo or "recipe" not in record:
            return True
        slugs = slugs_for(company["name"])
        verified = KNOWN.get(slugs[0]) if slugs else None
        if verified and any(record["recipe"].get(k) != v for k, v in verified.items()):
            return True  # a recipe checked by hand has been added or changed since
        # No readable feed last time: a board can be empty one week and not the next.
        return (
            not can_read(record["recipe"])
            and record.get("discovered_on", "") <= retry_before
        )

    todo = [company for company in companies if needs_a_look(company)]

    limits = {"max_pages": max_pages} if max_pages else {}

    def look(company: dict[str, str]) -> dict:
        return discover(
            http, company["name"], company["careers_url"], pages_from, **limits
        )

    if progress:
        progress(
            "discover",
            f"Checking discovery recipes for {len(companies)} companies; {len(todo)} need a new lookup",
        )
    if workers <= 1:
        # In this thread: a browser can only be driven from the thread that started it.
        recipes = []
        for index, company in enumerate(todo, 1):
            recipe = look(company)
            recipes.append(recipe)
            if progress:
                progress(
                    "discover",
                    f"{index}/{len(todo)} {company['name']}: {recipe['system']}",
                )
    else:
        with ThreadPoolExecutor(workers) as pool:
            futures = {
                pool.submit(look, company): index for index, company in enumerate(todo)
            }
            recipes = [None] * len(todo)
            for completed, future in enumerate(as_completed(futures), 1):
                index = futures[future]
                recipe = future.result()
                recipes[index] = recipe
                if progress:
                    progress(
                        "discover",
                        f"{completed}/{len(todo)} {todo[index]['name']}: {recipe['system']}",
                    )
    found = {}
    for company, recipe in zip(todo, recipes, strict=True):
        earlier = known.get(company["key"], {}).get("recipe")
        # A new look that finds nothing never replaces an earlier one that named the system.
        if recipe["system"] == "unknown" and earlier and earlier["system"] != "unknown":
            recipe = earlier
        found[company["key"]] = recipe

    records = {}
    for company in companies:
        key = company["key"]
        record = {
            **known.get(key, {}),
            **{k: v for k, v in company.items() if k != "key"},
            "active": company.get("active", True),
        }
        if key in found:
            record["recipe"] = found[key]
            record["discovered_on"] = today.isoformat()
        # Stored so the dashboard can list uncovered companies without the feed code.
        record["readable"] = can_read(record.get("recipe") or {"system": "unknown"})
        records[key] = record
        if not dry_run:
            store.put(COMPANY, key, record)
    return records


def _read_one(http, company: dict[str, Any], today: date) -> tuple[list[Job], str]:
    try:
        return read_jobs(http, company["recipe"], company["name"], today), ""
    except Exception as error:  # noqa: BLE001 - one broken feed must not stop the others
        return [], f"{type(error).__name__}: {error}"[:200]


def read_roles(
    http,
    store: Store,
    today: date,
    *,
    tiers: tuple[str, ...] = TIERS,
    max_age_days: int | None = 30,
    dry_run: bool = True,
    workers: int = 8,
    now: datetime | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Read every readable company's feed and bring role records up to date.

    A role keeps the day it was first seen; a role still listed today gets `last_seen` today,
    so roles that disappear from a feed can be told apart from open ones.
    """
    companies = {
        key: company
        for key, company in _records(store, COMPANY).items()
        if company.get("tier") in tiers and can_read(company.get("recipe"))
        and company.get("active", True)
    }
    keys = list(companies)
    if progress:
        progress("feeds", f"Reading {len(keys)} readable company feeds")
    with ThreadPoolExecutor(max(1, workers)) as pool:
        futures = {
            pool.submit(_read_one, http, companies[key], today): index
            for index, key in enumerate(keys)
        }
        results = [None] * len(keys)
        for completed, future in enumerate(as_completed(futures), 1):
            index = futures[future]
            jobs, error = future.result()
            results[index] = (jobs, error)
            if progress:
                name = companies[keys[index]]["name"]
                summary = (
                    error
                    or f"{len(jobs)} jobs, {len(relevant(jobs, today, max_age_days))} relevant"
                )
                progress("feeds", f"{completed}/{len(keys)} {name}: {summary}")

    known = _records(store, ROLE)
    roles, new_ids, per_company, errors = dict(known), [], {}, {}
    for key, (jobs, error) in zip(keys, results, strict=True):
        company = companies[key]
        kept = relevant(jobs, today, max_age_days)
        per_company[company["name"]] = {"feed": len(jobs), "relevant": len(kept)}
        if error:
            errors[company["name"]] = error
        for job in kept:
            if job.id not in known and job.id not in new_ids:
                new_ids.append(job.id)
            roles[job.id] = {
                "company_key": key,
                "company": company["name"],
                "tier": company["tier"],
                "connection": company.get("connection", ""),
                "title": job.title,
                "location": job.location,
                "url": job.url,
                "posted": job.posted,
                "system": job.system,
                "first_seen": known.get(job.id, {}).get(
                    "first_seen", today.isoformat()
                ),
                "last_seen": today.isoformat(),
                "searched_at": now.isoformat() if now else datetime.now().astimezone().isoformat(),
                # The moment (not just the day) it first appeared: what "new since the
                # last check" is measured from. Roles stored before this existed have none.
                "first_seen_at": known.get(job.id, {}).get("first_seen_at")
                or (now.isoformat() if now and job.id not in known else ""),
            }
            if not dry_run:
                store.put(ROLE, job.id, roles[job.id])
        if not dry_run:
            store.put(
                COMPANY,
                key,
                {**company, "last_read_on": today.isoformat(), "last_error": error},
            )
    return {
        "roles": roles,
        "new": new_ids,
        "per_company": per_company,
        "errors": errors,
        "dry_run": dry_run,
    }


def open_roles(
    roles: dict[str, dict[str, Any]], today: date
) -> dict[str, dict[str, Any]]:
    """Roles still listed in their feed as of today's read."""
    return {
        role_id: role
        for role_id, role in roles.items()
        if role.get("last_seen") == today.isoformat()
    }
