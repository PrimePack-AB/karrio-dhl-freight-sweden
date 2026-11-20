"""DHL Freight (SE API Farm) service point code resolution tests.

``dhl_freight_sweden_service_point_code`` books to a chosen point in one
call: the proxy runs the nearest lookup anchored on the recipient, matches
the code against the window by shape, and rebuilds the request through the
pure builder with the point's explicit options.

The window fixtures carry the committed lookup shapes: ``WindowDK``'s
591371 locker and 591479 shop mirror the AccessPoint parties of
test_shipment.py (booking-2906785361's lookup id), and ``Window103``'s
SE-982000 values mirror fixtures/sandbox/
lookup-service-points-se-capacity-not-applied.json.
"""

import unittest
from unittest.mock import patch

import karrio.lib as lib
import karrio.sdk as karrio
import karrio.core.models as models
from karrio.providers.dhl_freight_sweden.shipment.create import (
    ServicePointCodeError,
    ServicePointCountryError,
)

from .fixture import (
    answers,
    as_dict,
    detail_keys,
    gateway,
    http_error,
    proxy_of,
    serialize_request,
)
from .test_shipment import (
    PrintResponse,
    ShipmentPayload109,
    _booking,
    _payload,
    _recipient_dk,
    _recipient_se,
    _with_options,
)


