"""Point-in-time corporate-action ledger. It never rewrites prices or EPS."""
from datetime import date

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .ingestion import ingest
from .models import Reason, RecordType

SHARE_COUNT_ACTIONS = {"SPLIT", "BONUS"}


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

    def adjustment_factor(self, symbol, at, *, after, through):
        """Price factor for share-count actions with ex_date in (after, through].

        Explicit research call only. Any unverified, unreconciled or not yet
        available action in the window fails closed instead of guessing.
        """
        at = utc(at)
        after, through = date.fromisoformat(str(after)), date.fromisoformat(str(through))
        factor = 1.0
        for event in self.events(symbol):
            if event.action_type not in SHARE_COUNT_ACTIONS:
                continue
            if not after < date.fromisoformat(event.ex_date) <= through:
                continue
            if not event.eligible_at(at):
                raise ArchiveError(Reason.RECONCILIATION_UNVERIFIED)
            if event.reconciliation_status != "VERIFIED_RECONCILIATION":
                raise ArchiveError(Reason.RECONCILIATION_UNVERIFIED)
            factor *= event.ratio_from / event.ratio_to
        return factor
