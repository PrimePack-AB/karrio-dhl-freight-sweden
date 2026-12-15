"""Karrio DHL Freight client proxy."""

import typing
import urllib.parse

import attr
import karrio.lib as lib
import karrio.api.proxy as proxy
import karrio.core.models as models
import karrio.mappers.dhl_freight_sweden.settings as provider_settings
import karrio.providers.dhl_freight_sweden.address as provider_address
import karrio.providers.dhl_freight_sweden.product_matches as provider_product_matches
import karrio.providers.dhl_freight_sweden.service_points as provider_service_points
import karrio.providers.dhl_freight_sweden.units as provider_units
import karrio.providers.dhl_freight_sweden.utils as provider_utils
import karrio.schemas.dhl_freight_sweden.print_request_by_id as dhl_freight_sweden_print
from karrio.providers.dhl_freight_sweden.shipment import shipment_request
from karrio.universal.mappers.rating_proxy import RatingMixinProxy


class Proxy(proxy.Proxy):
    # Narrows the SDK base attribute to the connector settings the gateway
    # constructs this proxy with; pyright treats mutable attributes as invariant.
    settings: provider_settings.Settings  # pyright: ignore[reportIncompatibleVariableOverride]

    def validate_address(self, request: lib.Serializable) -> lib.Deserializable[dict]:
        """Look up the postal-code route for an address (PostalCodes API).

        GETs ``/postalcodes/{countryCode}/{postalCode}/route`` with the
        standard client-key header; the route body feeds the unified
        ``AddressValidationDetails`` through the shared evaluation helpers.
        A failed lookup (network error, timeout, or a body that is not JSON)
        deserializes to an empty body, which the helpers report as
        unverified rather than aborting the caller.
        """
        params = request.serialize()
        response = lib.failsafe(
            lambda: lib.request(
                url=f"{self.settings.postal_code_api_url}/postalcodes/"
                f"{urllib.parse.quote(str(params.get('country_code') or '').upper(), safe='')}/"
                f"{urllib.parse.quote(str(params.get('postal_code') or ''), safe='')}/route",
                trace=self.trace_as("json"),
                method="GET",
                headers={"client-key": self.settings.client_key},
                on_error=lib.error_decoder,
            )
        )

        return lib.Deserializable(
            response, provider_address.to_route_body, request.ctx
        )

    def get_rates(self, request: lib.Serializable) -> lib.Deserializable:
        """Resolve static prices from the server-side rate sheet.

        The SE API Farm pricequote API is not integrated, so rating
        delegates to the universal rating mixin against the service levels
        seeded in ``units.DEFAULT_SERVICES``; no carrier call is made.
        """
        # RatingMixinProxy.get_rates reads only self.settings, which this
        # proxy's RatingMixinSettings-derived settings satisfy.
        response = RatingMixinProxy.get_rates(
            typing.cast(RatingMixinProxy, self), request
        )

        return lib.Deserializable(response.deserialize(), lib.identity, request.ctx)

    def create_shipment(
        self, request: lib.Serializable
    ) -> lib.Deserializable[typing.List[dict]]:
        """Book a transport instruction, then print its documents by id.

        The shipment id only exists once the booking response returns, so the
        by-id print request is completed here with the runtime id and posted
        to ``/print/printdocumentsbyid`` — the booked shipment is not re-sent.
        A request carrying the service point code resolution spec is resolved
        first: the nearest lookup anchored on the recipient runs, and the
        request is rebuilt through the pure builder with the matched point's
        explicit options, or the booking stops on an in-band error body
        before any request leaves the proxy. Three config-gated pre-flights
        run next, product matches, the notification guard, and then address
        validation; their warnings travel to the parser as optional trailing
        elements. The product matches and notification modes come from the
        shipment's check options in the request context when set, and from
        the connection settings otherwise.
        """
        ctx = request.ctx or {}
        resolution = ctx.get("service_point_code")
        if resolution:
            rebuilt, failure = self._resolve_service_point_code(resolution)
            if rebuilt is None:
                assert failure is not None
                return lib.Deserializable(
                    [failure, "{}"],
                    lambda responses: [
                        provider_utils.to_dict(response) for response in responses
                    ],
                    ctx,
                )
            request = rebuilt
            ctx = request.ctx or {}
        auto_select = ctx.get("service_point_auto_select")
        if auto_select:
            rebuilt, service_point, failure = self._auto_select_service_point(
                auto_select
            )
            if rebuilt is None:
                assert failure is not None
                return lib.Deserializable(
                    [failure, "{}"],
                    lambda responses: [
                        provider_utils.to_dict(response) for response in responses
                    ],
                    ctx,
                )
            request = rebuilt
            ctx = {**(request.ctx or {}), "service_point": service_point}
        headers = {
            "Content-Type": "application/json",
            "client-key": self.settings.client_key,
        }
        data = provider_utils.to_dict(request.serialize())
        criteria = provider_product_matches.booking_match_criteria(data)
        product_mode = _preflight_mode(
            ctx.get("product_matches_check")
            or self.settings.connection_config.product_matches_check.state
        )
        notification_mode = _preflight_mode(
            ctx.get("notification_check")
            or self.settings.connection_config.notification_check.state
        )
        notification_requested = notification_mode != "off" and bool(
            (data.get("additionalServices") or {}).get("notification")
        )
        match_answer = self._match_answer(
            criteria, product_mode != "off" or notification_requested
        )

        warnings = [
            *self._product_match_messages(
                data, request, criteria, match_answer, product_mode
            ),
            *self._notification_messages(
                data, criteria, match_answer, notification_mode
            ),
            *self._destination_route_messages(request),
        ]

        booking = lib.request(
            url=f"{self.settings.transport_instruction_url}/transportinstruction/sendtransportinstruction",
            data=lib.to_json(data),
            trace=self.trace_as("json"),
            method="POST",
            headers=headers,
            on_error=lib.error_decoder,
        )

        instruction = (provider_utils.to_dict(booking) or {}).get("transportInstruction") or {}
        shipment_id = instruction.get("id")

        printed = lib.identity(
            lib.request(
                url=f"{self.settings.print_url}/print/printdocumentsbyid",
                data=lib.to_json(
                    lib.to_dict(
                        dhl_freight_sweden_print.PrintRequestByIDType(
                            shipmentIds=[shipment_id],
                            options=lib.to_object(
                                dhl_freight_sweden_print.OptionsType,
                                ctx.get("print_options") or {},
                            ),
                        )
                    )
                ),
                trace=self.trace_as("json"),
                method="POST",
                headers=headers,
                on_error=lib.error_decoder,
            )
            if shipment_id
            else "{}"
        )

        return lib.Deserializable(
            [booking, printed, *warnings],
            lambda responses: [
                provider_utils.to_dict(response) for response in responses
            ],
            ctx,
        )

    def _resolve_service_point_code(
        self, resolution: dict
    ) -> typing.Tuple[typing.Optional[lib.Serializable], typing.Optional[dict]]:
        """Resolve the code option into the explicit options, or fail in-band.

        The nearest lookup runs with the ruled parameters; a hit drops the
        code option, injects the family options derived from the matched
        point, and rebuilds the request through the pure builder, so every
        existing booking guard runs unchanged on the synthesized details. A
        miss, a locator in-band error, or a lookup that raises instead
        returns an error body in the locator's own ``status``/
        ``errorMessage`` convention, which the shared error parser turns
        into a ``Message``; no booking request leaves the proxy.
        """
        try:
            points, messages = provider_service_points.parse_service_points_response(
                self.find_service_points(
                    provider_service_points.code_resolution_request(
                        resolution, self.settings
                    )
                ),
                self.settings,
            )
        except Exception as exception:
            return None, dict(
                status="SHIPPING_SDK_INTERNAL_ERROR",
                errorMessage=str(exception),
            )

        if messages:
            return None, dict(
                status=messages[0].code,
                errorMessage="; ".join(
                    [messages[0].message]
                    + [f"{message.code}: {message.message}" for message in messages[1:]]
                ),
            )

        point = provider_service_points.match_service_point_code(
            points, resolution["code"]
        )
        if point is None:
            return (
                None,
                provider_service_points.service_point_code_not_found_body(
                    resolution["code"], points
                ),
            )

        payload = typing.cast(models.ShipmentRequest, resolution["payload"])
        return (
            shipment_request(
                attr.evolve(
                    payload,
                    options={
                        key: value
                        for key, value in (payload.options or {}).items()
                        if key != provider_units.SERVICE_POINT_CODE_OPTION
                    }
                    | provider_service_points.service_point_options(point),
                ),
                self.settings,
            ),
            None,
        )

    def _auto_select_service_point(
        self, auto_select: dict
    ) -> typing.Tuple[
        typing.Optional[lib.Serializable], typing.Optional[dict], typing.Optional[dict]
    ]:
        """Book the nearest window point, or fail in-band.

        The nearest lookup runs as for the code option, and the point with
        the smallest reported distance (after the 109 ``parcel:pick-up``
        drop; service_points.nearest_service_point) is injected as
        the explicit options and the request rebuilt through the pure
        builder, with the auto-select option dropped. The chosen point comes
        back for ``meta.service_point`` with the AccessPoint id the rebuilt
        request books. A lookup that raises or answers HTTP 5xx fails as
        ``SHIPPING_SDK_INTERNAL_ERROR`` whose text is ``LOOKUP_FAILED_PREFIX``
        and an ``HTTP`` or urlopen detail; a window without a
        point, including the locator's no-match answer, fails as
        ``SERVICE_POINT_NOT_FOUND`` naming the searched address; any other
        failing locator answer keeps the locator's own message codes.
        """
        try:
            response = self.find_service_points(
                provider_service_points.code_resolution_request(
                    auto_select, self.settings
                )
            )
            points, messages = provider_service_points.parse_service_points_response(
                response, self.settings
            )
        except Exception as exception:
            return None, None, dict(
                status="SHIPPING_SDK_INTERNAL_ERROR",
                errorMessage=f"{LOOKUP_FAILED_PREFIX}{exception}",
            )

        body = response.deserialize()
        http_status = body.get("http_status") if isinstance(body, dict) else None
        if isinstance(http_status, int) and http_status >= 500:
            return None, None, dict(
                status="SHIPPING_SDK_INTERNAL_ERROR",
                errorMessage=f"{LOOKUP_FAILED_PREFIX}HTTP {http_status}: "
                + "; ".join(message.message or "" for message in messages),
            )

        # The locator answers a search without a point in-band or with HTTP
        # 400 (fixtures/sandbox/lookup-service-points-ch-8001-none.json);
        # any other failing status (401, 403, 429) keeps the locator's own
        # message codes, as the code option does.
        if messages and http_status not in (None, 200, 400):
            return None, None, dict(
                status=messages[0].code,
                errorMessage="; ".join(
                    [messages[0].message or ""]
                    + [f"{message.code}: {message.message}" for message in messages[1:]]
                ),
            )

        point = provider_service_points.nearest_service_point(points)
        if point is None:
            return (
                None,
                None,
                provider_service_points.service_point_not_found_body(
                    auto_select["address"], messages
                ),
            )

        payload = typing.cast(models.ShipmentRequest, auto_select["payload"])
        rebuilt = shipment_request(
            attr.evolve(
                payload,
                options={
                    key: value
                    for key, value in (payload.options or {}).items()
                    if key != provider_units.SERVICE_POINT_AUTO_SELECT_OPTION
                }
                | provider_service_points.service_point_options(point),
            ),
            self.settings,
        )
        booked_id = next(
            (
                party.get("id")
                for party in provider_utils.to_dict(rebuilt.serialize()).get("parties")
                or []
                if party.get("type") == provider_units.PartyType.AccessPoint.value
            ),
            None,
        )
        return (
            rebuilt,
            provider_service_points.chosen_service_point(point, booked_id),
            None,
        )

    def schedule_pickup(self, request: lib.Serializable) -> lib.Deserializable[dict]:
        """Book a pickup through the PickupRequest API.

        The API has no cancel or update endpoint and a booked pickup cannot
        be cancelled electronically (product manual v5.26 §5.2 p14), so the
        proxy defines neither ``modify_pickup`` nor ``cancel_pickup``.
        """
        response = lib.request(
            url=f"{self.settings.pickup_request_url}/pickuprequest/pickuprequest",
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "client-key": self.settings.client_key,
            },
            on_error=lib.error_decoder,
        )

        return lib.Deserializable(response, provider_utils.to_dict, request.ctx)

    def _destination_route_messages(
        self, request: lib.Serializable
    ) -> typing.List[models.Message]:
        """Run the config-gated destination servability pre-flight.

        Off mode, products without a documented per-product flag, non-Swedish
        consignees, and missing postal codes skip the check with no HTTP
        call; the mode branch and fail-open semantics live in the provider's
        ``check_booking_route``.
        """
        mode = _preflight_mode(
            self.settings.connection_config.address_validation.state
        )
        destination = _booking_destination(provider_utils.to_dict(request.serialize()))

        if mode == "off" or destination is None:
            return []

        lookup = lib.Serializable(
            dict(
                country_code=destination["country_code"],
                postal_code=destination["postal_code"],
            ),
            provider_utils.to_dict,
            dict(service=destination["product"]),
        )
        return provider_address.check_booking_route(
            self.validate_address(lookup), self.settings, mode
        )

    def _product_match_messages(
        self,
        data: dict,
        request: lib.Serializable,
        criteria: typing.Any,
        answer: typing.Optional[
            typing.Tuple[typing.List[dict], typing.List[models.Message]]
        ],
        mode: str,
    ) -> typing.List[models.Message]:
        """Run the product matches booking guard in the resolved ``mode``.

        Off mode and ``PRODUCT_MATCH_UNGUARDED`` products skip the lookup
        silently; a booking whose consignor, or whose consignee and access
        point, lack a postal or country code skips it with a warning. A lookup
        that raises (a non-JSON HTTP error body, a network error) is turned
        into a message, so it leaves availability unverified rather than
        failing the booking.
        """
        if mode == "off" or criteria is None:
            return []

        if isinstance(criteria, provider_product_matches.CriteriaUnavailable):
            return [
                provider_product_matches.criteria_unavailable_warning(
                    criteria, self.settings
                )
            ]

        assert answer is not None
        products, messages = answer
        return provider_product_matches.check_booking_product(
            criteria,
            str(data.get("productCode")),
            products,
            messages,
            self.settings,
            mode,
            (request.ctx or {}).get("separate_agreement"),
        )

    def _match_answer(
        self, criteria: typing.Any, wanted: bool
    ) -> typing.Optional[
        typing.Tuple[typing.List[dict], typing.List[models.Message]]
    ]:
        """The parsed product matches answer for the booking guards.

        The lookup runs when a guard ``wanted`` it, the product guard in
        warn or enforce or the notification guard in warn or enforce with the
        flag set, and the criteria are available; both guards share the one
        answer, so a booking makes at most one matches call.
        """
        if (
            not wanted
            or criteria is None
            or isinstance(criteria, provider_product_matches.CriteriaUnavailable)
        ):
            return None

        try:
            return provider_product_matches.parse_product_matches_response(
                self.find_product_matches(
                    lib.Serializable(criteria, provider_utils.to_dict)
                ),
                self.settings,
            )
        except Exception as exception:
            return [], [
                provider_product_matches.lookup_failure(exception, self.settings)
            ]

    def _notification_messages(
        self,
        data: dict,
        criteria: typing.Any,
        answer: typing.Optional[
            typing.Tuple[typing.List[dict], typing.List[models.Message]]
        ],
        mode: str,
    ) -> typing.List[models.Message]:
        """Run the notification booking guard in the resolved ``mode``.

        The guard triggers only when the serialized request carries a truthy
        ``additionalServices.notification`` (an explicit false passes through)
        and the mode is not off; the matches lookup then runs even when the
        product guard is off. A ``PRODUCT_MATCH_UNGUARDED`` product, which no
        lookup covers, missing criteria, or a failed lookup leave the flag
        unverified: the booking proceeds with a warning in warn and enforce
        alike. In warn mode a definitive negative strips the flag before the
        booking POST.
        """
        flag = (data.get("additionalServices") or {}).get("notification")
        product = str(data.get("productCode") or "")

        if mode == "off" or not flag:
            return []

        if product in provider_units.PRODUCT_MATCH_UNGUARDED:
            return [
                provider_product_matches.notification_unverified_warning(
                    f"no product matches answer covers product {product}",
                    self.settings,
                )
            ]

        if criteria is None:
            return []

        if isinstance(criteria, provider_product_matches.CriteriaUnavailable):
            return [
                provider_product_matches.notification_unverified_warning(
                    f"{criteria.reason} for product matches", self.settings
                )
            ]

        assert answer is not None
        products, messages = answer
        warnings = provider_product_matches.check_booking_notification(
            criteria,
            str(data.get("productCode")),
            products,
            messages,
            self.settings,
            mode,
        )

        if mode == "warn" and any(
            message.code == "notification_not_offered" for message in warnings
        ):
            data.setdefault("additionalServices", {}).pop("notification", None)

        return warnings

    def find_product_matches(
        self, request: lib.Serializable
    ) -> lib.Deserializable[typing.Union[dict, list]]:
        """Look up matching products for an address pair (connector-local).

        POSTs the serialized ``MatchCriteria`` body to the Product API's
        ``/productmatches`` endpoint with the standard client-key headers; the
        caller invokes this duck-typed method directly on the proxy, as with
        the postnord ``find_service_points`` precedent.
        """
        response = lib.request(
            url=f"{self.settings.product_api_url}/productmatches",
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "client-key": self.settings.client_key,
            },
            on_error=lib.error_decoder,
        )

        return lib.Deserializable(response, provider_utils.to_json_body)

    def find_service_points(
        self, request: lib.Serializable
    ) -> lib.Deserializable[typing.Union[dict, list]]:
        """Look up the nearest service points for an address (connector-local).

        POSTs the serialized ``NearestServicePointRequest`` body to the
        Servicepoint API's ``findnearestservicepoints`` endpoint with the
        standard client-key headers; the caller invokes this duck-typed method
        directly on the proxy, as with the postnord precedent.
        """
        response = lib.request(
            url=f"{self.settings.service_point_locator_url}/servicepoint/findnearestservicepoints",
            data=lib.to_json(request.serialize()),
            trace=self.trace_as("json"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "client-key": self.settings.client_key,
            },
            on_error=lib.error_decoder,
        )

        return lib.Deserializable(response, provider_utils.to_json_body, request.ctx)


