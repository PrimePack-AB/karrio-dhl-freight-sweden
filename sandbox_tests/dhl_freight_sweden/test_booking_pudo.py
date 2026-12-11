"""Sandbox segment ``booking-pudo``: service point lookup chained into a booking.

Each test finds the service points nearest the recipient, picks the first
candidate with an id, a complete address, and a sub type the connector accepts
for the destination, and books it as the AccessPoint party addressed by the
lookup's ``id``: 103 within SE and 109 from SE to PL (payer code 022, SENT
free) and DK (payer code 022).

The ``..._service_point_code`` tests book the same lanes through the implicit
resolution instead: the payload carries only the chosen point's ``id`` under
``dhl_freight_sweden_service_point_code``, and the connector runs the nearest
lookup and synthesizes the explicit options itself. Each consumes one booking
from the budget and is never retried after a rejection.

The ``..._service_point_auto_select`` tests book with
``dhl_freight_sweden_service_point_auto_select`` and no point at all, after a
free lookup with the connector's own window (recipient, booked service, first
parcel, ten points), and assert that the booking reports that lookup's first
point as ``meta.service_point``.
"""

import unittest

import karrio.lib as lib
import karrio.providers.dhl_freight_sweden.service_points as service_points
import karrio.providers.dhl_freight_sweden.units as provider_units
from . import booking, harness


class TestSandboxBookingPudo(unittest.TestCase):
    session: harness.Session

    @classmethod
    def setUpClass(cls):
        cls.session = harness.require_segment("booking-pudo")
        cls.gateway = cls.session.gateway()

    def setUp(self):
        self.maxDiff = None

    def nearest_point(self, label: str, product: str, recipient: dict) -> dict:
        point, messages = booking.nearest_service_point(
            self.session, self.gateway, label, product, recipient
        )

        self.assertEqual(lib.to_dict(messages), [])
        if point is None:
            self.fail(f"no service point candidate for {product} near {recipient['city']}")
        return point

    def first_window_point(self, label: str, product: str, recipient: dict) -> dict:
        settings = harness.settings_of(self.gateway)
        request = service_points.service_points_request(
            dict(
                address=dict(
                    street=recipient["address_line1"],
                    city=recipient["city"],
                    postal_code=recipient["postal_code"],
                    country_code=recipient["country_code"],
                ),
                max_items=provider_units.SERVICE_POINT_CODE_WINDOW_SIZE,
                parcel=booking.PARCEL,
                service=provider_units.ShippingService.map(product).name_or_key,
            ),
            settings,
        )
        try:
            points, messages = service_points.parse_service_points_response(
                harness.proxy_of(self.gateway).find_service_points(request), settings
            )
        finally:
            self.session.capture(self.gateway, label)
        self.session.capture_parsed(
            label, dict(points=points, messages=lib.to_dict(messages))
        )

        self.assertEqual(lib.to_dict(messages), [])
        if not points:
            self.fail(f"no service point for {product} near {recipient['city']}")
        return points[0]

    def assert_auto_selected(self, shipment, point: dict, booked_id: str) -> None:
        address = point.get("address") or {}
        self.assertEqual(
            shipment.meta["service_point"],
            dict(
                id=booked_id,
                lookup_id=point["id"],
                name=point.get("name"),
                street=address.get("street"),
                postal_code=address.get("postal_code"),
                city=address.get("city"),
                country_code=address.get("country_code"),
                auto_selected=True,
            ),
        )

    def test_book_103_service_point_se(self):
        booking.require_booking(self, self.session, "103", "SE")
        point = self.nearest_point("service-points-103-se", "103", booking.RECIPIENTS["SE"])

        booking.book(
            self,
            self.session,
            self.gateway,
            "103",
            dict(
                service="103",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["SE"],
                parcels=[booking.PARCEL],
                options=booking.service_point_options(point),
            ),
        )

    def test_book_109_service_point_pl(self):
        booking.require_booking(self, self.session, "109", "PL")
        point = self.nearest_point("service-points-109-pl", "109", booking.RECIPIENTS["PL"])

        booking.book(
            self,
            self.session,
            self.gateway,
            "109",
            dict(
                service="109",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["PL"],
                parcels=[booking.PARCEL],
                options=dict(
                    **booking.service_point_options(point),
                    **booking.SENT_FREE,
                    dhl_freight_sweden_payer_code="022",
                ),
            ),
        )

    def test_book_109_service_point_dk_lookup_id(self):
        booking.require_booking(self, self.session, "109", "DK")
        point = self.nearest_point("service-points-109-dk-id", "109", booking.RECIPIENTS["DK"])

        booking.book(
            self,
            self.session,
            self.gateway,
            "109",
            dict(
                service="109",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["DK"],
                parcels=[booking.PARCEL],
                options=dict(
                    **booking.service_point_options(point),
                    dhl_freight_sweden_payer_code="022",
                ),
            ),
        )

    def test_book_103_service_point_code_se(self):
        booking.require_booking(self, self.session, "103", "SE")
        point = self.nearest_point(
            "service-points-code-103-se", "103", booking.RECIPIENTS["SE"]
        )

        booking.book(
            self,
            self.session,
            self.gateway,
            "103",
            dict(
                service="103",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["SE"],
                parcels=[booking.PARCEL],
                options={
                    "dhl_freight_sweden_service_point_code": point["id"],
                },
            ),
        )

    def test_book_109_service_point_code_dk(self):
        booking.require_booking(self, self.session, "109", "DK")
        point = self.nearest_point(
            "service-points-code-109-dk", "109", booking.RECIPIENTS["DK"]
        )

        booking.book(
            self,
            self.session,
            self.gateway,
            "109",
            dict(
                service="109",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["DK"],
                parcels=[booking.PARCEL],
                options=dict(
                    dhl_freight_sweden_service_point_code=point["id"],
                    dhl_freight_sweden_payer_code="022",
                ),
            ),
        )

    def test_book_103_service_point_auto_select_se(self):
        booking.require_booking(self, self.session, "103", "SE")
        point = self.first_window_point(
            "service-points-auto-select-103-se", "103", booking.RECIPIENTS["SE"]
        )

        shipment = booking.book(
            self,
            self.session,
            self.gateway,
            "103",
            dict(
                service="103",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["SE"],
                parcels=[booking.PARCEL],
                options={"dhl_freight_sweden_service_point_auto_select": True},
            ),
        )
        # 103 books the SE-nnnn00 lookup id as its four-digit terminal id.
        self.assert_auto_selected(shipment, point, point["id"][3:7])

    def test_book_109_service_point_auto_select_dk(self):
        booking.require_booking(self, self.session, "109", "DK")
        point = self.first_window_point(
            "service-points-auto-select-109-dk", "109", booking.RECIPIENTS["DK"]
        )

        shipment = booking.book(
            self,
            self.session,
            self.gateway,
            "109",
            dict(
                service="109",
                shipper=booking.SHIPPER,
                recipient=booking.RECIPIENTS["DK"],
                parcels=[booking.PARCEL],
                options=dict(
                    dhl_freight_sweden_service_point_auto_select=True,
                    dhl_freight_sweden_payer_code="022",
                ),
            ),
        )
        self.assert_auto_selected(shipment, point, point["id"])
