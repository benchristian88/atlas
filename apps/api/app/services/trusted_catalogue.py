"""Instance-global durable refresh. No executable package or runtime authority."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
import hashlib
import json
import time
import uuid

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.audit import add_audit_event
from app.models import ConnectorCatalogueRevision as Revision, ConnectorCatalogueState as State
from app.services import catalogue_provider, catalogue_source as source
from app.services.backup_archive import BackupError
from app.services.backup_runtime import maintenance, normal_operation
from app.services.connector_contracts import ConnectorPackageError
from app.services.official_catalogue import parse_official_catalogue
from app.services.official_provenance import TrustProfile
from app.utils.json_values import to_json_value

LEASE_SECONDS = 300
COOLDOWN_SECONDS = 900
CONFLICTS = {"catalogue_rollback", "catalogue_substitution", "historical_identity_changed",
             "withdrawal_reactivated", "channel_changed", "historical_snapshot_mismatch",
             "checkpoint_inconsistent", "bootstrap_policy_rejected", "catalogue_sequence_gap",
             "unapproved_selection_root", "retained_selection_mismatch",
             "selection_contents_identity_mismatch", "selected_catalogue_digest_mismatch",
             "bootstrap_authorization_historical_identity_mismatch"}


def lock_checkpoint(db):
    # Serializes acceptance and the final executable activation decision.
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    db.execute(text("SET LOCAL statement_timeout = '10s'"))
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('atlas-official-catalogue'))"))


def _lock(db):
    lock_checkpoint(db)
    db.execute(insert(State).values(id=1).on_conflict_do_nothing())
    return db.scalar(select(State).where(State.id == 1).with_for_update().execution_options(populate_existing=True))


def release_identity_digest(entry):
    identity = {key: entry[key] for key in ("manifest", "release_tag", "release_asset_id")}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False).encode()).hexdigest()


def history_after(document, previous):
    """Pure lifecycle check. Not authentication; suitable for generic unit fixtures."""
    history = dict(previous)
    for entry in document["entries"]:
        manifest = entry["manifest"]
        key = manifest["id"] + "/" + manifest["version"]
        digest = release_identity_digest(entry)
        old = history.get(key)
        if old:
            source.require(old["digest"] == digest, "historical_identity_changed")
            source.require(not old["withdrawn"] or entry["status"] == "withdrawn", "withdrawal_reactivated")
        history[key] = {"digest": digest, "withdrawn": entry["status"] == "withdrawn"}
    source.require(len(history) <= 10000 and len(json.dumps(history).encode()) <= 2_000_000, "history_capacity_exceeded")
    return history


def transition(document, digest, state):
    sequence = document["sequence"]
    if state.highest_sequence is None:
        source.require(sequence == source.BOOTSTRAP_SEQUENCE, "catalogue_sequence_gap")
        if sequence == source.BOOTSTRAP_SEQUENCE:
            source.require(digest == source.BOOTSTRAP_DIGEST, "bootstrap_policy_rejected")
    else:
        source.require(sequence >= state.highest_sequence, "catalogue_rollback")
        if sequence == state.highest_sequence:
            source.require(digest == state.highest_digest, "catalogue_substitution")
            return "unchanged"
        source.require(sequence == state.highest_sequence + 1, "catalogue_sequence_gap")
    return "accepted"


def recover_checkpoint(db, state):
    """Validate or reconstruct the checkpoint from retained append-only revisions.

    This cannot detect replacement of the entire database by an older backup.
    Recovery never sets a current-channel confirmation timestamp.
    """
    latest = db.scalar(select(Revision).order_by(Revision.sequence.desc()).limit(1))
    if latest is None:
        source.require(state.highest_sequence is None and state.highest_digest is None and state.identity_history == {}
                       and state.last_confirmed_current_at is None, "checkpoint_inconsistent")
        return
    source.require(state.highest_sequence is None or state.highest_sequence <= latest.sequence, "checkpoint_inconsistent")
    if state.highest_sequence == latest.sequence:
        source.require(state.highest_digest == latest.content_digest, "checkpoint_inconsistent")
    history = {}
    # Validate retained continuity even when the checkpoint agrees. Recovery and
    # validation are bounded; never discard missing history to fit a limit.
    deadline = time.monotonic() + 20
    with db.scalars(select(Revision).order_by(Revision.sequence).limit(1001)
                    .execution_options(yield_per=1)) as revisions:
        for index, revision in enumerate(revisions):
            source.require(index < 1000 and time.monotonic() < deadline, "history_recovery_limit")
            source.require(revision.sequence == index + 1, "checkpoint_inconsistent")
            source.require(hashlib.sha256(revision.original_bytes).hexdigest() == revision.content_digest, "checkpoint_inconsistent")
            history = history_after(parse_official_catalogue(revision.original_bytes).document, history)
    if state.highest_sequence == latest.sequence:
        source.require(state.identity_history == history, "checkpoint_inconsistent")
    else:
        state.highest_sequence, state.highest_digest = latest.sequence, latest.content_digest
        state.identity_history = history
        state.last_confirmed_current_at = None


def retained_identity_history(db):
    state = db.scalar(select(State).where(State.id == 1).execution_options(populate_existing=True))
    return state.identity_history if state is not None else {}


def validated_checkpoint_for_activation(db):
    """Replay accepted history while holding the catalogue lock through activation."""
    lock_checkpoint(db)
    state = db.get(State, 1, populate_existing=True, with_for_update=True)
    if state is None:
        state = State(id=1, identity_history={})
    recover_checkpoint(db, state)
    return state


def claim(db):
    if not catalogue_provider.try_request_lock(db):
        db.rollback()
        return None, "in_progress"
    if catalogue_provider.current_backoff(db):
        db.rollback()
        return None, "cooldown"
    state = _lock(db)
    now = source.utcnow()
    recover_checkpoint(db, state)
    if state.operation_id and state.lease_until > now:
        db.commit()
        return None, "in_progress"
    # Expired ownership recovers immediately; ordinary successive requests obey
    # a durable global cooldown to keep unauthenticated public access viable.
    if not state.operation_id and state.next_attempt_at and state.next_attempt_at > now:
        db.commit()
        return None, "cooldown"
    operation = uuid.uuid4()
    state.operation_id = operation
    state.lease_until = now + timedelta(seconds=LEASE_SECONDS)
    state.last_attempt_at = now
    state.next_attempt_at = now + timedelta(seconds=COOLDOWN_SECONDS)
    db.commit()
    return operation, "claimed"


def _owned(state, operation):
    source.require(state.operation_id == operation and state.lease_until is not None
                   and state.lease_until > source.utcnow(), "refresh_ownership_lost")


def _store_revision(db, state, raw, verification, publication, confirmed_at):
    """Transactional persistence primitive, called ONLY after all trust gates.

    Does not authenticate evidence. Tests exercise this primitive separately
    with explicitly labelled storage fixtures, never synthetic crypto success.
    """
    document = parse_official_catalogue(raw).document
    digest = hashlib.sha256(raw).hexdigest()
    result = transition(document, digest, state)
    history = history_after(document, state.identity_history)
    if result == "accepted":
        db.add(Revision(sequence=document["sequence"], source=source.SOURCE,
            schema_version=document["schema_version"], content_digest=digest, original_bytes=raw,
            generated_at=datetime.fromisoformat(document["generated_at"].replace("Z", "+00:00")),
            verification_evidence=verification, publication_evidence=publication,
            accepted_at=source.utcnow()))
        db.flush()  # satisfy the checkpoint's composite FK in this transaction
        state.highest_sequence, state.highest_digest = document["sequence"], digest
        state.identity_history = history
    state.last_confirmed_current_at = confirmed_at
    state.source_conflict = None
    state.last_error_code = None
    return result


def _promote(db, state, candidate, *, operation_id=None):
    from app.services.catalogue_chain import VerifiedCatalogueChain
    if type(candidate) is VerifiedCatalogueChain:
        source.require_publication(candidate, operation_id=operation_id)
        result = "unchanged"
        for revision in candidate.revisions:
            if state.highest_sequence and revision.selection.sequence < state.highest_sequence:
                retained = db.get(Revision, revision.selection.sequence)
                source.require(retained is not None and retained.content_digest == revision.selection.sha256
                    and retained.publication_evidence.get("pointer_sha256") == revision.selection.pointer_sha256,
                    "catalogue_substitution")
                continue
            if state.highest_sequence == revision.selection.sequence:
                retained = db.get(Revision, revision.selection.sequence)
                source.require(retained is not None
                    and retained.publication_evidence.get("pointer_sha256") == revision.selection.pointer_sha256,
                    "catalogue_substitution")
            stored = _store_revision(db, state, revision.raw, to_json_value({
                "catalogue": asdict(revision.provenance), "selection": asdict(revision.selection_provenance)}),
                revision.publication, candidate.confirmed_at)
            if stored == "accepted":
                result = "accepted"
        source.require(state.highest_sequence == candidate.revisions[-1].selection.sequence,
                       "catalogue_rollback")
        return result
    # Reparse original bytes, never a mutable caller-owned document. Match the
    # genuine verifier result again at the persistence boundary.
    evidence = candidate.provenance
    source.require(evidence.profile == TrustProfile.CATALOGUE
                   and evidence.subject_name in ("catalogue.json", "catalogue-000001.json")
                   and evidence.artifact_sha256 == hashlib.sha256(candidate.raw).hexdigest(), "catalogue_evidence_mismatch")
    source.require_publication(candidate, operation_id=operation_id)
    return _store_revision(db, state, candidate.raw, to_json_value({
                               "catalogue": asdict(evidence),
                               "selection": asdict(candidate.authorization.public_observations.selection_provenance)}),
                           candidate.publication, candidate.confirmed_at)


def status(db):
    state = db.get(State, 1, populate_existing=True)
    revision = db.get(Revision, state.highest_sequence) if state and state.highest_sequence else None
    running = bool(state and state.operation_id and state.lease_until > source.utcnow())
    backoff = catalogue_provider.current_backoff(db)
    next_attempts = [stamp for stamp in (state.next_attempt_at if state else None,
                                        backoff.retry_at if backoff else None) if stamp is not None]
    return {
        "source": source.SOURCE, "trusted_remote_available": revision is not None,
        "schema_version": revision.schema_version if revision else None,
        "sequence": revision.sequence if revision else None,
        "content_digest": revision.content_digest if revision else None,
        "generated_at": revision.generated_at if revision else None,
        "accepted_at": revision.accepted_at if revision else None,
        **{key: getattr(state, key) if state else None for key in (
            "last_attempt_at", "last_download_at", "last_authenticity_verified_at",
            "last_confirmed_current_at", "last_error_code", "source_conflict")},
        "next_attempt_at": max(next_attempts, default=None),
        "refresh_state": "in_progress" if running else "failed" if state and state.last_error_code else "idle",
        "publication_policy": "atlas-future-publication-v1" if revision and
            revision.publication_evidence.get("policy") == "atlas-future-publication-v1" else source.POLICY,
    }


def refresh(db, *, actor=None, request=None):
    """Synchronous API thread; lease + restore lock outlive network/verifier work."""
    with normal_operation():
        try:
            operation, result = claim(db)
            if operation is None:
                return {"result": result, "status": status(db)}
        except (SQLAlchemyError, ConnectorPackageError):
            db.rollback()
            return {"result": "failed", "code": "catalogue_state_unavailable"}
        progress = {}
        candidate, error = None, None
        try:
            candidate = asyncio.run(source.retrieve_candidate(progress, operation_id=operation))
        except ConnectorPackageError as failure:
            error = failure
        except Exception:
            # Transport/library failures must not leak signed URLs, response
            # bodies or subprocess details through logs or API exception text.
            error = source.SourceError("catalogue_refresh_internal_failure")
        try:
            if maintenance() is not None:
                raise BackupError("Restore is draining requests")
            state = _lock(db)
            _owned(state, operation)
            recover_checkpoint(db, state)
            if error is None:
                try:
                    # Record rollback/substitution even if publication is also
                    # insufficient; only genuinely verified candidates reach here.
                    document = parse_official_catalogue(candidate.raw).document
                    from app.services.catalogue_chain import VerifiedCatalogueChain
                    if type(candidate) is not VerifiedCatalogueChain:
                        transition(document, candidate.provenance.artifact_sha256, state)
                        history_after(document, state.identity_history)
                    # A chain is one acceptance transaction. A rejected later
                    # revision must not leave a newly accepted prefix behind.
                    with db.begin_nested():
                        result = _promote(db, state, candidate, operation_id=operation)
                except ConnectorPackageError as failure:
                    error = failure
            for key, stamp in progress.items():
                setattr(state, key, stamp)
            if error is not None:
                result = "failed"
                state.last_error_code = error.code
                if error.code in CONFLICTS:
                    state.source_conflict = error.code
                elif candidate and state.highest_sequence is not None and parse_official_catalogue(candidate.raw).document["sequence"] > state.highest_sequence:
                    state.source_conflict = "newer_candidate_rejected"
                state.next_attempt_at = max(state.next_attempt_at, source.utcnow() + timedelta(seconds=getattr(error, "retry_after", 60)))
                catalogue_provider.record_backoff(db, error)
            state.operation_id = state.lease_until = None
            add_audit_event(db, action="connector_catalogue.refreshed", target_type="connector_catalogue",
                actor=actor, request=request, success=error is None,
                summary="Official catalogue refresh completed", metadata={"result": result,
                    "code": error.code if error else None, "sequence": state.highest_sequence})
            db.commit()
            return {"result": result, "status": status(db)}
        except ConnectorPackageError as failure:
            db.rollback()
            return {"result": "failed", "code": failure.code, "status": status(db)}
        except SQLAlchemyError:
            # The short claim remains durable and expires. Failed insertion,
            # audit or state update rolls back together, preserving old trust.
            db.rollback()
            return {"result": "failed", "code": "catalogue_persistence_failed"}
