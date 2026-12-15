"""DHL Freight (SE API Farm) service point auto-select tests.

``dhl_freight_sweden_service_point_auto_select`` books 103 and 109 to the
point with the smallest reported distance in the nearest lookup when the
shipment names no point: the proxy runs the code resolution's lookup
(recipient anchor, booked service, first parcel), rebuilds the request
with that point's explicit options, and reports the point as
``meta.service_point``. A supplied code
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
import karrio.providers.dhl_freight_sweden.service_points as provider_service_points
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

    def test_create_shipment_103_books_nearest_of_unordered_window(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [
                Window103NearestSecond,
                _booking("TI-103-0102", 103),
                PrintResponse,
            ]
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**AutoSelectPayload103))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 3)
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"])),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ExplicitPayload103)
                )
            ),
        )
        self.assertEqual(details.meta["service_point"]["id"], "9820")
        self.assertEqual(details.meta["service_point"]["lookup_id"], "SE-982000")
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


class TestNearestServicePoint(unittest.TestCase):
    """The auto-select rule: smallest reported distance, carrier order breaks ties.

    Distances compare in one scale after their ``distance_unit`` (m, km, or
    mi); a point whose distance is missing, not a finite number, or in a
    missing or unknown unit sorts after every point that has one.
    """

    def _pick(self, *distances):
        """Pick among points whose bare distances are in km.

        A ``(distance, unit)`` pair sets the unit, ``_MISSING`` as the unit
        leaves it out.
        """
        points = [
            {"id": f"P{index}", **_distance_fields(distance)}
            for index, distance in enumerate(distances)
        ]
        point = provider_service_points.nearest_service_point(points)
        return None if point is None else point["id"]

    def test_units_compare_in_one_scale(self):
        cases = [
            ("metres below kilometres", ((0.8, "km"), (700, "m")), "P1"),
            ("miles below metres", ((700, "m"), (0.4, "mi")), "P1"),
            ("kilometres below miles", ((0.5, "mi"), (0.75, "km")), "P1"),
            ("equal after conversion", ((1, "km"), (1000, "m")), "P0"),
            ("unit case and spaces", ((0.9, "km"), (0.3, " KM ")), "P1"),
            ("numeric text in metres", ((0.9, "km"), ("300", "m")), "P1"),
        ]
        for name, distances, expected in cases:
            with self.subTest(name):
                self.assertEqual(self._pick(*distances), expected)

    def test_missing_or_unknown_unit_sorts_last(self):
        cases = [
            ("absent unit", ((0.1, _MISSING), 2.0), "P1"),
            ("null unit", ((0.1, None), 2.0), "P1"),
            ("unknown unit", ((0.1, "ft"), 2.0), "P1"),
            ("spelled-out unit", ((0.1, "metres"), 2.0), "P1"),
            ("all without a known unit", ((0.1, "ft"), (0.05, None)), "P0"),
        ]
        for name, distances, expected in cases:
            with self.subTest(name):
                self.assertEqual(self._pick(*distances), expected)

    def test_unordered_window_picks_the_nearest(self):
        self.assertEqual(self._pick(1.11, 0.83, 0.75, 0.58, 1.2), "P3")

    def test_zero_distance_is_a_distance(self):
        self.assertEqual(self._pick(0.4, 0.0), "P1")

    def test_tie_keeps_carrier_order(self):
        self.assertEqual(self._pick(0.9, 0.5, 0.5, 0.7), "P1")

    def test_missing_distance_sorts_after_distanced_points(self):
        cases = [
            ("absent", (_MISSING, 2.0, 1.5), "P2"),
            ("null", (None, 2.0), "P1"),
            ("unparseable text", ("near", 2.0), "P1"),
            ("boolean", (True, 2.0), "P1"),
            ("not finite", (float("nan"), 2.0), "P1"),
            ("numeric text", ("0.3", 2.0), "P0"),
        ]
        for name, distances, expected in cases:
            with self.subTest(name):
                self.assertEqual(self._pick(*distances), expected)

    def test_all_missing_keeps_the_carriers_first(self):
        self.assertEqual(self._pick(_MISSING, None, "far"), "P0")

    def test_empty_window_has_no_point(self):
        self.assertIsNone(provider_service_points.nearest_service_point([]))


_MISSING = object()


def _distance_fields(distance) -> dict:
    value, unit = distance if isinstance(distance, tuple) else (distance, "km")
    return {
        **({} if value is _MISSING else {"distance": value}),
        **({} if unit is _MISSING else {"distance_unit": unit}),
    }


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

# Window103 with its points swapped, so the carrier's first point is not the
# nearest, as in the 2026-12-15 SE sandbox window
# (fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json).
Window103NearestSecond = """{
  "status": "OK",
  "servicePoints": [
    {
      "id": "SE-241500",
      "servicePointId": "SE-241500",
      "name": "SVEA GODIS",
      "street": "SVEAVÄGEN 74",
      "cityName": "STOCKHOLM",
      "postalCode": "11359",
      "countryCode": "SE",
      "distance": 0.64,
      "distanceUnit": "km",
      "locationType": "servicepoint",
      "serviceTypes": ["parcel:pick-up", "parcel:drop-off"]
    },
    {
      "id": "SE-982000",
      "servicePointId": "SE-982000",
      "name": "H.T. ROSIS GODIS & TOBAK T-BANEPLAN",
      "street": "SVEAVÄGEN 20",
      "cityName": "STOCKHOLM",
      "postalCode": "11157",
      "countryCode": "SE",
      "distance": 0.0,
      "distanceUnit": "km",
      "locationType": "locker",
      "serviceTypes": ["parcel:pick-up", "cash-on-delivery"]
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
