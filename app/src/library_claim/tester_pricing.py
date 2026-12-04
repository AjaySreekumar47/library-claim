"""Separate ISBN-assisted pricing experiment; never writes sweep book identity/value."""
from typing import Literal
from pydantic import Field,model_validator
from .packet import Record,ClaimPacket,TesterPriceCheck
from .pricing import isbn13,now,PricingRequest,price_packet


class TesterPriceRequest(Record):
    expected_revision: int = Field(ge=0,strict=True)
    record_id: str
    isbn: str
    manually_verified: Literal[True]

    @model_validator(mode='after')
    def valid_isbn(self):
        if not isbn13(self.isbn):raise ValueError('Enter a checksum-valid printed ISBN')
        return self


async def check(packet,request,provider):
    book=next((b for b in packet.books if b.id==request.record_id),None)
    if book is None:raise ValueError('Select an existing book')
    if not packet.sweep.country or not packet.sweep.currency:raise ValueError('Confirm sweep locale first')
    isolated=ClaimPacket(sweep=packet.sweep.model_copy(deep=True),books=[book.model_copy(deep=True)],frames=packet.frames)
    isolated.books[0].isbn=isbn13(request.isbn)
    # Explicit tester input provides the ISBN evidence; it is not camera recognition.
    priced=await price_packet(isolated,PricingRequest(expected_revision=0,country=packet.sweep.country,currency=packet.sweep.currency),provider)
    result=priced.books[0]
    return TesterPriceCheck(record_id=book.id,isbn=isbn13(request.isbn),verified_at=now(),
        country=packet.sweep.country,currency=packet.sweep.currency,replacement_cost=result.replacement_cost,
        used_value=result.used_value,reason='; '.join(c.reason for c in priced.pricing_checks),provider_usage=provider.usage)
