"""DHL Freight (SE API Farm) service point auto-select tests.

``dhl_freight_sweden_service_point_auto_select`` books 103 and 109 to the
first point of the nearest lookup when the shipment names no point: the
proxy runs the code resolution's lookup (recipient anchor, booked service,
first parcel), rebuilds the request with the first point's explicit
options, and reports the point as ``meta.service_point``. A supplied code
or explicit point wins, an empty window fails as
``SERVICE_POINT_NOT_FOUND`` naming the searched address, and a failed
lookup request fails as a transport error, neither sending a booking.
"""

import unittest
import urllib.error
from unittest.mock import patch

import karrio.lib as lib
import karrio.sdk as karrio
import karrio.core.models as models
from karrio.providers.dhl_freight_sweden.shipment.create import OptionValueError

from .fixture import answers, as_dict, gateway, http_error, serialize_request
from .test_service_point_code import ExplicitPayload103, Window103, WindowDK
from .test_shipment import (
    PrintResponse,
    ShipmentPayload102,
    ShipmentPayload109,
    ShipmentPayload109Shop,
    _booking,
    _payload,
    _recipient_dk,
    _recipient_se,
    _with_options,
)

AUTO_SELECT = {"dhl_freight_sweden_service_point_auto_select": True}


class TestDHLFreightServicePointAutoSelect(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def test_create_shipment_request_with_auto_select(self):
        request = gateway.mapper.create_shipment_request(
            models.ShipmentRequest(**AutoSelectPayload109)
        )
        serialized = serialize_request(request)

        self.assertNotIn(
            "AccessPoint", [party["type"] for party in serialized["parties"]]
        )
        self.assertIsNone(request.ctx["service_point_code"])
        spec = as_dict(request.ctx["service_point_auto_select"])
        self.assertEqual(
            spec["address"],
            {
                "street": "Storgatan 2",
                "additional_address_info": None,
                "city": "Frederiksberg",
                "postal_code": "2000",
                "country_code": "DK",
            },
        )
        self.assertEqual(spec["service"], "dhl_freight_sweden_parcel_connect_b2c")
        self.assertEqual(spec["parcel"]["weight"], 5.0)

    def test_create_shipment_109_books_first_pick_up_point(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [
                WindowDKDropOffFirst,
                _booking("TI-109-0101", 109),
                PrintResponse,
            ]
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**AutoSelectPayload109))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 3)
        self.assertIn(
            "findnearestservicepoints", mock.call_args_list[0].kwargs["url"]
        )
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[0].kwargs["data"])),
            {
                "address": {
                    "street": "Storgatan 2",
                    "cityName": "Frederiksberg",
                    "postalCode": "2000",
                    "countryCode": "DK",
                },
                "maxNumberOfItems": 10,
                "piece": {
                    "height": 15.0,
                    "length": 30.0,
                    "weight": 5.0,
                    "width": 20.0,
                },
            },
        )
        self.assertIn(
            "sendtransportinstruction", mock.call_args_list[1].kwargs["url"]
        )
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"])),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload109Shop)
                )
            ),
        )
        self.assertEqual(details.tracking_number, "TI-109-0101")
        self.assertEqual(
            details.meta["service_point"],
            {
                "id": "591479",
                "lookup_id": "591479",
                "name": "Føtex Vesterbrogade",
                "street": "Vesterbrogade 74",
                "postal_code": "1620",
                "city": "København V",
                "country_code": "DK",
                "auto_selected": True,
            },
        )
        self.assertEqual(lib.to_dict(messages), [])

    def test_create_shipment_103_books_first_point(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [Window103, _booking("TI-103-0101", 103), PrintResponse]
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**AutoSelectPayload103))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 3)
        booking = as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"]))
        access_point = next(
            party for party in booking["parties"] if party["type"] == "AccessPoint"
        )
        self.assertEqual(access_point["id"], "9820")
        self.assertEqual(
            booking,
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ExplicitPayload103)
                )
            ),
        )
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
        self.assertEqual(lib.to_dict(messages), [])

    def test_create_shipment_code_wins_over_auto_select(self):
        payload = _payload(
            "dhl_freight_sweden_parcel_connect_b2c",
            _recipient_dk,
            {**AUTO_SELECT, "dhl_freight_sweden_service_point_code": "591479"},
        )
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [WindowDK, _booking("TI-109-0102", 109), PrintResponse]
            details, _ = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 3)
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"])),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload109Shop)
                )
            ),
        )
        self.assertNotIn("service_point", details.meta)

    def test_create_shipment_explicit_point_wins_over_auto_select(self):
        payload = _with_options(
            ShipmentPayload109, {**ShipmentPayload109["options"], **AUTO_SELECT}
        )
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [_booking("TI-109-0103", 109), PrintResponse]
            details, _ = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 2)
        self.assertIn(
            "sendtransportinstruction", mock.call_args_list[0].kwargs["url"]
        )
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[0].kwargs["data"])),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload109)
                )
            ),
        )
        self.assertNotIn("service_point", details.meta)

    def test_create_shipment_empty_window(self):
        cases = [
            ("no points", EmptyWindow, None),
            ("no pick-up point for 109", WindowDKDropOffOnly, None),
            (
                "locator no-match answer",
                http_error(400, LocatorNoMatch),
                "No matching servicepoint was found",
            ),
        ]

        for name, response, carrier_text in cases:
            with self.subTest(name):
                with patch(
                    "karrio.mappers.dhl_freight_sweden.proxy.lib.request"
                ) as mock:
                    mock.side_effect = answers(response)
                    details, messages = (
                        karrio.Shipment.create(
                            models.ShipmentRequest(**AutoSelectPayload109)
                        )
                        .from_(gateway)
                        .parse()
                    )

                self.assertEqual(mock.call_count, 1)
                self.assertIsNone(details)
                self.assertEqual(
                    [message.code for message in messages],
                    ["SERVICE_POINT_NOT_FOUND"],
                )
                self.assertIn(
                    "Storgatan 2, 2000 Frederiksberg, DK", messages[0].message
                )
                self.assertEqual(
                    messages[0].details,
                    {
                        "references": {
                            "street": "Storgatan 2",
                            "postal_code": "2000",
                            "city": "Frederiksberg",
                            "country_code": "DK",
                        }
                    },
                )
                if carrier_text is not None:
                    self.assertIn(carrier_text, messages[0].message)

    def test_create_shipment_lookup_transport_failure(self):
        cases = [
            (
                "timeout",
                urllib.error.URLError("timed out"),
                "service point lookup failed: <urlopen error timed out>",
            ),
            (
                "connection error",
                urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
                "service point lookup failed: <urlopen error [Errno 111] Connection refused>",
            ),
            (
                "5xx without a body",
                http_error(500, "upstream unavailable"),
                "service point lookup failed: HTTP 500: upstream unavailable",
            ),
            (
                "5xx with a json body",
                http_error(503, LocatorUnavailable),
                "service point lookup failed: HTTP 503: Service temporarily unavailable",
            ),
        ]

        for name, response, prefix in cases:
            with self.subTest(name):
                with patch(
                    "karrio.mappers.dhl_freight_sweden.proxy.lib.request"
                ) as mock:
                    mock.side_effect = answers(response)
                    details, messages = (
                        karrio.Shipment.create(
                            models.ShipmentRequest(**AutoSelectPayload109)
                        )
                        .from_(gateway)
                        .parse()
                    )

                self.assertEqual(mock.call_count, 1)
                self.assertIsNone(details)
                self.assertEqual(
                    [message.code for message in messages],
                    ["SHIPPING_SDK_INTERNAL_ERROR"],
                )
                self.assertEqual(messages[0].message, prefix)

    def test_create_shipment_lookup_refused(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = answers(http_error(403, LocatorForbidden))
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**AutoSelectPayload109))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 1)
        self.assertIsNone(details)
        self.assertEqual(
            [(message.code, message.message) for message in messages],
            [("Error", "Client key not authorized")],
        )

    def test_create_shipment_other_service_ignores_auto_select(self):
        payload = _with_options(ShipmentPayload102, AUTO_SELECT)
        request = gateway.mapper.create_shipment_request(
            models.ShipmentRequest(**payload)
        )
        self.assertIsNone(request.ctx["service_point_auto_select"])
        self.assertEqual(
            serialize_request(request),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload102)
                )
            ),
        )

        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [_booking("TI-102-0101", 102), PrintResponse]
            details, _ = (
                karrio.Shipment.create(models.ShipmentRequest(**payload))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 2)
        self.assertNotIn("service_point", details.meta)

    def test_create_shipment_auto_select_off_by_default(self):
        for name, options in [
            ("unset", {}),
            ("false", {"dhl_freight_sweden_service_point_auto_select": False}),
        ]:
            with self.subTest(name):
                payload = _payload(
                    "dhl_freight_sweden_parcel_connect_b2c", _recipient_dk, options
                )
                request = gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**payload)
                )
                self.assertIsNone(request.ctx["service_point_auto_select"])

                with patch(
                    "karrio.mappers.dhl_freight_sweden.proxy.lib.request"
                ) as mock:
                    mock.side_effect = [_booking("TI-109-0104", 109), PrintResponse]
                    details, _ = (
                        karrio.Shipment.create(models.ShipmentRequest(**payload))
                        .from_(gateway)
                        .parse()
                    )

                self.assertEqual(mock.call_count, 2)
                self.assertIn(
                    "sendtransportinstruction", mock.call_args_list[0].kwargs["url"]
                )
                self.assertNotIn("service_point", details.meta)

    def test_create_shipment_request_auto_select_invalid_flag(self):
        with self.assertRaises(OptionValueError) as context:
            gateway.mapper.create_shipment_request(
                models.ShipmentRequest(
                    **_payload(
                        "dhl_freight_sweden_parcel_connect_b2c",
                        _recipient_dk,
                        {"dhl_freight_sweden_service_point_auto_select": "maybe"},
                    )
                )
            )

        self.assertIn(
            "dhl_freight_sweden_service_point_auto_select", str(context.exception)
        )


