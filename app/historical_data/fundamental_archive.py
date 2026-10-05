"""Filing revision archive; selection is the latest revision available by T."""
from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from app.fundamentals.models import CompanyFinancialType, FundamentalHistory
from .ingestion import ingest
from .models import Reason, RecordType


class FundamentalArchive:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.FUNDAMENTAL, records, source=source, now=now)

    def revisions(self, symbol, *, reporting_basis=None, source=None):
        return sorted((r for r in self.store.read(RecordType.FUNDAMENTAL, symbol.strip().upper())
                       if (reporting_basis is None or r.reporting_basis == reporting_basis.upper())
                       and (source is None or r.source == source)),
                      key=lambda r: (r.period_end, r.period_type, r.available_at or utc("1970-01-01T00:00:00+00:00"), r.revision_id))

    def select_as_of(self, symbol, at, *, reporting_basis=None, source=None):
        at = utc(at)
        chosen = {}
        for record in self.revisions(symbol, reporting_basis=reporting_basis, source=source):
            if not record.eligible_at(at):
                continue
            key = record.period_key()
            old = chosen.get(key)
            if old is None or record.available_at > old.available_at:
                chosen[key] = record
            elif record.available_at == old.available_at and record.values_json != old.values_json:
                raise ArchiveError(Reason.CONFLICTING_REVISION)
        if not chosen:
            raise ArchiveError(Reason.FUNDAMENTALS_UNAVAILABLE)
        return tuple(sorted(chosen.values(), key=lambda r: (r.period_type, r.period_end)))

    def to_fundamental_history(self, symbol, *, reporting_basis=None, source=None):
        """All verified revisions as FinancialPeriods; replay's select_history
        then picks the latest one available at each T. None when unverified."""
        verified = [r for r in self.revisions(symbol, reporting_basis=reporting_basis, source=source) if r.is_verified]
        if not verified:
            return None
        if len({r.reporting_basis for r in verified}) > 1:
            raise ArchiveError("REPORTING_BASIS_SELECTION_REQUIRED")
        if len({r.source for r in verified}) > 1:
            raise ArchiveError("FUNDAMENTAL_SOURCE_SELECTION_REQUIRED")
        typed = {(r.company_type, r.company_type_source) for r in verified if r.company_type != "UNKNOWN"}
        company_type, company_source, company_at = "UNKNOWN", None, None
        if len(typed) == 1:
            company_type, company_source = typed.pop()
            company_at = min(r.company_type_available_at for r in verified if r.company_type == company_type)
        return FundamentalHistory(verified[0].symbol,
            annual=tuple(r.to_financial_period() for r in verified if r.period_type == "ANNUAL"),
            quarterly=tuple(r.to_financial_period() for r in verified if r.period_type == "QUARTERLY"),
            source=verified[0].source, company_type=CompanyFinancialType(company_type),
            company_type_source=company_source, company_type_available_at=company_at)
