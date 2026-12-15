"""Karrio DHL Freight service points (connector-local capability).

The SE API Farm Servicepoint API returns the service points nearest an
address, with optional location-type, distance, and piece-capacity filters.
Karrio has no unified service-point contract, so this capability is
connector-local: the lookup is reached via ``gateway.proxy.find_service_points``
and parsed into a stable list of plain dicts (no generated schema), mirroring
the postnord ``service_points`` precedent.
"""

import math
import typing
import karrio.lib as lib
import karrio.core.errors as errors
import karrio.core.models as models
import karrio.providers.dhl_freight_sweden.error as error
import karrio.providers.dhl_freight_sweden.lookup as lookup
import karrio.providers.dhl_freight_sweden.shipment.create as shipment_create
import karrio.providers.dhl_freight_sweden.units as provider_units
import karrio.providers.dhl_freight_sweden.utils as provider_utils


ACCEPTED_PAYLOAD_KEYS = frozenset(
    {"address", "location_types", "max_items", "distance", "parcel", "service"}
)
# Product manual v5.26 §5.12 p57: "Always search for ten closest service
# points to get the most accurat reply."
DEFAULT_MAX_ITEMS = 10
# Product manual v5.26 §10.14.2.2 p232: for 109 only shops and stations with
# service type "parcel:pick-up" can be selected. §10.14.2.1 p231 (103)
# documents no serviceTypes rule — its response-field table lists id, name,
# street, postalCode, cityName, and featureCodes only — so a 103 lookup
# keeps every location type and code membership checks distance only.
REQUIRED_SERVICE_TYPES: typing.Dict[str, str] = {
    provider_units.ShippingService.dhl_freight_sweden_parcel_connect_b2c.name: "parcel:pick-up",
}
# Kilometres per unit of the locator's ``distanceUnit``.
DISTANCE_UNITS_IN_KM: typing.Dict[str, float] = {"m": 0.001, "km": 1.0, "mi": 1.609344}
# The in-band ``status`` of the error body synthesized for a code no window
# point carries.
SERVICE_POINT_CODE_NOT_FOUND = "SERVICE_POINT_CODE_NOT_FOUND"
# The in-band ``status`` of the error body synthesized for an auto-select
# window without a point.
SERVICE_POINT_NOT_FOUND = "SERVICE_POINT_NOT_FOUND"


class ServicePointServiceError(errors.ShippingSDKDetailedError):
    """Raised when a lookup's ``service`` is not a DHL Freight service name."""

    code = "SHIPPING_SDK_FIELD_ERROR"


def service_points_request(
    payload: dict,
    settings: provider_utils.Settings,
) -> lib.Serializable:
    """Build a ``NearestServicePointRequest`` body from a lookup payload.

    Top-level keys outside ``ACCEPTED_PAYLOAD_KEYS`` raise a field error
    rather than being silently dropped. ``parcel`` is one karrio
    ``Parcel``-shaped dict, chosen by the caller, that the point must fit;
    it is sent in KG/CM as the request ``piece``. ``max_items`` defaults to
    ``DEFAULT_MAX_ITEMS`` when omitted. ``service`` is a karrio service name
    that is not sent to DHL; it rides in the request context so that the
    parser can apply the service's ``REQUIRED_SERVICE_TYPES``.
    """
    lookup.guard_payload_keys(payload, ACCEPTED_PAYLOAD_KEYS, "service points")
    service = payload.get("service")
    if service is not None and service not in provider_units.ShippingService.__members__:
        raise ServicePointServiceError(
            f"The service points lookup does not know the service {service!r}; "
            "pass a DHL Freight service name such as "
            f"{provider_units.ShippingService.dhl_freight_sweden_parcel_connect_b2c.name}",
            details={"service": dict(code="invalid", message="unknown service name")},
        )
    address = payload.get("address") or {}
    distance = payload.get("distance") or {}
    parcel = payload.get("parcel")
    piece = lookup.to_metric_measurements(parcel) if parcel else None

    request = dict(
        address=dict(
            street=address.get("street"),
            streetNumber=address.get("street_number"),
            additionalAddressInfo=address.get("additional_address_info"),
            cityName=address.get("city"),
            postalCode=address.get("postal_code"),
            countryCode=provider_units.parent_country(address.get("country_code")),
        ),
        locationTypes=payload.get("location_types"),
        maxNumberOfItems=lib.identity(
            DEFAULT_MAX_ITEMS
            if payload.get("max_items") is None
            else payload.get("max_items")
        ),
        distance=distance.get("value"),
        distanceUnit=distance.get("unit"),
        piece=(
            dict(
                width=piece["width"],
                height=piece["height"],
                length=piece["length"],
                weight=piece["weight"],
            )
            if piece
            else None
        ),
    )

    return lib.Serializable(request, provider_utils.to_dict, dict(service=service))


