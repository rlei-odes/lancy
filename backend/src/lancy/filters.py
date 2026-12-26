"""Metadata filters per KB.

An admin chooses which metadata fields a KB offers as filters (`kb.filters`
in the app database): Lancy's fixed fields (`FIELDS`) or a key of what a DMS
pushes outside them (`extra.<key>`, nested keys dotted). A field can also be
required at the intake: a push without it is refused.

A filter names values per field: a keyword field matches any of its values, a
date field a range or any of the years given; all fields must match. It sits
inside both sub-queries of the hybrid search next to the KB filter, so a
chunk outside it is never a candidate; a chunk without the field does not
match. A conversation keeps the filter it was started with.

A KB can start new inquiries with the last so many years of one of its date
filters (`KbFilter.last_years`, `default_filters`): the chat and the document
search set it beforehand, and the user can change or clear it. Only the UI
does: a request to the API is filtered by what it names, nothing else.

The values offered come from OpenSearch aggregations over the KB's current
versions, with document counts; for `extra` keys from the pushed metadata in
the app database, since OpenSearch cannot aggregate the keys of a
`flat_object` field (it returns placeholder buckets; build-vs-use).
"""

import asyncio
import re
from collections import Counter
from datetime import date
from typing import Literal

from opensearchpy import AsyncOpenSearch
from pydantic import BaseModel, ConfigDict, Field

from lancy import intake

Kind = Literal["keyword", "date"]

# The fixed fields a filter can use, and how each is matched.
FIELDS: dict[str, Kind] = {
    "document_type": "keyword",
    "document_class": "keyword",
    "status": "keyword",
    "language": "keyword",
    "detected_language": "keyword",
    "author": "keyword",
    "document_created_at": "date",
    "document_released_at": "date",
}

# Set by Lancy at ingest, so a push cannot be required to carry it.
DERIVED = {"detected_language"}

_EXTRA = re.compile(r"extra\.[\w-]+(\.[\w-]+)*")

# Values listed per keyword field, at most.
MAX_VALUES = 500
# Documents an aggregation sees, at most (as the chunk browser's lists).
MAX_DOCUMENTS = 10_000


class KbFilter(BaseModel):
    """A field a KB offers as a filter."""
    field: str
    required: bool = False
    # A date field, one per KB: new inquiries start with its last so many years.
    last_years: int | None = Field(default=None, ge=1, le=100)


class DateFilter(BaseModel):
    """A range (either end open), or any of the years given; both, when both are set."""
    model_config = ConfigDict(populate_by_name=True, extra="forbid")
    from_: date | None = Field(default=None, alias="from")
    to: date | None = None
    years: list[int] = Field(default=[], max_length=200)


# A request's filter: per field, its values (keyword) or a DateFilter (date).
Filters = dict[str, list[str] | DateFilter]


def kind(field: str) -> Kind:
    return FIELDS.get(field, "keyword")


def check_config(offered: list[KbFilter]) -> None:
    """Raise ValueError for a field that is not a filter field, one listed
    twice, a derived field required at the intake, or a default period on
    a field that is no date or on more than one."""
    seen = set()
    for f in offered:
        if f.field not in FIELDS and not _EXTRA.fullmatch(f.field):
            raise ValueError(f"{f.field} is not a filter field (one of {', '.join(FIELDS)}, or extra.<key>)")
        if f.field in seen:
            raise ValueError(f"{f.field} is listed twice")
        if f.required and f.field in DERIVED:
            raise ValueError(f"{f.field} is set by Lancy and cannot be required at the intake")
        if f.last_years and kind(f.field) != "date":
            raise ValueError(f"{f.field} is not a date: it has no last years")
        seen.add(f.field)
    if sum(1 for f in offered if f.last_years) > 1:
        raise ValueError("only one date field can preselect its last years")


def default_filters(offered: list[KbFilter], today: date) -> Filters:
    """The filter a new inquiry starts with: the last years of the date field
    chosen for it, up to `today`; empty without one."""
    out: Filters = {}
    for f in offered:
        if f.last_years:
            year = today.year - f.last_years
            leap_day = (today.month, today.day) == (2, 29)
            out[f.field] = DateFilter(from_=date(year, 2, 28) if leap_day else today.replace(year=year))
    return out


def check(filters: Filters, offered: list[KbFilter]) -> Filters:
    """The filter without empty fields; ValueError for a field the KB does
    not offer or a value of the wrong kind."""
    fields = {f.field for f in offered}
    out: Filters = {}
    for field, value in filters.items():
        if field not in fields:
            raise ValueError(f"the KB offers no filter on {field}")
        match kind(field), value:
            case "keyword", list():
                if value:
                    out[field] = value
            case "date", DateFilter():
                if value.from_ or value.to or value.years:
                    out[field] = value
            case "keyword", _:
                raise ValueError(f"{field} takes a list of values")
            case _:
                raise ValueError(f"{field} takes a date range or years: {{from, to, years}}")
    return out


def clauses(filters: Filters) -> list[dict]:
    """OpenSearch filter clauses, one per field."""
    out = []
    for field, value in filters.items():
        match value:
            case list():
                out.append({"terms": {field: value}})
            case DateFilter():
                if value.from_ or value.to:
                    bounds = {k: v.isoformat() for k, v in (("gte", value.from_), ("lte", value.to)) if v}
                    out.append({"range": {field: bounds}})
                if value.years:
                    out.append({"bool": {"should": [
                        {"range": {field: {"gte": f"{y}-01-01", "lt": f"{y + 1}-01-01"}}} for y in sorted(set(value.years))
                    ], "minimum_should_match": 1}})
    return out