AutoSelectPayload109 = _payload(
    "dhl_freight_sweden_parcel_connect_b2c", _recipient_dk, AUTO_SELECT
)

AutoSelectPayload103 = _payload(
    "dhl_freight_sweden_service_point_b2c", _recipient_se, AUTO_SELECT
)

# WindowDK with its order reversed and the first point dropping off only, so
# the 109 parcel:pick-up drop leaves the shop as the first point.
WindowDKDropOffFirst = """{
  "status": "OK",
  "servicePoints": [
    {
      "id": "591371",
      "servicePointId": "8009-591371",
      "name": "Pakkeboks Westmarket",
      "street": "Matthæusgade 46",
      "cityName": "København V",
      "postalCode": "1600",
      "countryCode": "DK",
      "distance": 0.4,
      "distanceUnit": "km",
      "locationType": "locker",
      "serviceTypes": ["parcel:drop-off"]
    },
    {
      "id": "591479",
      "servicePointId": "8009-591479",
      "name": "Føtex Vesterbrogade",
      "street": "Vesterbrogade 74",
      "cityName": "København V",
      "postalCode": "1620",
      "countryCode": "DK",
      "distance": 0.9,
      "distanceUnit": "km",
      "locationType": "servicepoint",
      "serviceTypes": ["parcel:pick-up"]
    }
  ]
}"""

WindowDKDropOffOnly = """{
  "status": "OK",
  "servicePoints": [
    {
      "id": "591371",
      "servicePointId": "8009-591371",
      "name": "Pakkeboks Westmarket",
      "street": "Matthæusgade 46",
      "cityName": "København V",
      "postalCode": "1600",
      "countryCode": "DK",
      "distance": 0.4,
      "distanceUnit": "km",
      "locationType": "locker",
      "serviceTypes": ["parcel:drop-off"]
    }
  ]
}"""

EmptyWindow = """{"status": "OK", "servicePoints": []}"""

# The locator's answer to a search with no point, as the CH sandbox lookup
# recorded it (fixtures/sandbox/lookup-service-points-ch-8001-none.json).
LocatorNoMatch = """{
  "errorMessage": "No matching servicepoint was found",
  "status": "Error"
}"""

LocatorUnavailable = """{
  "errorMessage": "Service temporarily unavailable",
  "status": "Error"
}"""

LocatorForbidden = """{
  "errorMessage": "Client key not authorized",
  "status": "Error"
}"""


if __name__ == "__main__":
    unittest.main()
