"""Retrieved offers only. No model, catalog guesses, or synthetic prices."""
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote, urlparse

import httpx
from pydantic import Field, model_validator

from .packet import (Record, Number, Book, ReplacementCost, UsedValue, ItemCost,
                     OfferEvidence, PricingCheck, CountryComparison, finalize_packet)
from .reconcile import normalized


# Explicitly supported markets; no fallback to a different country.
MARKETS = {c: 'EBAY_' + c for c in ('US', 'GB', 'CA', 'AU', 'DE', 'FR', 'IT', 'ES', 'AT', 'IE', 'NL', 'PL', 'CH')}


def now():
    return datetime.now(timezone.utc).isoformat()


class ComparableSelection(Record):
    offer_ids: list[str] = Field(min_length=2, max_length=5)
    rationale: str = Field(min_length=10, max_length=2000)
    matching_features: list[str] = Field(min_length=2, max_length=10)


class PricingRequest(Record):
    expected_revision: int = Field(ge=0, strict=True)
    country: str = Field(pattern=r'^[A-Z]{2}$')
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    second_country: str = ""
    second_currency: str = ""
    comparison_book_ids: list[str] = Field(default_factory=list, max_length=10)
    item_comparables: dict[str, ComparableSelection] = Field(default_factory=dict)
    appraisal_threshold: Number | None = None

    @model_validator(mode='after')
    def locales(self):
        if self.country not in MARKETS:
            raise ValueError('Unsupported eBay country')
        if self.second_country or self.second_currency or self.comparison_book_ids:
            if (self.second_country not in MARKETS or self.second_country == self.country
                    or not re.fullmatch('[A-Z]{3}', self.second_currency)
                    or len(set(self.comparison_book_ids)) != 10):
                raise ValueError('Comparison requires another supported country, currency and exactly 10 distinct book IDs')
        if self.appraisal_threshold is not None and self.appraisal_threshold <= 0:
            raise ValueError('Appraisal threshold must be positive in sweep currency')
        return self


class Unavailable(ValueError):
    """Safe, locally authored reason. Never contains HTTP headers or raw errors."""


def isbn13(value):
    value = re.sub(r'[\s-]', '', value).upper()
    if re.fullmatch(r'\d{9}[\dX]', value):
        if sum((10-i) * (10 if c == 'X' else int(c)) for i, c in enumerate(value)) % 11:
            return ''
        stem = '978' + value[:9]
        return stem + str((-sum(int(c)*(1 if i % 2 == 0 else 3) for i,c in enumerate(stem))) % 10)
    if re.fullmatch(r'\d{13}', value) and sum(int(c)*(1 if i % 2 == 0 else 3) for i,c in enumerate(value)) % 10 == 0:
        return value
    return ''


def appraisal_reason(record):
    if isinstance(record, Book):
        text = ' '.join((record.appraisal_note, record.edition))
        if record.appraisal_note or re.search(r'\b(rare|signed|antiquarian|antique|limited edition|first edition)\b', text, re.I):
            return 'Book flagged as special/rare/signed/antiquarian; appraisal required.'
    elif re.search(r'\b(art|artwork|portrait|painting)\b', record.category + ' ' + record.description, re.I) and record.is_print is not True:
        return 'Is this artwork or portrait a print? Confirm explicitly; otherwise appraisal is required.'
    if record.status == 'needs_appraisal':
        return 'Appraisal required; an existing appraisal flag cannot be cleared by pricing.'
    return ''