def matches(metadata: dict, filters: Filters) -> bool:
    """Whether pushed metadata is under the filter, as `clauses` decides it
    for a version's chunks: for versions the index does not hold yet, or not
    any more (queued, failed). A field Lancy sets itself is not in it."""
    for field, value in filters.items():
        found = (_extra_values(metadata, field.split(".")[1:]) if field.startswith("extra.")
                 else [str(v) for v in [metadata.get(field)] if v is not None])
        if isinstance(value, list):
            if not set(found) & set(value):
                return False
            continue
        try:
            day = date.fromisoformat(found[0][:10])
        except (IndexError, ValueError):
            return False
        if (value.from_ and day < value.from_) or (value.to and day > value.to) or (
                value.years and day.year not in value.years):
            return False
    return True


def dump(filters: Filters) -> dict:
    """The filter as JSON, for the app database and responses."""
    return {k: v if isinstance(v, list) else v.model_dump(mode="json", by_alias=True, exclude_defaults=True)
            for k, v in filters.items()}


def load(data: dict | None) -> Filters:
    """A filter stored by `dump`."""
    return {k: v if isinstance(v, list) else DateFilter.model_validate(v) for k, v in (data or {}).items()}


def _extra_values(metadata: dict, path: list[str]) -> list[str]:
    """The scalar values at a dotted key of the pushed metadata outside the
    fixed set; a list gives each of its items."""
    _, value, _ = intake.split_metadata(metadata)
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    items = value if isinstance(value, list) else [value]
    return [str(v) for v in items if v is not None and not isinstance(v, (dict, list))]


def _extra_keys(value, prefix: str = "extra") -> list[str]:
    if not isinstance(value, dict):
        return [prefix]
    return [k for key, v in value.items() for k in _extra_keys(v, f"{prefix}.{key}")]


def missing(metadata: dict, offered: list[KbFilter]) -> list[str]:
    """The required fields a push's metadata lacks."""
    out = []
    for f in offered:
        if not f.required:
            continue
        present = (bool(_extra_values(metadata, f.field.split(".")[1:])) if f.field.startswith("extra.")
                   else metadata.get(f.field) not in (None, ""))
        if not present:
            out.append(f.field)
    return out


_CURRENT = {"must_not": [{"term": {"superseded": True}}, {"term": {"invalid": True}}]}


async def facets(os_client: AsyncOpenSearch, index: str, kb: str, offered: list[KbFilter]) -> list[dict]:
    """Each filter the KB offers, with what a user can choose, counted in
    documents of the current versions: values (keyword), or years and the
    earliest and latest date (date)."""
    aggs: dict = {}
    for f in offered:
        if f.field.startswith("extra."):
            continue
        per_doc = {"documents": {"cardinality": {"field": "doc"}}}
        if kind(f.field) == "date":
            aggs[f.field] = {"date_histogram": {"field": f.field, "calendar_interval": "year", "format": "yyyy",
                                                "min_doc_count": 1}, "aggs": per_doc}
            aggs[f"{f.field}:min"] = {"min": {"field": f.field, "format": "yyyy-MM-dd"}}
            aggs[f"{f.field}:max"] = {"max": {"field": f.field, "format": "yyyy-MM-dd"}}
        else:
            aggs[f.field] = {"terms": {"field": f.field, "size": MAX_VALUES, "order": {"_key": "asc"}}, "aggs": per_doc}
    result = {}
    if aggs:
        body = {"size": 0, "query": {"bool": {"filter": [{"term": {"kb": kb}}], **_CURRENT}}, "aggs": aggs}
        result = (await os_client.search(index=index, body=body))["aggregations"]
    extra = [f for f in offered if f.field.startswith("extra.")]
    current = [v for v in await asyncio.to_thread(intake.list_versions, kb) if v["current"]] if extra else []

    out = []
    for f in offered:
        entry = {"field": f.field, "kind": kind(f.field), "required": f.required}
        if f.field.startswith("extra."):
            counts = Counter(v for version in current
                             for v in set(_extra_values(version["metadata"], f.field.split(".")[1:])))
            entry["values"] = [{"value": v, "documents": n} for v, n in sorted(counts.items())][:MAX_VALUES]
        elif entry["kind"] == "date":
            entry["years"] = [{"year": int(b["key_as_string"]), "documents": b["documents"]["value"]}
                              for b in result[f.field]["buckets"]]
            entry["min"] = result[f"{f.field}:min"].get("value_as_string")
            entry["max"] = result[f"{f.field}:max"].get("value_as_string")
        else:
            entry["values"] = [{"value": b["key"], "documents": b["documents"]["value"]}
                               for b in result[f.field]["buckets"]]
        out.append(entry)
    return out


async def candidates(os_client: AsyncOpenSearch, index: str, kb: str) -> dict:
    """The fields a KB could offer as filters, each with the number of
    current documents that carry it: the fixed fields from the index, the
    `extra` keys from the pushed metadata (admin)."""
    aggs = {f: {"filter": {"exists": {"field": f}}, "aggs": {"documents": {"cardinality": {"field": "doc"}}}}
            for f in FIELDS}
    body = {"size": 0, "query": {"bool": {"filter": [{"term": {"kb": kb}}], **_CURRENT}},
            "aggs": {"documents": {"cardinality": {"field": "doc"}}, **aggs}}
    result = (await os_client.search(index=index, body=body))["aggregations"]
    current = [v for v in await asyncio.to_thread(intake.list_versions, kb) if v["current"]]
    extra = Counter(k for v in current for k in set(_extra_keys(intake.split_metadata(v["metadata"])[1]))
                    if k != "extra")
    fields = [{"field": f, "kind": kind(f), "documents": result[f]["documents"]["value"]} for f in FIELDS]
    fields += [{"field": k, "kind": "keyword", "documents": n} for k, n in sorted(extra.items())]
    return {"documents": result["documents"]["value"], "fields": fields}
