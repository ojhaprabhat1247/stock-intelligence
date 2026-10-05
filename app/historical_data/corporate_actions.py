"""Point-in-time corporate-action ledger. It never rewrites prices or EPS.

Records are immutable revisions grouped by action key (details_json
"action_key"; legacy records group by action_id). At replay time T the ledger
uses, per action, the latest verified revision available at T plus its
VERIFIED_RECONCILIATION revision when that is also available at T. Later
corrections and cancellations are invisible before their own availability.
"""
from dataclasses import dataclass
from datetime import date
import json

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .ingestion import ingest
from .models import Reason, RecordType

SHARE_COUNT_ACTIONS = {"SPLIT", "BONUS"}
VERIFIED_RECONCILIATION = "VERIFIED_RECONCILIATION"
DUPLICATE_ACROSS_SOURCES = "CORPORATE_ACTION_DUPLICATE_ACROSS_SOURCES"


def details(record):
    return json.loads(record.details_json or "{}")


def action_key(record):
    return details(record).get("action_key") or record.action_id


def is_reconciliation_revision(record):
    return "reconciliation" in details(record) and record.reconciliation_status == VERIFIED_RECONCILIATION


def lifecycle(record):
    return details(record).get("lifecycle", "ACTIVE")


@dataclass(frozen=True)
class ResolvedAction:
    """What was known about one action at T."""
    action_key: str
    record: object
    state: str
    superseded: tuple


class CorporateActionLedger:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.CORPORATE_ACTION, records, source=source, now=now)

    def events(self, symbol):
        return sorted(self.store.read(RecordType.CORPORATE_ACTION, symbol.strip().upper()),
                      key=lambda r: (r.ex_date, r.action_id))

    def known_as_of(self, symbol, at):
        """Only verified announcements already available at T."""
        return tuple(r for r in self.events(symbol) if r.eligible_at(at))

    def groups(self, symbol):
        grouped = {}
        for record in self.events(symbol):
            grouped.setdefault(action_key(record), []).append(record)
        return grouped

    @staticmethod
    def _resolve(records, at):
        """(latest eligible revision or its reconciliation, superseded revisions) at T."""
        eligible = [r for r in records if r.eligible_at(at)]
        revisions = [r for r in eligible if not is_reconciliation_revision(r)]
        if not revisions:
            return None, ()
        latest_at = max(r.available_at for r in revisions)
        top = [r for r in revisions if r.available_at == latest_at]
        if len({r.content_hash for r in top}) > 1:
            raise ArchiveError(Reason.CONFLICTING_EQUAL_VERSION)
        chosen = top[0]
        superseded = tuple(r for r in revisions if r is not chosen)
        reconciled = [r for r in eligible if is_reconciliation_revision(r)
                      and details(r)["reconciliation"].get("reconciles_action_id") == chosen.action_id]
        if reconciled:
            chosen = max(reconciled, key=lambda r: (r.available_at, r.content_hash))
        return chosen, superseded

    def resolved_as_of(self, symbol, at):
        at = utc(at)
        result = []
        for key, records in sorted(self.groups(symbol).items()):
            chosen, superseded = self._resolve(records, at)
            if chosen is None:
                continue
            state = details(chosen).get("evidence_state") or (
                VERIFIED_RECONCILIATION if chosen.reconciliation_status == VERIFIED_RECONCILIATION else "VERIFIED")
            result.append(ResolvedAction(key, chosen, state, superseded))
        return tuple(result)

    def dividends_as_of(self, symbol, at):
        """Causally known, not cancelled dividends. Raw closes are never altered by them."""
        return tuple(a.record for a in self.resolved_as_of(symbol, at)
                     if a.record.action_type == "DIVIDEND" and lifecycle(a.record) == "ACTIVE")

    def adjustment_factor(self, symbol, at, *, after, through):
        """Price factor for share-count actions with ex_date in (after, through].

        Explicit research call only. Per action, the revision known at T is
        used; it must be VERIFIED_RECONCILIATION. An unverified, unreconciled
        or not-yet-available action in the window fails closed instead of
        guessing. Dividends, rights and other actions never enter the factor.
        """
        at = utc(at)
        after, through = date.fromisoformat(str(after)), date.fromisoformat(str(through))
        in_window = lambda r: after < date.fromisoformat(r.ex_date) <= through
        factor, used, unresolved = 1.0, set(), []
        for records in self.groups(symbol).values():
            if not any(r.action_type in SHARE_COUNT_ACTIONS for r in records):
                continue
            chosen, _ = self._resolve(records, at)
            if chosen is None:
                if any(in_window(r) for r in records if r.action_type in SHARE_COUNT_ACTIONS):
                    unresolved.append(records)
                continue
            if lifecycle(chosen) != "ACTIVE" or chosen.action_type not in SHARE_COUNT_ACTIONS or not in_window(chosen):
                continue
            if chosen.reconciliation_status != VERIFIED_RECONCILIATION:
                raise ArchiveError(Reason.RECONCILIATION_UNVERIFIED)
            signature = (chosen.action_type, chosen.ex_date)
            if signature in used:
                raise ArchiveError(DUPLICATE_ACROSS_SOURCES)
            used.add(signature)
            factor *= chosen.ratio_from / chosen.ratio_to
        for records in unresolved:
            # An unconfirmed share-count claim in the window blocks adjustment unless the
            # same action type and ex date is already covered by a reconciled verified action.
            if not any((r.action_type, r.ex_date) in used for r in records if in_window(r)):
                raise ArchiveError(Reason.RECONCILIATION_UNVERIFIED)
        return factor