class OfferProvider:
    """Bounded eBay Browse retrieval; injected transport keeps tests offline."""
    def __init__(self, client, token=None):
        self.client = client
        self.token = token if token is not None else os.getenv('LIBRARY_EBAY_ACCESS_TOKEN', '')
        self.usage = []
        self.cache = {}

    async def get(self, url, *, params=None, country=None):
        cache_key = (url, json.dumps(params, sort_keys=True), country)
        if cache_key in self.cache:
            return self.cache[cache_key]
        if country and not self.token:
            raise Unavailable('eBay application token is not configured; no offer was retrieved.')
        headers = {'Accept': 'application/json'}
        if country:
            headers.update({'Authorization': 'Bearer ' + self.token,
                            'X-EBAY-C-MARKETPLACE-ID': MARKETS[country], 'Accept-Language': 'en-US'})
        start = time.monotonic()
        event = {'provider': 'ebay' if country else 'frankfurter', 'operation': 'search' if 'search' in url else 'retrieve',
                 'country': country or '', 'started_at': now(), 'status': 'network_error'}
        try:
            response = await self.client.get(url, params=params, headers=headers)
            event['status'] = response.status_code
            response.raise_for_status()
            document = response.json()
            if not isinstance(document, dict):
                raise ValueError('Expected object')
            result = (document, str(response.url), now())
            self.cache[cache_key] = result
            return result
        except (httpx.HTTPError, ValueError):
            raise Unavailable('Price/rate source unavailable, access denied, rate limited or invalid; no supported value.') from None
        finally:
            event['latency_ms'] = round((time.monotonic()-start)*1000)
            self.usage.append(event)

    async def search_book(self, book, country):
        code = isbn13(book.isbn)
        if not code:
            raise Unavailable('A valid evidenced ISBN is required for edition-specific pricing; title-only matches are insufficient.')
        data, _, _ = await self.get('https://api.ebay.com/buy/browse/v1/item_summary/search',
            params={'gtin': code, 'limit': '10', 'filter': f'buyingOptions:{{FIXED_PRICE}},itemLocationCountry:{country}'}, country=country)
        summaries = data.get('itemSummaries', [])
        if not isinstance(summaries, list):
            raise Unavailable('Invalid search response; no supported offers.')
        return [s['itemId'] for s in summaries if isinstance(s, dict) and isinstance(s.get('itemId'), str)][:10]

    async def offer(self, item_id, country):
        if not re.fullmatch(r'v1\|\d+\|\d+', item_id):
            raise Unavailable('An eBay REST item ID (v1|listing|variation) is required.')
        return await self.get('https://api.ebay.com/buy/browse/v1/item/' + quote(item_id, safe=''), country=country)

    async def convert(self, amount, source, target):
        if source == target:
            return amount, {}
        data, url, retrieved = await self.get('https://api.frankfurter.dev/v1/latest', params={'base': source, 'symbols': target})
        try:
            rate = Decimal(str(data['rates'][target]))
            if not rate.is_finite() or rate <= 0 or data.get('base') != source:
                raise ValueError()
            datetime.strptime(data['date'], '%Y-%m-%d')
        except (KeyError, ValueError, TypeError, ArithmeticError):
            raise Unavailable('No valid sourced exchange rate; value remains unknown.') from None
        # Keep eight decimals in the packet, avoiding an assumed currency minor unit.
        value = (amount * rate).quantize(Decimal('.00000001'), rounding=ROUND_HALF_UP)
        return value, {'source_url': url, 'retrieved_at': retrieved, 'rate_date': data['date'],
                       'from_currency': source, 'to_currency': target, 'rate': str(rate),
                       'rounding': 'half_up_8_decimals', 'source_document': data}


