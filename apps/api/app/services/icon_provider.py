"""Offline selfh.st metadata and conservative Asset icon matching."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
import unicodedata

INDEX_FILE = Path(__file__).resolve().parents[1] / "icon_data/selfhst.json"
ID_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"
MAX_ID_LENGTH = 64
MAX_INDEX_BYTES = 512 * 1024
SEARCH_LIMIT = 30
ORIGIN = "https://raw.githubusercontent.com/selfhst/icons"
logger = logging.getLogger(__name__)


def normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    letters = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", letters))


@dataclass(frozen=True)
class ProviderIcon:
    id: str
    name: str
    aliases: tuple[str, ...]
    suggest: bool
    preview: bool
    terms: tuple[str, ...]


class IconIndex:
    def __init__(self, revision, icons):
        self.revision = revision
        self.icons = {icon.id: icon for icon in icons}
        matches = defaultdict(set)
        for icon in icons:
            # Include all public titles and identifiers in collision detection,
            # even when Atlas has not reviewed them for discovery suggestions.
            for term in icon.terms:
                matches[term.replace(" ", "")].add(icon)
        self.matches = matches

    def source(self, icon: ProviderIcon, *, preview=False) -> str:
        directory = "sizes/webp-160" if preview else "webp"
        return f"{ORIGIN}/{self.revision}/{directory}/{icon.id}.webp"

    def search(self, query):
        if not query.strip():
            return list(self.icons.values())[:SEARCH_LIMIT]
        query = normalize(query)
        if not query:
            return []
        compact = query.replace(" ", "")
        ranked = []
        for icon in self.icons.values():
            rank = min(_rank(term, query, compact) for term in icon.terms)
            if rank < 5:
                ranked.append((rank, icon.name.casefold(), icon.id, icon))
        return [entry[-1] for entry in sorted(ranked)[:SEARCH_LIMIT]]

    def match(self, name):
        if not isinstance(name, str) or not 1 <= len(name) <= 255:
            return None
        name = normalize(name)
        matches = self.matches.get(name.replace(" ", ""))
        if matches is None:
            # Treat one separated numeric instance suffix as presentation only.
            base = re.sub(r" [0-9]{1,4}$", "", name)
            matches = self.matches.get(base.replace(" ", ""))
        if matches and len(matches) == 1:
            icon = next(iter(matches))
            if icon.suggest:
                return icon
        return None


def _rank(term, query, compact):
    if term == query:
        return 0
    squeezed = term.replace(" ", "")
    if squeezed == compact:
        return 1
    if term.startswith(query) or squeezed.startswith(compact):
        return 2
    if all(any(word.startswith(part) for word in term.split()) for part in query.split()):
        return 3
    return 4 if query in term or compact in squeezed else 5


def _valid_label(value):
    return (isinstance(value, str) and 0 < len(value) <= 96 and value == value.strip()
            and all(char.isprintable() for char in value) and bool(normalize(value)))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate icon metadata key")
        result[key] = value
    return result


def load_index(path=INDEX_FILE):
    with path.open("rb") as file:
        raw = file.read(MAX_INDEX_BYTES + 1)
    if len(raw) > MAX_INDEX_BYTES:
        raise ValueError("Icon index is too large")
    payload = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(payload, dict) or payload.keys() != {"revision", "source_sha256", "icons"}:
        raise ValueError("Invalid icon index fields")
    for key, width in (("revision", 40), ("source_sha256", 64)):
        if not isinstance(payload[key], str) or not re.fullmatch(f"[a-f0-9]{{{width}}}", payload[key]):
            raise ValueError("Invalid icon index provenance")
    if not isinstance(payload["icons"], list) or not 1 <= len(payload["icons"]) <= 6000:
        raise ValueError("Invalid icon index size")
    icons = []
    previous = ""
    for row in payload["icons"]:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError("Invalid icon record")
        identifier, name, aliases, suggest, preview = row
        if (not isinstance(identifier, str) or len(identifier) > MAX_ID_LENGTH
                or not re.fullmatch(ID_PATTERN, identifier) or identifier <= previous or not _valid_label(name)
                or not isinstance(aliases, list) or len(aliases) > 12 or not all(map(_valid_label, aliases))
                or type(suggest) is not bool or type(preview) is not bool):
            raise ValueError("Invalid icon metadata entry")
        previous = identifier
        terms = tuple(dict.fromkeys(map(normalize, (name, identifier, *aliases))))
        icons.append(ProviderIcon(identifier, name, tuple(aliases), suggest, preview, terms))
    return IconIndex(payload["revision"], icons)


@lru_cache(maxsize=1)
def index():
    try:
        return load_index()
    except (OSError, ValueError, RecursionError):
        logger.warning("Bundled selfh.st icon index unavailable")
        return None


def proposal_match(item):
    if item.entity_type != "asset" or item.category != "newly_discovered" or item.entity_id is not None:
        return None
    catalog = index()
    observed = item.observed_value_json
    return catalog.match(observed.get("name")) if catalog and isinstance(observed, dict) else None
