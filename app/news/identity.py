"""Exact, provenance-backed identity resolution; no mention/substring inference."""
from app.news.models import SecurityIdentity
from app.news.normalizer import InvalidNews, sequence, text


class IdentityRegistry:
    def __init__(self, identities=()):
        self.identities = {}
        self.aliases = {}
        self.ambiguous = set()
        for identity in sequence(identities, 10000):
            if not isinstance(identity, SecurityIdentity):
                raise InvalidNews("INVALID_SECURITY_IDENTITY")
            for value in (identity.exchange, identity.security_id, identity.symbol,
                          identity.company_id, identity.provenance):
                text(value, required=True, limit=512)
            key = identity.symbol.upper()
            if key in self.identities:
                raise InvalidNews("DUPLICATE_SECURITY_SYMBOL")
            self.identities[key] = identity
            for alias in sequence(identity.aliases, 100):
                name = text(alias, required=True, limit=512).casefold()
                self.aliases.setdefault(name, set()).add(identity.company_id)
            for alias in sequence(identity.ambiguous_aliases, 100):
                self.ambiguous.add(text(alias, required=True, limit=512).casefold())

    def resolve(self, symbol, entities):
        target = self.identities.get(symbol.upper())
        if target is None:
            return False, "IDENTITY_NOT_CONFIGURED"
        for entity in entities:
            if not entity.provenance or entity.role == "UNKNOWN":
                continue
            if entity.role in {"SUBSIDIARY", "PARENT"}:
                if not (entity.related_company_id == target.company_id
                        and entity.company_id and entity.company_id != target.company_id
                        and entity.relationship_basis and entity.relevance_basis):
                    continue
                return True, "EXPLICIT_RELATED_ENTITY_RELEVANCE"
            checks = []
            if entity.company_id is not None:
                checks.append(entity.company_id == target.company_id)
            if entity.symbol is not None or entity.exchange is not None or entity.security_id is not None:
                checks.append(entity.exchange == target.exchange and
                              (entity.symbol == target.symbol or entity.security_id == target.security_id))
                if entity.symbol is not None:
                    checks.append(entity.symbol == target.symbol)
                if entity.security_id is not None:
                    checks.append(entity.security_id == target.security_id)
            if entity.alias:
                alias = entity.alias.casefold()
                checks.append(alias not in self.ambiguous and
                              self.aliases.get(alias) == {target.company_id})
            if checks and all(checks):
                return True, "EXACT_STRUCTURED_IDENTITY"
        return False, "ENTITY_AMBIGUOUS_OR_UNRELATED"