def validate_offer(record, doc, country, comparable=None):
    """Reject unsupported identity, condition, locale and price before conversion."""
    if (doc.get('itemLocation', {}).get('country') != country
            or 'FIXED_PRICE' not in doc.get('buyingOptions', [])
            or not any(a.get('estimatedAvailabilityStatus') == 'IN_STOCK' for a in doc.get('estimatedAvailabilities', []))):
        raise Unavailable('Offer is not an available fixed-price listing located in the requested country.')
    url = urlparse(doc.get('itemWebUrl', ''))
    if url.scheme != 'https' or not url.hostname or not re.fullmatch(r'(www\.)?ebay\.(com|co\.uk|ca|com\.au|de|fr|it|es|at|ie|nl|pl|ch)', url.hostname):
        raise Unavailable('Offer has no supported retrievable eBay URL.')
    aspects = {normalized(a.get('name', '')): str(a.get('value', '')) for a in doc.get('localizedAspects', [])}
    if isinstance(record, Book):
        codes = {isbn13(v) for k,v in aspects.items() if k in {'isbn', 'isbn-13', 'isbn-10'}} - {''}
        if not isbn13(record.isbn) or codes != {isbn13(record.isbn)}:
            raise Unavailable('Offer ISBN is absent, conflicting or a different edition.')
        for field, aspect in [('title', 'book title'), ('author', 'author')]:
            if getattr(record, field) and aspects.get(aspect) and normalized(getattr(record, field)) != normalized(aspects[aspect]):
                raise Unavailable('Offer identity specifics conflict with the observed book.')
        if re.search(r'\b(lot|bundle|set of|collection of)\b', doc.get('title', ''), re.I):
            raise Unavailable('Multi-book offer rejected; individual-copy amount unsupported.')
        # Explicit visible edition text must not conflict with listing specifics.
        if record.edition and normalized(aspects.get('edition', '')) != normalized(record.edition):
            raise Unavailable('Observed edition is not corroborated by the offer.')
        if re.search(r'\b(signed|rare|antiquarian|antique)\b', doc.get('title', ''), re.I) or normalized(aspects.get('signed', '')) in {'yes', 'true'}:
            raise Unavailable('Special-copy offer rejected; ordinary-copy pricing is unsupported by this listing.')
        basis = 'Exact checksum-valid ISBN, with no conflicting supplied edition.'
    else:
        if not comparable:
            raise Unavailable('Select at least two comparable offers and explain the visible features they match.')
        visible = normalized(record.category + ' ' + record.description + ' ' + record.brand_model)
        listing = normalized(doc.get('title', '') + ' ' + ' '.join(aspects.values()))
        features = {normalized(f) for f in comparable.matching_features if len(normalized(f)) >= 3}
        if len(features) < 2 or any(f not in visible or f not in listing for f in features):
            raise Unavailable('At least two distinct approved visible features must also occur in the retrieved listing.')
        if record.is_print is True and not re.search(r'\bprint\b', listing):
            raise Unavailable('Artwork confirmed as a print requires a print offer.')
        # Human match approval supplements source content, it does not supply a price.
        basis = 'Human-approved comparable replacement, not exact identity: ' + comparable.rationale + '; corroborated features: ' + ', '.join(sorted(features))
        if record.brand_model:
            model_text = normalized(aspects.get('brand', '') + ' ' + aspects.get('model', ''))
            if normalized(record.brand_model) != model_text:
                raise Unavailable('Known brand/model does not match the offer specifics.')
    condition = str(doc.get('conditionId', ''))
    kind = 'replacement' if condition == '1000' else 'used' if condition in {'2750', '3000', '4000', '5000', '6000'} else ''
    if not kind or not doc.get('condition'):
        raise Unavailable('Unsupported or missing condition; no new/used assumption made.')
    try:
        amount = Decimal(str(doc['price']['value']))
        currency = doc['price']['currency']
        if not amount.is_finite() or amount <= 0 or not re.fullmatch('[A-Z]{3}', currency):
            raise ValueError()
    except (KeyError, ValueError, TypeError, ArithmeticError):
        raise Unavailable('No valid source amount and currency.') from None
    return amount, currency, kind, basis


async def priced_offers(record, country, currency, provider, selection=None):
    ids = await provider.search_book(record, country) if isinstance(record, Book) else selection.offer_ids if selection else []
    accepted, reasons = [], []
    for oid in dict.fromkeys(ids):
        try:
            doc, api_url, retrieved = await provider.offer(oid, country)
            amount, native, kind, basis = validate_offer(record, doc, country, selection)
            if not isinstance(record, Book) and kind != 'replacement':
                raise Unavailable('Non-book replacement comparables must be new offers.')
            value, conversion = await provider.convert(amount, native, currency)
            evidence = OfferEvidence(url=doc['itemWebUrl'], api_url=api_url, retrieved_at=retrieved,
                country=country, currency=native, amount=amount, condition=doc['condition'], match_basis=basis,
                source_document=doc, source_sha256=hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest(), conversion=conversion)
            accepted.append((kind, value, evidence))
        except Unavailable as error:
            reasons.append(str(error))
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            reasons.append('Malformed or unsupported source fields; offer rejected without a value.')
    return accepted, sorted(set(reasons))


def book_values(offers, currency):
    values = []
    for kind, cls in [('replacement', ReplacementCost), ('used', UsedValue)]:
        candidates = sorted((o for o in offers if o[0] == kind), key=lambda o: (o[1], o[2].url))
        if not candidates:
            values.append(cls())
            continue
        _, value, evidence = candidates[0]
        kwargs = {'converted': bool(evidence.conversion)} if kind == 'replacement' else {'condition_assumed': 'Comparable offer: ' + evidence.condition + '; owned copy condition not verified'}
        values.append(cls(amount=value, currency=currency, source='eBay Browse / asking price', url=evidence.url,
                          retrieved_at=evidence.retrieved_at, provenance=[evidence], **kwargs))
    return values


