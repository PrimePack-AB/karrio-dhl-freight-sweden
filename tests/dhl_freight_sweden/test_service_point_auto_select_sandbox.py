"""Service point auto-select replayed from the 2026-12-15 sandbox bookings.

Bookings 2906992967 (103 within SE) and 2906992975 (109 SE to DK) were sent
with ``dhl_freight_sweden_service_point_auto_select`` and no point
(tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json,
booking-2906992975-109-se-dk-auto-select.json). Each fixture's first exchange
is the probe's own lookup; the connector's lookup, booking, and print
responses that follow are replayed here through the proxy and parser.
The SE window does not list its points in ascending distance: its first
point, SE-602300 at 1.11 km, is what auto-select booked then, not the
nearest, SE-982000 at 0.58 km. Auto-select now books the smallest reported
distance, so the recorded 103 booking stays historical evidence of the
first-point rule, checked against the fixture alone, and a replay of the
recorded lookup shows the connector now books SE-982000; the recorded
booking and print responses only answer that replay and say nothing about
SE-982000. The DK window is in ascending distance, so 109 replays whole.
"""

import copy
import json
import pathlib
import typing
import unittest
from unittest.mock import patch

import karrio.core.models as models
import karrio.lib as lib
import karrio.sdk as karrio

from .fixture import as_dict, gateway

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "sandbox"
Booking103 = json.loads(
    (FIXTURES / "booking-2906992967-103-se-se-auto-select.json").read_text()
)
Booking109 = json.loads(
    (FIXTURES / "booking-2906992975-109-se-dk-auto-select.json").read_text()
)

# The sandbox suite's shipper, parcel, and recipients
# (sandbox_tests/dhl_freight_sweden/booking.py), so the replayed lookup
# request matches the recorded one.
_shipper = {
    "company_name": "Test Shipper AB",
    "person_name": "Sven Svensson",
    "address_line1": "Kungsgatan 1",
    "city": "Stockholm",
    "postal_code": "11143",
    "country_code": "SE",
    "phone_number": "+46 8 123 456",
    "email": "shipper@example.se",
}
_parcel = {
    "weight": 1.0,
    "length": 30.0,
    "width": 20.0,
    "height": 10.0,
    "weight_unit": "KG",
    "dimension_unit": "CM",
    "reference_number": "SANDBOX-TEST",
}
_recipient_se = {
    "person_name": "Anna Andersson",
    "address_line1": "Drottninggatan 10",
    "city": "Stockholm",
    "postal_code": "11151",
    "country_code": "SE",
    "phone_number": "+46 70 123 45 67",
    "email": "anna.andersson@example.se",
    "residential": True,
}
_recipient_dk = {
    "person_name": "Mette Hansen",
    "address_line1": "Vesterbrogade 10",
    "city": "København V",
    "postal_code": "1620",
    "country_code": "DK",
    "phone_number": "+45 20 12 34 56",
    "email": "mette.hansen@example.dk",
    "residential": True,
}

Payload103 = {
    "service": "dhl_freight_sweden_service_point_b2c",
    "shipper": _shipper,
    "recipient": _recipient_se,
    "parcels": [_parcel],
    "options": {"dhl_freight_sweden_service_point_auto_select": True},
}
Payload109 = {
    "service": "dhl_freight_sweden_parcel_connect_b2c",
    "shipper": _shipper,
    "recipient": _recipient_dk,
    "parcels": [_parcel],
    "options": {
        "dhl_freight_sweden_service_point_auto_select": True,
        "dhl_freight_sweden_payer_code": "022",
    },
}


def _connector_exchanges(fixture: dict) -> typing.List[dict]:
    """The connector's lookup, booking, and print exchanges, after the probe's lookup."""
    return copy.deepcopy(fixture["exchanges"][1:])


def _access_point(request: dict) -> dict:
    return next(party for party in request["parties"] if party["type"] == "AccessPoint")


def _beside_access_point(request: dict) -> dict:
    """The booking request without its AccessPoint party or party ids.

    The replay gateway's account number differs from the sandbox account the
    fixture recorded as the Consignor id.
    """
    return {
        **request,
        "parties": [
            {key: value for key, value in party.items() if key != "id"}
            for party in request["parties"]
            if party["type"] != "AccessPoint"
        ],
    }


class TestServicePointAutoSelectSandboxReplay(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def _replay(self, payload: dict, fixture: dict):
        exchanges = _connector_exchanges(fixture)
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [lib.to_json(exchange["response"]) for exchange in exchanges]
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )
        sent = [as_dict(lib.to_dict(call.kwargs["data"])) for call in mock.call_args_list]
        return exchanges, sent, details, messages

    def test_103_recorded_booking_sent_the_first_window_point(self):
        lookup, booking = Booking103["exchanges"][1], Booking103["exchanges"][2]

        self.assertEqual(lookup["response"]["servicePoints"][0]["id"], "SE-602300")
        self.assertEqual(_access_point(booking["request"])["id"], "6023")
        self.assertEqual(Booking103["booking_id"], "2906992967")

    def test_103_recorded_window_now_books_the_nearest_point(self):
        exchanges, sent, details, messages = self._replay(Payload103, Booking103)

        self.assertEqual(lib.to_dict(messages), [])
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0], exchanges[0]["request"])
        self.assertEqual(_access_point(sent[1])["id"], "9820")
        self.assertEqual(
            _beside_access_point(sent[1]),
            _beside_access_point(exchanges[1]["request"]),
        )
        assert details is not None
        self.assertEqual(
            details.meta["service_point"],
            {
                "id": "9820",
                "lookup_id": "SE-982000",
                "name": "H.T. ROSIS GODIS & TOBAK T-BANEPLAN",
                "street": "SVEAVÄGEN 20",
                "postal_code": "11157",
                "city": "STOCKHOLM",
                "country_code": "SE",
                "auto_selected": True,
            },
        )

    def test_103_window_first_point_is_not_the_nearest(self):
        points = Booking103["exchanges"][1]["response"]["servicePoints"]
        nearest = min(points, key=lambda point: point["distance"])

        self.assertEqual((points[0]["id"], points[0]["distance"]), ("SE-602300", 1.11))
        self.assertEqual((nearest["id"], nearest["distance"]), ("SE-982000", 0.58))

    def test_109_books_the_first_pick_up_point_as_its_lookup_id(self):
        exchanges, sent, details, messages = self._replay(Payload109, Booking109)

        self.assertEqual(lib.to_dict(messages), [])
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0], exchanges[0]["request"])
        self.assertEqual(_access_point(sent[1]), _access_point(exchanges[1]["request"]))
        self.assertEqual(_access_point(sent[1])["id"], "115191")
        assert details is not None
        self.assertEqual(details.tracking_number, "2906992975")
        self.assertEqual(
            details.meta["service_point"],
            {
                "id": "115191",
                "lookup_id": "115191",
                "name": "SHOP",
                "street": "Vesterbrogade 10",
                "postal_code": "1620",
                "city": "København V",
                "country_code": "DK",
                "auto_selected": True,
            },
        )


if __name__ == "__main__":
    unittest.main()