class TestDHLFreightServicePointCode(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None

    def test_create_shipment_request_with_code_option(self):
        request = gateway.mapper.create_shipment_request(
            models.ShipmentRequest(**CodePayload109)
        )
        serialized = serialize_request(request)

        self.assertNotIn(
            "AccessPoint", [party["type"] for party in serialized["parties"]]
        )
        spec = as_dict(request.ctx["service_point_code"])
        self.assertEqual(spec["code"], "591371")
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
        self.assertEqual(
            spec["parcel"],
            {
                "dimension_unit": "CM",
                "height": 15.0,
                "is_document": False,
                "length": 30.0,
                "options": {},
                "reference_number": "REF-001",
                "weight": 5.0,
                "weight_unit": "KG",
                "width": 20.0,
            },
        )

    def test_create_shipment_request_code_conflicts_with_family(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            with self.assertRaises(ServicePointCodeError) as context:
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(
                        **_with_options(
                            ShipmentPayload109,
                            {
                                "dhl_freight_sweden_service_point_code": "591371",
                                "dhl_freight_sweden_service_point": "591371",
                                "dhl_freight_sweden_service_point_name": (
                                    "Pakkeboks Westmarket"
                                ),
                            },
                        )
                    )
                )
            mock.assert_not_called()

        exception = context.exception
        self.assertEqual(exception.code, "SHIPPING_SDK_FIELD_ERROR")
        self.assertEqual(
            detail_keys(exception),
            {
                "dhl_freight_sweden_service_point_code",
                "dhl_freight_sweden_service_point",
                "dhl_freight_sweden_service_point_name",
            },
        )
        self.assertIn("dhl_freight_sweden_service_point_code", str(exception))
        self.assertIn(
            "dhl_freight_sweden_service_point, "
            "dhl_freight_sweden_service_point_name",
            str(exception),
        )

    def test_create_shipment_resolves_id_code(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [WindowDK, _booking("TI-109-0001", 109), PrintResponse]
            details, messages = (
                karrio.Shipment.create(models.ShipmentRequest(**CodePayload109))
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 3)
        self.assertIn(
            "findnearestservicepoints", mock.call_args_list[0].kwargs["url"]
        )
        self.assertEqual(
            mock.call_args_list[0].kwargs["method"], "POST"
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
        self.assertEqual(
            as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"])),
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload109)
                )
            ),
        )
        self.assertEqual(details.tracking_number, "TI-109-0001")
        self.assertEqual(lib.to_dict(messages), [])

    def test_create_shipment_resolves_service_point_id_code(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [WindowDK, _booking("TI-109-0002", 109), PrintResponse]
            details, _ = (
                karrio.Shipment.create(
                    models.ShipmentRequest(**CodePayload109ServicePointId)
                )
                .from_(gateway)
                .parse()
            )

        booking = as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"]))
        access_point = next(
            party
            for party in booking["parties"]
            if party["type"] == "AccessPoint"
        )
        self.assertEqual(access_point["id"], "591371")
        self.assertEqual(
            booking,
            serialize_request(
                gateway.mapper.create_shipment_request(
                    models.ShipmentRequest(**ShipmentPayload109)
                )
            ),
        )
        self.assertEqual(details.tracking_number, "TI-109-0002")

    def test_create_shipment_resolves_103_terminal_code(self):
        for code in ("9820", "SE-982000"):
            with self.subTest(code=code):
                payload = _payload(
                    "dhl_freight_sweden_service_point_b2c",
                    _recipient_se,
                    {"dhl_freight_sweden_service_point_code": code},
                )
                with patch(
                    "karrio.mappers.dhl_freight_sweden.proxy.lib.request"
                ) as mock:
                    mock.side_effect = [
                        Window103,
                        _booking("TI-103-0001", 103),
                        PrintResponse,
                    ]
                    details, messages = (
                        karrio.Shipment.create(models.ShipmentRequest(**payload))
                        .from_(gateway)
                        .parse()
                    )

                booking = as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"]))
                access_point = next(
                    party
                    for party in booking["parties"]
                    if party["type"] == "AccessPoint"
                )
                self.assertEqual(access_point["id"], "9820")
                self.assertEqual(access_point["subType"], "ParcelStation")
                self.assertEqual(
                    booking,
                    serialize_request(
                        gateway.mapper.create_shipment_request(
                            models.ShipmentRequest(**ExplicitPayload103)
                        )
                    ),
                )
                self.assertEqual(details.tracking_number, "TI-103-0001")
                self.assertEqual(lib.to_dict(messages), [])

    def test_create_shipment_ambiguous_id_first_wins(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [WindowFI, _booking("TI-109-0003", 109), PrintResponse]
            details, _ = (
                karrio.Shipment.create(
                    models.ShipmentRequest(**CodePayload109Ambiguous)
                )
                .from_(gateway)
                .parse()
            )

        booking = as_dict(lib.to_dict(mock.call_args_list[1].kwargs["data"]))
        access_point = next(
            party
            for party in booking["parties"]
            if party["type"] == "AccessPoint"
        )
        self.assertEqual(access_point["id"], "3201")
        self.assertEqual(access_point["name"], "Posti Point One")
        self.assertEqual(details.tracking_number, "TI-109-0003")

    def test_create_shipment_code_not_in_window(self):
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [WindowDK]
            details, messages = (
                karrio.Shipment.create(
                    models.ShipmentRequest(**CodePayload109Miss)
                )
                .from_(gateway)
                .parse()
            )

        self.assertEqual(mock.call_count, 1)
        self.assertIsNone(details)
        self.assertEqual(
            [message.code for message in messages],
            ["SERVICE_POINT_CODE_NOT_FOUND"],
        )
        for candidate in ("591371", "591479", "8009-591371", "8009-591479"):
            self.assertIn(candidate, messages[0].message)
        self.assertIn("'999999'", messages[0].message)

    def test_create_shipment_lookup_failure(self):
        cases = [
            (LocatorError, "Error", "No servicepoints found for the given address"),
            (http_error(500, "upstream unavailable"), "SHIPPING_SDK_INTERNAL_ERROR", None),
        ]

        for response, code, message in cases:
            with self.subTest(code=code):
                with patch(
                    "karrio.mappers.dhl_freight_sweden.proxy.lib.request"
                ) as mock:
                    mock.side_effect = answers(response)
                    details, messages = (
                        karrio.Shipment.create(
                            models.ShipmentRequest(**CodePayload109)
                        )
                        .from_(gateway)
                        .parse()
                    )

                self.assertEqual(mock.call_count, 1)
                self.assertIsNone(details)
                self.assertEqual([m.code for m in messages], [code])
                if message is not None:
                    self.assertEqual(messages[0].message, message)

    def test_create_shipment_guard_failure_on_synthesized_details(self):
        request = gateway.mapper.create_shipment_request(
            models.ShipmentRequest(**CodePayload103ForeignPoint)
        )
        with patch("karrio.mappers.dhl_freight_sweden.proxy.lib.request") as mock:
            mock.side_effect = [Window103ForeignPoint]
            with self.assertRaises(ServicePointCountryError) as context:
                proxy_of(gateway).create_shipment(request)

        self.assertEqual(mock.call_count, 1)
        self.assertEqual(
            detail_keys(context.exception),
            {"dhl_freight_sweden_service_point_country_code"},
        )


CodePayload109 = _payload(
    "dhl_freight_sweden_parcel_connect_b2c",
    _recipient_dk,
    {"dhl_freight_sweden_service_point_code": "591371"},
)

CodePayload109ServicePointId = _payload(
    "dhl_freight_sweden_parcel_connect_b2c",
    _recipient_dk,
    {"dhl_freight_sweden_service_point_code": "8009-591371"},
)

CodePayload109Miss = _payload(
    "dhl_freight_sweden_parcel_connect_b2c",
    _recipient_dk,
    {"dhl_freight_sweden_service_point_code": "999999"},
)

CodePayload103ForeignPoint = _payload(
    "dhl_freight_sweden_service_point_b2c",
    _recipient_se,
    {"dhl_freight_sweden_service_point_code": "2305"},
)

_recipient_fi = {
    **_recipient_se,
    "city": "Helsinki",
    "postal_code": "00100",
    "country_code": "FI",
}

CodePayload109Ambiguous = _payload(
    "dhl_freight_sweden_parcel_connect_b2c",
    _recipient_fi,
    {"dhl_freight_sweden_service_point_code": "3201"},
)

# The explicit-options form of the SE-982000 booking the code resolves to.
ExplicitPayload103 = _payload(
    "dhl_freight_sweden_service_point_b2c",
    _recipient_se,
    {
        "dhl_freight_sweden_service_point": "SE-982000",
        "dhl_freight_sweden_service_point_type": "ParcelStation",
        "dhl_freight_sweden_service_point_name": (
            "H.T. ROSIS GODIS & TOBAK T-BANEPLAN"
        ),
        "dhl_freight_sweden_service_point_street": "SVEAVÄGEN 20",
        "dhl_freight_sweden_service_point_city": "STOCKHOLM",
        "dhl_freight_sweden_service_point_postal_code": "11157",
        "dhl_freight_sweden_service_point_country_code": "SE",
    },
)

WindowDK = """{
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
      "serviceTypes": ["parcel:pick-up", "parcel:drop-off"]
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

Window103 = """{
  "status": "OK",
  "servicePoints": [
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
    },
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
    }
  ]
}"""

WindowFI = """{
  "status": "OK",
  "servicePoints": [
    {
      "id": "3201",
      "servicePointId": "8009-3201",
      "name": "Posti Point One",
      "street": "Mannerheimintie 1",
      "cityName": "Helsinki",
      "postalCode": "00100",
      "countryCode": "FI",
      "distance": 0.2,
      "distanceUnit": "km",
      "locationType": "servicepoint",
      "serviceTypes": ["parcel:pick-up"]
    },
    {
      "id": "3201",
      "servicePointId": "8009-3202",
      "name": "Posti Point Two",
      "street": "Mannerheimintie 2",
      "cityName": "Helsinki",
      "postalCode": "00100",
      "countryCode": "FI",
      "distance": 0.3,
      "distanceUnit": "km",
      "locationType": "servicepoint",
      "serviceTypes": ["parcel:pick-up"]
    }
  ]
}"""

LocatorError = """{
  "status": "Error",
  "errorMessage": "No servicepoints found for the given address",
  "servicePoints": []
}"""

# A Swedish id shape on a Danish point: the id passes the 103 terminal
# check and the complete details pass the postal checks, so the rebuild
# fails in the country guard the synthesized details feed.
Window103ForeignPoint = """{
  "status": "OK",
  "servicePoints": [
    {
      "id": "SE-230500",
      "servicePointId": "SE-230500",
      "name": "Pakkeboks Westmarket",
      "street": "Matthæusgade 46",
      "cityName": "København V",
      "postalCode": "1600",
      "countryCode": "DK",
      "distance": 0.4,
      "distanceUnit": "km",
      "locationType": "locker",
      "serviceTypes": ["parcel:pick-up"]
    }
  ]
}"""


if __name__ == "__main__":
    unittest.main()