async def price_packet(packet, request, provider):
    """Independent stage. Output commits only against the original store revision."""
    packet = packet.model_copy(deep=True)
    ids = {b.id for b in packet.books}
    if not set(request.comparison_book_ids) <= ids or not set(request.item_comparables) <= {i.id for i in packet.items}:
        raise ValueError('Unknown pricing record ID')
    packet.sweep.country, packet.sweep.currency = request.country, request.currency
    packet.pricing_checks, packet.country_comparisons = [], []
    for record in [*packet.books, *packet.items]:
        appraisal_evidence = []
        if isinstance(record, Book):
            record.replacement_cost, record.used_value = ReplacementCost(), UsedValue()
        else:
            record.replacement_cost = ItemCost()
            if record.status in {'priced', 'range'}:
                record.status = None
        reason = appraisal_reason(record)
        if reason:
            record.status = 'needs_appraisal'
        elif not record.frame_ref:
            reason = 'Saved frame evidence is required before sourced pricing.'
        else:
            try:
                offers, rejected = await priced_offers(record, request.country, request.currency, provider, request.item_comparables.get(record.id))
                if isinstance(record, Book):
                    if request.appraisal_threshold is not None and any(o[1] >= request.appraisal_threshold for o in offers):
                        record.status = 'needs_appraisal'
                        appraisal_evidence = [o[2] for o in offers if o[1] >= request.appraisal_threshold]
                        reason = 'Retrieved matching offer meets the configured high-value threshold; appraisal required.'
                    else:
                        record.replacement_cost, record.used_value = book_values(offers, request.currency)
                        missing = [name for name, val in [('new replacement', record.replacement_cost), ('used', record.used_value)] if val.amount is None]
                        reason = 'Missing supported ' + ', '.join(missing) + ' offer.' if missing else 'New replacement and used asking prices retrieved; owned condition and checkout costs still require review.'
                elif len({o[2].url for o in offers}) >= 2:
                    evidence = [o[2] for o in offers]
                    record.replacement_cost = ItemCost(low=min(o[1] for o in offers), high=max(o[1] for o in offers),
                        currency=request.currency, source='eBay Browse / human-approved comparable asking-price range',
                        url=evidence[0].url, retrieved_at=evidence[0].retrieved_at, provenance=evidence)
                    record.status = 'range'
                    reason = 'Comparable replacement range; human matching rationale and all offers retained. Not an exact-item appraisal.'
                else:
                    reason = 'At least two distinct supported new comparable offers and a human matching rationale are required.'
                if rejected:
                    reason += ' Rejected offers: ' + ' '.join(rejected)
            except Unavailable as error:
                reason = str(error)
        packet.pricing_checks.append(PricingCheck(record_id=record.id, country=request.country, currency=request.currency, checked_at=now(), reason=reason, appraisal_evidence=appraisal_evidence))
    for rid in request.comparison_book_ids:
        book = next(b for b in packet.books if b.id == rid)
        comparison = CountryComparison(record_id=rid, country=request.second_country, currency=request.second_currency)
        comparison.reason = appraisal_reason(book) or ('Saved frame evidence required.' if not book.frame_ref else '')
        if not comparison.reason:
            try:
                offers, rejected = await priced_offers(book, request.second_country, request.second_currency, provider)
                high = []
                if request.appraisal_threshold is not None:
                    for offer in offers:
                        base_value, threshold_conversion = await provider.convert(offer[1], request.second_currency, request.currency)
                        if base_value >= request.appraisal_threshold:
                            offer[2].conversion['appraisal_threshold_conversion'] = {
                                'amount_in_sweep_currency': str(base_value), 'conversion': threshold_conversion}
                            high.append(offer[2])
                if high:
                    book.status = 'needs_appraisal'
                    book.replacement_cost, book.used_value = ReplacementCost(), UsedValue()
                    comparison.reason = 'Second-country matching offer meets high-value threshold; appraisal required.'
                    check = next(c for c in packet.pricing_checks if c.record_id == rid)
                    check.reason = comparison.reason
                    check.appraisal_evidence = high
                else:
                    comparison.replacement_cost, comparison.used_value = book_values(offers, request.second_currency)
                    comparison.reason = 'Separate-country asking prices; missing amounts remain unknown. ' + ' '.join(rejected)
            except Unavailable as error:
                comparison.reason = str(error)
        packet.country_comparisons.append(comparison)
    packet.pricing_usage.append({'completed_at': now(), 'requests': provider.usage, 'model_calls': 0,
        'appraisal_threshold': str(request.appraisal_threshold) if request.appraisal_threshold is not None else None,
        'threshold_currency': request.currency, 'comparison_ids': request.comparison_book_ids,
        'cost': None, 'cost_note': 'Account-specific API charges/quota must be reconciled from provider billing; not estimated.'})
    return finalize_packet(packet)