def code_resolution_request(
    resolution: dict,
    settings: provider_utils.Settings,
) -> lib.Serializable:
    """Build the nearest lookup that resolves a booking's service point code.

    ``resolution`` is the spec ``shipment_request`` stashes for the
    ``dhl_freight_sweden_service_point_code`` option. The lookup is anchored
    on the booking's recipient address, asks for
    ``SERVICE_POINT_CODE_WINDOW_SIZE`` nearest points, names the booked
    service so its ``REQUIRED_SERVICE_TYPES`` drop applies, and passes the
    booking's first parcel so the piece capacity filter applies.
    """
    return service_points_request(
        dict(
            address=resolution["address"],
            max_items=provider_units.SERVICE_POINT_CODE_WINDOW_SIZE,
            service=resolution["service"],
            parcel=resolution["parcel"],
        ),
        settings,
    )


def match_service_point_code(
    points: typing.List[dict], code: str
) -> typing.Optional[dict]:
    """The first of ``points`` whose identifier matches the booking's code.

    The code's shape selects the field: a ``servicePointId``-shaped code
    (product manual v5.26 §10.14.2.2 p232) matches the unique
    ``service_point_id``, and any other code the ``id``, where a bare
    four-digit code also matches the ``SE-nnnn00`` id whose terminal form it
    is (§10.14.2.1 p231). Both sides are stripped and uppercased, and
    several matching points resolve to the first in the locator's response
    order, which is not always ascending distance (the 2026-12-15 SE
    sandbox window listed SE-982000 at 0.58 km eighth,
    tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json).
    """
    normalized = str(code).strip().upper()

    # The spec builder drops a blank code; it matches nothing here either,
    # not even a point without an id.
    if not normalized:
        return None

    if shipment_create.SERVICE_POINT_LOCATOR_SERVICE_POINT_ID.fullmatch(normalized):
        return next(
            (
                point
                for point in points
                if str(point.get("service_point_id") or "").strip().upper()
                == normalized
            ),
            None,
        )

    return next(
        (point for point in points if _point_id_matches(normalized, point.get("id"))),
        None,
    )


def nearest_service_point(points: typing.List[dict]) -> typing.Optional[dict]:
    """The point of ``points`` with the smallest reported ``distance``.

    The locator does not always list its window in ascending distance (the
    2026-12-15 SE sandbox window listed SE-982000 at 0.58 km eighth,
    tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json).
    Distances compare in kilometres after their ``distance_unit``
    (``DISTANCE_UNITS_IN_KM``). Equal distances keep the carrier's order,
    and a point whose distance is missing or not a finite number, or whose
    unit is missing or unknown, sorts after every point that has a usable
    distance, so a window without any yields its first point.
    """
    ranked = sorted(
        enumerate(points),
        key=lambda entry: _distance_rank(
            entry[1].get("distance"), entry[1].get("distance_unit")
        )
        + (entry[0],),
    )
    return next((point for _, point in ranked), None)