# primepack reads this prefix on a SHIPPING_SDK_INTERNAL_ERROR as a failure
# before any booking request was sent.
LOOKUP_FAILED_PREFIX = "service point lookup failed: "


def _preflight_mode(state: typing.Any) -> str:
    """Resolve a pre-flight mode setting to off, warn, or enforce.

    Config values are stored free-form: resolve case-insensitively and treat
    anything that names no mode as off, so an unrecognized value never
    silently enables a check.
    """
    mode = str(state or "").lower()
    return mode if mode in ("warn", "enforce") else "off"


def _booking_destination(data: dict) -> typing.Optional[dict]:
    """Consignee destination of a serialized transport instruction.

    Returns None unless the product has a documented per-product servability
    flag and the consignee is Swedish with a postal code — the pre-flight
    trigger scope.
    """
    parties = data.get("parties") or []
    consignee = next(
        (party for party in parties if party.get("type") == "Consignee"), None
    )
    address = (consignee or {}).get("address") or {}
    product = str(data.get("productCode") or "")
    postal_code = address.get("postalCode")

    if (
        product not in provider_address.PRODUCT_SERVICABILITY_FLAGS
        or str(address.get("countryCode") or "").upper() != "SE"
        or not postal_code
    ):
        return None

    return dict(
        country_code=str(address.get("countryCode")).upper(),
        postal_code=str(postal_code),
        product=product,
    )
