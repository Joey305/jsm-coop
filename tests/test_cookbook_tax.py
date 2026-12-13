import pytest
import requests

from cookbook_tax import TaxQuoteError, quote_taxjar

ORIGIN = {'street': '1 Main St', 'city': 'Miami', 'state': 'FL', 'zip': '33032'}
DESTINATION = {'street': '2 Main St', 'city': 'Orlando', 'state': 'FL', 'zip': '32801'}


def test_tax_quote_includes_full_addresses_and_shipping():
    class Service:
        def post(self, url, **kwargs):
            assert kwargs['json']['to_street'] == DESTINATION['street']
            assert kwargs['json']['shipping'] == 7.95
            assert kwargs['json']['amount'] == 32.0
            class Response:
                def raise_for_status(self): pass
                def json(self): return {'tax': {'amount_to_collect': 2.80}}
            return Response()
    assert quote_taxjar(api_key='test', origin=ORIGIN, destination=DESTINATION,
                        subtotal_cents=3200, shipping_cents=795, session=Service()) == 280


@pytest.mark.parametrize('value', ['NaN', '-1', '1.001', None, True])
def test_invalid_tax_is_not_treated_as_zero(value):
    class Service:
        def post(self, *args, **kwargs):
            class Response:
                def raise_for_status(self): pass
                def json(self): return {'tax': {'amount_to_collect': value}}
            return Response()
    with pytest.raises(TaxQuoteError):
        quote_taxjar(api_key='test', origin=ORIGIN, destination=DESTINATION,
                    subtotal_cents=3200, shipping_cents=795, session=Service())


def test_service_failure_does_not_silently_drop_tax():
    class Service:
        def post(self, *args, **kwargs): raise requests.Timeout()
    with pytest.raises(TaxQuoteError):
        quote_taxjar(api_key='test', origin=ORIGIN, destination=DESTINATION,
                    subtotal_cents=3200, shipping_cents=795, session=Service())