def _distance_rank(distance: typing.Any, unit: typing.Any) -> typing.Tuple[int, float]:
    kilometres = _distance_in_km(distance, unit)
    return (1, 0.0) if kilometres is None else (0, kilometres)


def _distance_in_km(distance: typing.Any, unit: typing.Any) -> typing.Optional[float]:
    scale = (
        DISTANCE_UNITS_IN_KM.get(unit.strip().lower()) if isinstance(unit, str) else None
    )
    if scale is None:
        return None

    if isinstance(distance, bool) or not isinstance(distance, (int, float, str)):
        return None

    try:
        value = float(distance)
    except ValueError:
        return None

    return value * scale if math.isfinite(value) else None


def _point_id_matches(code: str, point_id: typing.Any) -> bool:
    normalized = str(point_id or "").strip().upper()

    if normalized == code:
        return True

    located = shipment_create.SERVICE_POINT_TERMINAL_ID.fullmatch(normalized)
    return located is not None and located["located"] == code


def service_point_options(point: dict) -> dict:
    """The explicit service point options that book ``point``.

    ``locker`` maps to ``ParcelStation`` and every other location type to
    ``ParcelShop``; the booking builder then applies the per-product id
    semantics to the ``id``, reducing a ``SE-nnnn00`` id to its four-digit
    terminal form for 103.
    """
    address = point.get("address") or {}
    return {
        "dhl_freight_sweden_service_point": point.get("id"),
        "dhl_freight_sweden_service_point_type": (
            provider_units.PartySubType.ParcelStation.value
            if point.get("type") == provider_units.LocationType.locker.value
            else provider_units.PartySubType.ParcelShop.value
        ),
        "dhl_freight_sweden_service_point_name": point.get("name"),
        "dhl_freight_sweden_service_point_street": address.get("street"),
        "dhl_freight_sweden_service_point_city": address.get("city"),
        "dhl_freight_sweden_service_point_postal_code": address.get("postal_code"),
        "dhl_freight_sweden_service_point_country_code": address.get("country_code"),
    }


def service_point_code_not_found_body(
    code: str, points: typing.List[dict]
) -> dict:
    """The in-band error body for a code no window point carries.

    The body follows the locator's own ``status``/``errorMessage``
    convention, so the shared error parser turns it into a ``Message``
    whose code is ``SERVICE_POINT_CODE_NOT_FOUND`` and whose message lists
    the ids and ``servicePointId`` values the window did carry.
    """
    ids = [str(point.get("id")) for point in points if point.get("id")]
    service_point_ids = [
        str(point.get("service_point_id"))
        for point in points
        if point.get("service_point_id")
    ]

    return dict(
        status=SERVICE_POINT_CODE_NOT_FOUND,
        errorMessage=(
            f"No service point within the "
            f"{provider_units.SERVICE_POINT_CODE_WINDOW_SIZE} nearest to the "
            f"recipient matches the service point code {str(code).strip()!r}"
            + lib.identity(f"; window ids: {', '.join(ids)}" if ids else "")
            + lib.identity(
                f"; servicePointIds: {', '.join(service_point_ids)}"
                if service_point_ids
                else ""
            )
        ),
    )


def chosen_service_point(point: dict, booked_id: typing.Optional[str]) -> dict:
    """The ``meta.service_point`` of a booking the auto-select option routed.

    ``id`` is the AccessPoint id the booking sent (the four-digit terminal
    id for 103) and ``lookup_id`` the lookup's own ``id``.
    """
    address = point.get("address") or {}
    return dict(
        id=booked_id,
        lookup_id=point.get("id"),
        name=point.get("name"),
        street=address.get("street"),
        postal_code=address.get("postal_code"),
        city=address.get("city"),
        country_code=address.get("country_code"),
        auto_selected=True,
    )


