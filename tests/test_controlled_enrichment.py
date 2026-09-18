from datetime import datetime, timedelta, timezone
from dataclasses import replace
import hashlib
import pytest

from app.catalysts.attachment_fetcher import NSEAttachmentFetcher, AttachmentFetchError, MAX_REDIRECTS
from app.catalysts.announcement_service import AnnouncementService
from app.catalysts.attachment_enrichment import AttachmentEnrichmentResult, AttachmentEnrichmentService
from app.catalysts.order_enricher import OrderEnrichment
from app.catalysts.schemas import RawAnnouncement

BASE = "https://nsearchives.nseindia.com/"
PDF = b"%PDF-1.7\nfixture"


class Response:
    def __init__(self, url, status=200, location=None, content=PDF):
        self.url, self.status_code, self.content = url, status, content
        self.headers = {"Content-Type": "application/pdf"}
        if location is not None:
            self.headers["Location"] = location
        self.closed = False
    def raise_for_status(self):
        pass
    def iter_content(self, chunk_size):
        yield self.content
    def close(self):
        self.closed = True


class Session:
    def __init__(self, responses):
        self.headers = {}
        self.responses = iter(responses)
        self.calls = []
    def get(self, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        self.calls.append(url)
        return next(self.responses)


def test_trusted_relative_redirect_allowed_and_cached():
    responses = [Response(BASE+"a", 302, "/b"), Response(BASE+"b")]
    session = Session(responses)
    fetcher = NSEAttachmentFetcher(session=session)
    document = fetcher.fetch(BASE+"a")
    assert document.sha256 == hashlib.sha256(PDF).hexdigest()
    assert fetcher.fetch(BASE+"a") is document
    assert session.calls == [BASE+"a", BASE+"b"]
    assert all(r.closed for r in responses)


@pytest.mark.parametrize("target", ["https://evil.example/file", "http://nsearchives.nseindia.com/x",
                                     "https://nsearchives.nseindia.com.evil.example/x"])
def test_untrusted_redirect_rejected_before_outbound_request(target):
    response = Response(BASE+"a", 302, target)
    session = Session([response])
    with pytest.raises(AttachmentFetchError):
        NSEAttachmentFetcher(session=session).fetch(BASE+"a")
    assert session.calls == [BASE+"a"] and response.closed


def test_redirect_loop_rejected():
    session = Session([Response(BASE+"a", 302, "/a")])
    with pytest.raises(AttachmentFetchError, match="loop"):
        NSEAttachmentFetcher(session=session).fetch(BASE+"a")
    assert len(session.calls) == 1


def test_excess_redirects_are_bounded():
    session = Session([Response(BASE+str(i), 302, "/"+str(i+1)) for i in range(MAX_REDIRECTS+1)])
    with pytest.raises(AttachmentFetchError, match="limit"):
        NSEAttachmentFetcher(session=session).fetch(BASE+"0")
    assert len(session.calls) == MAX_REDIRECTS+1


@pytest.mark.parametrize("content,max_bytes", [(b"not-pdf", 100), (PDF, 4)])
def test_payload_security_still_enforced(content, max_bytes):
    session = Session([Response(BASE+"a", content=content)])
    with pytest.raises(AttachmentFetchError):
        NSEAttachmentFetcher(session=session, max_bytes=max_bytes).fetch(BASE+"a")


def raw(index=0):
    return RawAnnouncement("BEL", "NSE", "Bagging/Receiving of orders/contracts",
        datetime(2026, 6, 22, tzinfo=timezone.utc)+timedelta(days=index*10),
        exchange_reference=str(index), attachment_url=BASE+str(index)+".pdf")


class Enricher:
    def __init__(self):
        self.calls = []
    def enrich(self, item):
        index = int(item.announcement.exchange_reference)
        self.calls.append(index)
        return AttachmentEnrichmentResult(True, True, order=OrderEnrichment(
            event_value_crore=[648,730,541,847,572,1081][index], currency="INR_CRORE"))


def test_exact_duplicates_removed_before_work_bel_six_preserved():
    enricher = Enricher()
    service = AnnouncementService(enrichment_service=enricher, enable_attachment_enrichment=True)
    records = [raw(i) for i in range(6)]
    result = service.process_with_audit(records+records)
    assert sorted(enricher.calls) == list(range(6))
    assert result.audit.pre_enrichment_duplicate_count == 6
    assert len(result.events) == 6
    assert sorted(e.metadata["event_value"] for e in result.events) == sorted([648,730,541,847,572,1081])


@pytest.mark.parametrize("deep", [False, True])
def test_real_runner_enrichment_mode(monkeypatch, deep):
    import app.analysis.market_scan_runner as runner
    from app.catalysts.providers.nse_announcements import NSEAnnouncementProvider
    from test_market_scan_runner import make_data
    symbols = ["BEL"] if deep else ["BEL", "RELIANCE"]
    data = make_data()
    monkeypatch.setattr(runner, "build_multi_stock_scan_inputs", lambda **kw: {
        "ready": [{"symbol": s,"stock_data": data,"market_data": data,"sector_data": data}
                  for s in symbols], "blocked": []})
    monkeypatch.setattr(runner, "scan_multiple_stocks", lambda **kw: {
        "qualified": [{"symbol": s,"decision": "QUALIFIED"} for s in symbols],
        "watchlist": [], "rejected": [], "blocked": []})
    monkeypatch.setattr(NSEAnnouncementProvider, "get", lambda self, symbol: [replace(raw(), symbol=symbol)])
    calls = []
    def enrich(self, item):
        calls.append(item.announcement.symbol)
        return AttachmentEnrichmentResult(True, True, order=OrderEnrichment(648, "INR_CRORE"))
    monkeypatch.setattr(AttachmentEnrichmentService, "enrich", enrich)
    runner.run_market_scan(symbols, 100000, 1, use_announcements=True, deep_attachments=deep)
    assert calls == (["BEL"] if deep else [])


def test_deep_broad_scan_rejected_before_data_fetch(monkeypatch):
    import app.analysis.market_scan_runner as runner
    def forbidden(**kwargs):
        raise AssertionError("must validate scope before network")
    monkeypatch.setattr(runner, "build_multi_stock_scan_inputs", forbidden)
    with pytest.raises(ValueError, match="single-stock"):
        runner.run_market_scan(["BEL", "RELIANCE"], 100000, 1,
                               use_announcements=True, deep_attachments=True)
