"""A bounded, signed inventory approval over canonical reconciliation proposals."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.auth import unauthorized
from app.authorization import refresh_mutation_principal
from app.models import AssetInterface, AssetRelationship, KnowledgeAssertion, Network
from app.schemas import (
    DISCOVERY_INVENTORY_APPROVAL_SECONDS, DISCOVERY_INVENTORY_LIMIT, DiscoveryInventoryPlan, DiscoveryInventoryProposal,
    DiscoveryInventoryReference,
)
from app.services import icon_provider
from app.services.discovery_review import _version
from app.services.entity_resolution import normalized_name, technical_link
from app.services.predicate_definitions import ASSET_FIELD_PREDICATES, predicate_cardinality
from app.services.reconciliation import (
    canonical_asset_snapshot, interface_configuration_fields, technical_configuration,
)
from app.utils.json_values import to_json_value


def _plan_signature(context, claims, identifier, issued_at, expires_at, items):
    # The signature binds the verified session claims without returning them
    # to the browser or storing any session material in the audit receipt.
    return _version("discovery-inventory-plan-v2", context.customer_id, context.site_id, claims.user_id,
                    claims.token_id, claims.session_version, claims.expires_at, claims.restore_epoch, identifier, issued_at,
                    expires_at, tuple(item.model_dump_json() for item in items))


def verify_plan(context, principal, plan):
    claims = principal.session_claims
    if claims is None or claims.user_id != principal.user.id:
        raise unauthorized()
    expected = _plan_signature(context, claims, plan.id, plan.issued_at, plan.expires_at, plan.items)
    if not compare_digest(plan.signature, expected) or plan.expires_at > claims.expires_at:
        raise HTTPException(409, "This inventory approval could not be verified. Review the inventory again.")
    require_current_plan(plan)


def require_current_plan(plan):
    now = datetime.now(timezone.utc).timestamp()
    if plan.issued_at > now:
        raise HTTPException(409, "This inventory approval has an invalid issuance time. Review the inventory again.")
    if plan.expires_at <= now:
        raise HTTPException(410, "This inventory approval expired. Review the inventory and confirm again.")


def _arm_transaction_timeout(db, expires_at):
    unsupported = "Guided inventory acceptance requires PostgreSQL 17 or later. Use individual Reconciliation decisions."
    if db.get_bind().dialect.name != "postgresql":
        raise HTTPException(409, unsupported)
    clock = db.execute(text("""
        SELECT pg_catalog.clock_timestamp(), pg_catalog.transaction_timestamp(), setting::integer
        FROM pg_catalog.pg_settings WHERE name = 'transaction_timeout'
    """)).one_or_none()
    if clock is None:
        raise HTTPException(409, unsupported)
    server_now, transaction_start, configured_ms = clock
    # The server sample precedes this application sample. Mapping the remaining
    # application lifetime onto it accounts conservatively for clock skew and
    # time spent before the timer is armed.
    expiry = datetime.fromtimestamp(expires_at, timezone.utc)
    deadline = min(expiry, server_now + (expiry - datetime.now(timezone.utc)))
    if configured_ms:
        deadline = min(deadline, transaction_start + timedelta(milliseconds=configured_ms))
        # PostgreSQL only arms a timer on an inactive-to-active transition.
        # Preserve the original absolute cap when replacing an active timer.
        db.execute(text("SELECT pg_catalog.set_config('transaction_timeout', '0', true)"))
    armed = db.execute(text("""
        WITH budget AS MATERIALIZED (
            SELECT floor(extract(epoch FROM (CAST(:deadline AS timestamptz) - pg_catalog.clock_timestamp()))
                         * 1000) - 2 AS milliseconds
        ), timeout AS MATERIALIZED (
            SELECT milliseconds, pg_catalog.set_config('transaction_timeout', milliseconds::integer::text, true)
            FROM budget WHERE milliseconds > 0
        )
        SELECT pg_catalog.clock_timestamp() + milliseconds * interval '1 millisecond'
               <= CAST(:deadline AS timestamptz)
        FROM timeout
    """), {"deadline": deadline}).scalar_one_or_none()
    # The sample after set_config bounds arming latency. A zero setting would
    # disable the guard, so an exhausted or unverifiable budget must abort.
    if not armed:
        raise HTTPException(410, "The inventory write deadline elapsed. Review the inventory and confirm again.")


@contextmanager
def inventory_write_deadline(db, plan, session_expires_at):
    try:
        _arm_transaction_timeout(db, min(plan.expires_at, session_expires_at))
        yield
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None) or ""
        if not (exc.connection_invalidated or sqlstate.startswith("08") or sqlstate in {"25P04", "40003"}):
            raise
        db.invalidate()
        if sqlstate == "25P04":
            now = datetime.now(timezone.utc).timestamp()
            if session_expires_at <= now:
                raise unauthorized() from None
            if plan.expires_at <= now:
                raise HTTPException(410, "This inventory approval expired. Check the inventory result before reviewing again.") from None
        # A connection can also fail after PostgreSQL has committed. Only a
        # separately authorized receipt read can settle an unknown outcome.
        raise HTTPException(503, "Atlas could not confirm the inventory result. Check for a committed receipt.") from None


def _value(value):
    return value if isinstance(value, dict) else {}


def _link_target(review, item, claim, kind, external):
    link = review.links.get(review.alias(item.customer_id, item.site_id, claim.data_source_id, kind, external))
    if not link:
        return None
    identifier = {"asset": link.entity_id, "network": link.network_id, "asset_interface": link.interface_id}[kind]
    return review.target(item, claim, kind, external, identifier) if identifier else None


class DiscoveryInventory:
    def __init__(self, discovery):
        self.discovery = discovery
        self.review = review = discovery.review
        self.entries, self.exceptions, self.icons = {}, {}, {}
        self.groups, self.items = defaultdict(list), {}
        if review is None:
            self.scheduled, self.remaining = [], 0
            self.version = _version("discovery-inventory", False)
            return

        network_names = set(discovery.db.scalars(select(Network.name).where(
            Network.customer_id == discovery.context.customer_id, Network.site_id == discovery.context.site_id,
        )))
        self.interface_names = set(discovery.db.execute(select(AssetInterface.asset_id, AssetInterface.name).where(
            AssetInterface.asset_id.in_(review.assets),
        )).tuples())
        self.accepted_claims = defaultdict(set)
        for kind, subject, predicate, identifier in discovery.db.execute(select(
            KnowledgeAssertion.subject_type, KnowledgeAssertion.subject_id, KnowledgeAssertion.predicate, KnowledgeAssertion.id,
        ).where(
            KnowledgeAssertion.customer_id == discovery.context.customer_id,
            KnowledgeAssertion.site_id == discovery.context.site_id,
            KnowledgeAssertion.is_accepted.is_(True), KnowledgeAssertion.subject_id.is_not(None),
        )):
            self.accepted_claims[kind, subject, predicate].add(identifier)
        self.relationships = defaultdict(set)
        for source, target, kind in discovery.db.execute(select(
            AssetRelationship.source_asset_id, AssetRelationship.target_asset_id, AssetRelationship.relationship_type,
        ).where(AssetRelationship.customer_id == discovery.context.customer_id,
                AssetRelationship.site_id == discovery.context.site_id)):
            self.relationships[source, target].add(kind)
        self.items = {item.id: item for item in discovery._outstanding_items()}
        self._managed_inventory(network_names)
        ready = set()
        self.scheduled = []
        # Identity proposals supply Assets and Networks, then Interfaces can
        # resolve owners and membership, then assertions and relationships.
        for actions in ({"create_asset", "associate_asset", "create_network"},
                        {"create_interface", "confirm_configuration"}, {"confirm_fact", "add_relationship"}):
            for entry in self.entries.values():
                if entry.action in actions and dependencies(entry) <= ready:
                    ready.add(entry.id)
                    self.scheduled.append(entry)
        for identifier in self.entries.keys() - ready:
            self.exceptions[identifier] = "A prerequisite needs individual review"
        self.remaining = max(0, len(self.scheduled) - DISCOVERY_INVENTORY_LIMIT)
        self.scheduled = self.scheduled[:DISCOVERY_INVENTORY_LIMIT]
        for entry in self.scheduled:
            self.groups[review.anchors[review.group_for_item[entry.id]]].append(entry)
        self.version = _version("discovery-inventory", tuple(
            (key, tuple((entry.model_dump_json(), self.icons.get(entry.id)) for entry in entries))
            for key, entries in self.groups.items()
        ))

    def _managed_inventory(self, network_names):
        collision_keys = defaultdict(list)
        for item in self.items.values():
            entry, reason = self._candidate(item, network_names)
            if reason:
                self.exceptions[item.id] = reason
                continue
            self.entries[item.id] = entry
            value = _value(item.observed_value_json)
            claim = self.review.claims[item.id]
            if entry.action == "create_asset":
                collision_keys["asset-external", item.candidate_external_id].append(item.id)
                collision_keys["asset-name", normalized_name(value.get("name")), value.get("asset_type")].append(item.id)
                if icon := self.review.icon_suggestion(item, resolve=self.discovery.asset_resolution):
                    self.icons[item.id] = {**icon, "preview": icon_provider.index().icons[icon["id"]].preview}
            elif entry.action == "create_network":
                collision_keys["network-name", value.get("name")].append(item.id)
            elif entry.action == "create_interface":
                owner = entry.references[0]
                collision_keys["interface-name", self._target_id(owner) or owner.prerequisite_id, value.get("name")].append(item.id)
            if entry.action in {"confirm_fact", "confirm_configuration"} and self._single(claim):
                subject = entry.references[-1]
                collision_keys["single-fact", claim.subject_type, self._target_id(subject) or subject.prerequisite_id,
                               claim.predicate].append(item.id)
            # Distinct open producers for a single source identity are ambiguous.
            if entry.action.startswith("create_") or entry.action == "associate_asset":
                collision_keys["source", claim.data_source_id, item.entity_type, item.candidate_external_id].append(item.id)
        for identifiers in collision_keys.values():
            if len(identifiers) > 1:
                for identifier in identifiers:
                    self.exceptions[identifier] = "More than one proposal matches this identity. Review the intended record individually."
                    self.entries.pop(identifier, None)

    def _candidate(self, item, network_names):
        review = self.review
        claim = review.claims[item.id]
        eligibility = review.eligibility(item, planned_dependencies=True)
        if not eligibility["can_accept"]:
            return None, eligibility["blocked_reason"]
        if item.category in {"contradiction", "possible_duplicate"} or item.status != "open":
            return None, "Review this decision individually"
        if not claim.data_source_id or not item.candidate_external_id:
            return None, "The source identity is incomplete"
        kind = item.entity_type
        value = _value(item.observed_value_json)
        specs = review.prerequisite_references(item)
        if (kind == "asset" or any(ref[0] == "asset" for ref in specs)) and not (
            self.discovery.principal.can("assets.view", item.customer_id, item.site_id)
        ):
            return None, "Permission required to review Asset identities"
        if (kind == "asset_interface" and claim.predicate == "configuration" and claim.fact_metadata is None
                and any(value.get(key) != _value(claim.value_json).get(key)
                        for key in ("asset_external_id", "network_external_id"))):
            return None, "The observed interface references changed. Review them individually."
        references = self._references(item, claim, specs)
        if references is None:
            return None, "A source identity or dependency is unresolved. Review the prerequisite individually."
        target = None
        identity = None
        if self.discovery.is_asset_proposal(item):
            resolution = self.discovery.asset_resolution(item)
            if resolution is None or resolution.status in {"conflict", "possible_duplicate"}:
                return None, "An existing Asset match requires an individual identity decision"
            target = resolution.asset
            if target is not None and target.status == "retired":
                return None, "A retired Asset requires an individual identity decision"
            if (target is not None and claim.predicate in ASSET_FIELD_PREDICATES
                    and getattr(target, claim.predicate) != claim.value_json):
                return None, "Observed identity differs from the existing Asset. Review it individually."
            if target is not None and any(self.accepted_claims["asset", target.id, key] - {claim.id}
                                          for key in ASSET_FIELD_PREDICATES | {claim.predicate}):
                return None, "An association could replace accepted Asset knowledge. Review it individually."
            identity = (resolution.status, target.id, target.name, target.asset_type, target.hostname) if target else (resolution.status,)
            action = "associate_asset" if target else "create_asset"
        elif kind == "asset_relationship" and item.category == "inferred_relationship":
            source, target_id = map(self._target_id, references)
            known_types = self.relationships.get((source, target_id))
            if known_types and value.get("relationship_type") not in known_types:
                return None, "A different relationship already connects these Assets. Review it individually."
            action = "add_relationship"
        elif kind in {"network", "asset_interface"} and claim.predicate == "configuration" and claim.fact_metadata is None:
            linked = _link_target(review, item, claim, kind, item.candidate_external_id)
            if item.category == "newly_discovered" and linked is None and item.entity_id is None and claim.subject_id is None:
                action = "create_network" if kind == "network" else "create_interface"
                if kind == "network" and value.get("name") in network_names:
                    return None, "A Network with this name already exists. Review its identity individually."
                if kind == "asset_interface" and self._interface_name_exists(references[0], value.get("name")):
                    return None, "An interface with this name already exists on the Asset. Review its identity individually."
            elif linked is not None and self._config_matches(item, linked, references):
                action = "confirm_configuration"
                references.append(DiscoveryInventoryReference(kind=kind, target_id=linked.id, prerequisite_id=None,
                                                             name=getattr(linked, "name", kind)))
            else:
                return None, "Review changes to existing network configuration individually"
        elif item.category == "changed" and references and (
            kind == "asset" or (kind in {"network", "asset_interface"} and claim.fact_metadata is not None)
        ):
            if kind == "asset" and claim.fact_metadata is not None and (
                value.get("field") != claim.predicate or "." not in claim.predicate
            ):
                return None, "This source fact requires an individual review"
            if claim.fact_metadata is None:
                asset = review.assets.get(references[0].target_id) if references else None
                if canonical_asset_snapshot(item, asset) != value:
                    return None, "Review changes to accepted Asset fields individually"
            action = "confirm_fact"
        else:
            return None, "This action requires an individual decision"

        if action in {"confirm_fact", "confirm_configuration"} and self._single(claim):
            if self.accepted_claims[claim.subject_type, self._target_id(references[-1]), claim.predicate] - {claim.id}:
                return None, "This proposal would replace accepted knowledge. Review it individually."
        claim_identity = (claim.id, claim.data_source_id, claim.discovery_run_id, claim.predicate, claim.fact_metadata,
                          claim.subject_type, claim.subject_id, claim.subject_external_id, claim.object_type,
                          claim.object_id, claim.object_external_id, claim.identity_epoch, item.entity_id,
                          item.candidate_external_id, item.category, item.current_value_json)
        version = _version("discovery-inventory-item", review.version(item), claim_identity, identity)
        return DiscoveryInventoryProposal(id=item.id, version=version, action=action, references=references,
                                          asset_id=target.id if target else None), None

    def _references(self, item, claim, specs):
        review = self.review
        refs = []
        for kind, external, identifier in specs:
            target = review.target(item, claim, kind, external, identifier)
            if item.entity_type in {"network", "asset_interface"}:
                linked = _link_target(review, item, claim, kind, external)
                if target is not None and (linked is None or linked.id != target.id):
                    return None
                target = linked
            if target is not None:
                if kind == "asset" and target.status == "retired":
                    return None
                refs.append(DiscoveryInventoryReference(kind=kind, target_id=target.id, prerequisite_id=None,
                                                         name=target.name[:255]))
                continue
            alias = review.alias(item.customer_id, item.site_id, claim.data_source_id, kind, external)
            # Do not reinterpret an explicit or historically attributed identity.
            if identifier is not None or external is None or review.link_history.get(alias):
                return None
            parent = review.parents.get(alias)
            if parent is None or parent.id == item.id or parent.entity_type != kind:
                return None
            refs.append(DiscoveryInventoryReference(kind=kind, target_id=None, prerequisite_id=parent.id,
                                                     name=review.display(review.group_for_item[parent.id])["name"][:255]))
        return refs

    def _interface_name_exists(self, owner, name):
        if owner.target_id is not None:
            return (owner.target_id, name) in self.interface_names
        if identifier := self._target_id(owner):
            return self.discovery.db.scalar(select(AssetInterface.id).where(
                AssetInterface.asset_id == identifier, AssetInterface.name == name,
            ).limit(1)) is not None
        parent = self.items.get(owner.prerequisite_id)
        return parent is not None and any(
            row.get("name") == name for row in _value(parent.observed_value_json).get("interfaces", [])
        )

    def _config_matches(self, item, linked, references):
        claim = self.review.claims[item.id]
        if item.category != "changed" or item.entity_id != linked.id or any(ref.target_id is None for ref in references):
            return False
        if item.entity_type == "network":
            return all(getattr(linked, name) == claim.value_json.get(name)
                       for name in ("name", "network_type", "vlan_id", "cidr", "gateway"))
        proposed = interface_configuration_fields(claim.value_json, asset_id=references[0].target_id,
            network_id=references[1].target_id if len(references) > 1 else linked.network_id)
        return technical_configuration(linked) == to_json_value(proposed)

    def _target_id(self, reference):
        if reference.target_id or reference.kind != "asset":
            return reference.target_id
        parent = self.items.get(reference.prerequisite_id)
        resolution = self.discovery.asset_resolution(parent) if parent is not None else None
        return resolution.asset.id if resolution and resolution.asset else None

    @staticmethod
    def _single(claim):
        return predicate_cardinality(claim.predicate, object_type=claim.object_type) == "single"

    def page(self, *, search, source_id, category, offset, limit, decision_ids):
        review = self.review
        classified = self.discovery.classify()
        sources, categories, matching = {}, set(), []
        text = search.strip().casefold()
        for identifier, reason in reversed(list(self.exceptions.items())):
            item = self.items[identifier]
            claim = review.claims[identifier]
            source = review.sources.get(claim.data_source_id)
            if source:
                sources[source.id] = source.name
            categories.add(item.category)
            if (source_id and source_id != claim.data_source_id) or (category and category != item.category):
                continue
            name = review.display(review.group_for_item[identifier])["name"]
            if not text or text in name.casefold():
                matching.append((item, reason, name))
        return {
            "items": [self.discovery.present_item(item, reason, name) for item, reason, name in matching[offset:offset + limit]],
            "needs_review": len(matching), "sources": sources, "categories": sorted(categories),
            "summary": self.discovery.summary(classified),
            "decisions": {identifier: review.items[identifier].status for identifier in decision_ids
                          if review is not None and identifier in review.items
                          and review.claims[identifier].discovery_run_id in self.discovery.runs},
            "groups": sorted((self._group(entries) for entries in self.groups.values()), key=lambda group: (
                group["entity_type"] != "asset", group["entity_type"] != "network", group["name"].casefold(), group["id"],
            )),
            "inventory_version": self.version,
            "new_assets": sum(entry.action == "create_asset" for entry in self.scheduled),
            "associated_facts": sum(entry.action in {"confirm_fact", "confirm_configuration", "create_interface", "add_relationship"}
                                    for entry in self.scheduled),
            "remaining_inventory": self.remaining, "exception_total": len(self.exceptions),
        }

    def _group(self, entries):
        review = self.review
        key = review.group_for_item[entries[0].id]
        return {**review.display(key), "id": review.anchors[key], "items": [self._detail(entry) for entry in entries]}

    def _detail(self, entry):
        item = self.items[entry.id]
        row = self.review.present_item(item)
        proposed = row["proposed"]
        if entry.action in {"create_interface", "confirm_configuration"} and item.entity_type == "asset_interface":
            proposed = {key: val for key, val in proposed.items() if key not in {
                "asset_id", "network_id", "network_external_id", "network_reference_status",
            }}
            for reference in entry.references:
                if reference.kind in {"asset", "network"}:
                    proposed[reference.kind] = reference.name
        return {"id": entry.id, "label": row["label"], "proposed": proposed, "source_name": row["source_name"],
                "action": entry.action, "references": entry.references, "target_asset_id": entry.asset_id,
                "target_asset_name": self.discovery.asset_resolution(item).asset.name if entry.asset_id else None,
                "icon_suggestion": self.icons.get(entry.id)}

    def prepare(self, selection, context, principal):
        if not compare_digest(selection.version, self.version):
            raise HTTPException(409, "Discovery inventory changed. Refresh and review the new selection.")
        selected = set(selection.group_ids)
        if len(selected) != len(selection.group_ids) or not selected <= self.groups.keys():
            raise HTTPException(422, "Select available inventory groups")
        selected_ids = {entry.id for group_id in selected for entry in self.groups[group_id]}
        planned, available = [], set()
        for entry in self.scheduled:
            if entry.id in selected_ids and dependencies(entry) <= available:
                available.add(entry.id)
                planned.append(entry.model_copy(update={"icon_id": selection.icons.get(entry.id)}))
        if not planned:
            raise HTTPException(422, "Select the prerequisites for at least one inventory proposal")
        if any(identifier not in available or self.icons.get(identifier, {}).get("id") != icon
               for identifier, icon in selection.icons.items()):
            raise HTTPException(409, "An icon suggestion changed or is outside the selected inventory")
        principal = refresh_mutation_principal(principal, self.discovery.db)
        claims = principal.session_claims
        if claims is None or claims.user_id != principal.user.id:
            raise unauthorized()
        issued_at = int(datetime.now(timezone.utc).timestamp())
        expires_at = min(issued_at + DISCOVERY_INVENTORY_APPROVAL_SECONDS, claims.expires_at)
        if expires_at <= issued_at:
            raise unauthorized()
        identifier = uuid4()
        return DiscoveryInventoryPlan(
            id=identifier, issued_at=issued_at, expires_at=expires_at, items=planned,
            signature=_plan_signature(context, claims, identifier, issued_at, expires_at, planned),
        )


def dependencies(entry):
    return {ref.prerequisite_id for ref in entry.references if ref.prerequisite_id is not None}


def applied_target(db, item, claim, kind, external):
    link = technical_link(db, data_source_id=claim.data_source_id, customer_id=item.customer_id,
                          site_id=item.site_id, entity_type=kind, external_id=external)
    return ({"asset": link.entity_id, "network": link.network_id, "asset_interface": link.interface_id}[kind]
            if link else None)


def verify_effect(entry, item, accepted, resolved):
    """Check the canonical outcome inside its savepoint before releasing writes."""
    expected = [ref.target_id or resolved[ref.prerequisite_id] for ref in entry.references]
    if entry.action == "associate_asset":
        matches = item.entity_id == entry.asset_id
    elif entry.action == "add_relationship":
        matches = [accepted.source_asset_id, accepted.target_asset_id] == expected
    elif entry.action == "create_interface" or (entry.action == "confirm_configuration" and item.entity_type == "asset_interface"):
        interface_refs = expected if entry.action == "create_interface" else expected[:-1]
        matches = [accepted.asset_id, *([accepted.network_id] if len(interface_refs) > 1 else [])] == interface_refs
        if entry.action == "confirm_configuration":
            matches = matches and item.entity_id == expected[-1]
    elif entry.action in {"confirm_fact", "confirm_configuration"}:
        matches = item.entity_id == expected[-1]
    else:
        matches = item.entity_id is not None
    if not matches:
        raise HTTPException(409, "The canonical target changed. Review this proposal and its prerequisites again.")