def service_point_not_found_body(
    address: dict, messages: typing.List[models.Message]
) -> dict:
    """The in-band error body for an auto-select window without a point.

    The message names the searched street, postal code, city, and country,
    and appends the locator's own answer when it gave one; ``details``
    carries the same address under ``references``.
    """
    searched = ", ".join(
        part
        for part in (
            str(address.get("street") or "").strip(),
            " ".join(
                str(address.get(key) or "").strip()
                for key in ("postal_code", "city")
                if str(address.get(key) or "").strip()
            ),
            str(address.get("country_code") or "").strip(),
        )
        if part
    )

    return dict(
        status=SERVICE_POINT_NOT_FOUND,
        details=dict(
            references={
                key: address.get(key)
                for key in ("street", "postal_code", "city", "country_code")
            }
        ),
        errorMessage=(
            f"No service point found near {searched} within the "
            f"{provider_units.SERVICE_POINT_CODE_WINDOW_SIZE} nearest to the "
            "recipient"
            + lib.identity(
                "; locator: "
                + "; ".join(message.message or "" for message in messages)
                if messages
                else ""
            )
        ),
    )


def parse_service_points_response(
    _response: lib.Deserializable[typing.Union[dict, list]],
    settings: provider_utils.Settings,
) -> typing.Tuple[typing.List[dict], typing.List[models.Message]]:
    """Parse a nearest-service-points response into point dicts + Messages.

    The endpoint signals failures in-band: the 200 body carries ``status`` and
    ``errorMessage``, which the shared error parser turns into Messages (an
    ``errorMessage``-free body parses to no Messages). A body that is not a
    JSON object yields no points and, unless it carries known error shapes,
    an internal-error Message. When the request named a service with a
    required service type, points whose ``serviceTypes`` lack it are dropped.
    """
    response = _response.deserialize()
    body = response if isinstance(response, dict) else {}
    required_service_type = REQUIRED_SERVICE_TYPES.get(
        (_response.ctx or {}).get("service") or ""
    )

    points = [
        _normalize_service_point(point)
        for point in body.get("servicePoints") or []
        if isinstance(point, dict)
        and (
            required_service_type is None
            or required_service_type in (point.get("serviceTypes") or [])
        )
    ]
    messages = error.parse_error_response(response, settings) or lib.identity(
        [] if isinstance(response, dict) else [_unexpected_response(settings)]
    )

    return points, messages


def _unexpected_response(settings: provider_utils.Settings) -> models.Message:
    return models.Message(
        carrier_id=settings.carrier_id,
        carrier_name=settings.carrier_name,
        code="SHIPPING_SDK_INTERNAL_ERROR",
        message="Unexpected service point locator response: expected a JSON object",
    )


def _normalize_service_point(point: dict) -> dict:
    """Normalize one ``ServicePointReference`` into the connector dict shape.

    The point carries its location flat (``street``, ``cityName`` and sibling
    address fields, plus ``latitude``/``longitude``); the dict groups them into
    ``address`` and ``coordinates`` so they map one-to-one onto the PUDO
    options. Both identifiers are kept: 109 books the ``id`` (DHL's
    2026-10-13 clarification) and 103 its four-digit terminal form, while the
    unique ``service_point_id`` disambiguates a shared ``id``.
    """
    return provider_utils.to_dict(
        {
            "id": point.get("id"),
            "service_point_id": point.get("servicePointId"),
            "name": point.get("name"),
            "shop_name": point.get("shopName"),
            "type": point.get("locationType"),
            "address": provider_utils.to_dict(
                {
                    "street": point.get("street"),
                    "city": point.get("cityName"),
                    "postal_code": point.get("postalCode"),
                    "country_code": point.get("countryCode"),
                }
            )
            or None,
            "coordinates": provider_utils.to_dict(
                {
                    "latitude": point.get("latitude"),
                    "longitude": point.get("longitude"),
                }
            )
            or None,
            "distance": point.get("distance"),
            "distance_unit": point.get("distanceUnit"),
            "service_types": point.get("serviceTypes"),
        }
    )
