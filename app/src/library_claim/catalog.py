"""Retrievable Open Library work corroboration; never infer a physical edition."""
import asyncio
import re
from datetime import datetime, timezone
from urllib.parse import urlencode
import httpx

from .packet import CatalogCheck
from .reconcile import normalized
from .telemetry import measured


def classify_catalog(book, payload, source_url, retrieved_at):
    docs = payload.get('docs', [])
    exact = [d for d in docs if normalized(d.get('title', '')) == normalized(book.title)
             and book.author.strip() and any(normalized(a) == normalized(book.author) for a in d.get('author_name', []))]
    # Do not declare uniqueness from a truncated or inexact result set.
    total = payload.get('numFound', payload.get('num_found'))
    complete = type(total) is int and total <= len(docs) and payload.get('numFoundExact', True) is True
    status = 'verified_work' if complete and len(exact) == 1 else ('not_found' if total == 0 else 'ambiguous')
    matches = []
    for doc in docs:
        key = doc.get('key', '')
        if re.fullmatch(r'(?:/works/)?OL\d+W', key):
            matches.append({'url': 'https://openlibrary.org/works/' + key.split('/')[-1],
                            'title': doc.get('title', ''), 'authors': doc.get('author_name', [])})
    if status == 'verified_work' and not re.fullmatch(r'(?:/works/)?OL\d+W', exact[0].get('key', '')):
        status = 'ambiguous'
    return CatalogCheck(record_id=book.id, source_url=source_url, retrieved_at=retrieved_at,
        status=status, observed_title=book.title, observed_author=book.author, matches=matches,
        reason=('Exact title and observed author corroborate a work; edition/ISBN remain unverified.'
                if status == 'verified_work' else 'No unique exact title-and-observed-author work match. Human review required.'))


class OpenLibraryCatalog:
    def __init__(self):
        self.lock = asyncio.Lock()

    async def verify(self, book, telemetry_sink=None):
        with measured(telemetry_sink or (lambda event: None), 'catalog_retrieval', record_id=book.id) as event:
            result = await self._verify(book)
            event['status'] = result.status
            return result

    async def _verify(self, book):
        params = {'title': book.title, 'fields': 'key,title,author_name', 'limit': '20'}
        if book.author.strip(): params['author'] = book.author
        url = 'https://openlibrary.org/search.json?' + urlencode(params)
        async with self.lock:
            # Serial requests, at most one per second. No credentials are sent.
            await asyncio.sleep(1)
            try:
                async with httpx.AsyncClient(timeout=15, headers={'User-Agent': 'LibraryClaimTakehome/0.0.1'}) as client:
                    response = await client.get(url)
                    response.raise_for_status()
                    payload = response.json()
                return classify_catalog(book, payload, url, datetime.now(timezone.utc).isoformat())
            except (httpx.HTTPError, ValueError, TypeError):
                return CatalogCheck(record_id=book.id, source_url=url, retrieved_at='', status='unavailable',
                    reason='Catalog lookup failed; no catalog identity accepted.', observed_title=book.title, observed_author=book.author)


catalog_provider = OpenLibraryCatalog()
