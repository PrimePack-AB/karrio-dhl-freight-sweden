# karrio.dhl_freight_sweden
>
> [!WARNING]
> This project is actively in development, expect breaking changes.

This package is a [karrio](https://pypi.org/project/karrio) carrier plugin for DHL Freight Sweden.
It books shipments through the DHL Freight (Sweden) API Farm, which authenticates with a single `client-key` header, and returns each shipment with its printed label.
This guide is for a developer or operator integrating Karrio for a Swedish shipper, and its worked examples follow a B2C e-commerce shop that sends single parcels within Sweden, to the EU, and to Norway and Switzerland.
The reference pages behind this guide are published at <https://primepack-ab.github.io/karrio-dhl-freight-sweden/>.

## What it does and does not do

| Capability | How |
| ------------ | ----- |
| Shipping | `karrio.Shipment.create` books a transport instruction and prints its label by id in one call. |
| Rating | A static rate sheet through karrio's universal rating; no carrier call is made. |
| Address validation | `karrio.Address.validate` over the DHL PostalCodes route lookup. |
| Product matches | A connector-local lookup of the products DHL offers for an address pair. |
| Service points | A connector-local lookup of the service points nearest an address. |
| Pickups | `karrio.Pickup.schedule` books a pickup through the DHL PickupRequest API for the products of §10.14.12 p236; see [Pickups](docs/guides/pickups.md). |

The plugin has these limits.
The API Farm has no tracking endpoint, so karrio advertises no tracking capability; `meta.carrier_tracking_link` is a link to DHL's public tracking web page.
You cannot cancel transports via API or EDI. Cancel in your system and contact DHL Customer Service with your shipment number.
Pickups are created only: the PickupRequest API has no update or cancel endpoint, and a pickup cancelled in the karrio server stays booked at DHL until DHL Customer Service cancels it.
The connector sends customs data inside the booking and nothing else: it uploads no documents and sends no email, and the Print call returns only the label.
Labels are PDF only.
The rate sheet's prices are placeholders at 0.0 that a merchant's own prices replace, and product matches, not the rate sheet, tell which products DHL offers for a lane.
Karrio still works the sheet behind the scenes: its server resolves a rate for the requested service when buying in one call, so the sheet must keep every service the merchant books ([findings](docs/notes/integration/rate-sheet-one-call-purchase-failure-mode.md)).
Karrio's unified rating and shipping calls accept only shippers in Sweden, the account country.

## Install and register

The plugin needs Python 3.11 or later.

```bash
pip install git+https://github.com/PrimePack-AB/karrio-dhl-freight-sweden.git
```

The package registers through the `karrio.plugins` entry point group under the id `dhl_freight_sweden`, so installing it makes the carrier available to every karrio SDK runtime, and uninstalling it removes the carrier.
A Karrio server builds its reference models at boot, so restart the API after installing or upgrading the plugin.
`GET /v1/references` then lists the connection settings under `connection_configs.dhl_freight_sweden`.

## Connect

A connection needs the client key of a DHL Freight Sweden API Farm account and the DHL customer numbers, which the connector sends as the consignor's party id.
DHL books the international products 202, 205, 233, SPI, and 601 in a separate system that numbers customers separately, so they take the international customer number (utrikeskundnummer) from `international_account_number`, and every other product takes the 6-digit domestic customer number from `account_number`.
Booking an international product without `international_account_number`, with one longer than the 15 characters the Transport Instruction API accepts, or with one containing non-digit characters, which the DHL sandbox rejected with 22014 ([103](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22014-202-se-dk-consignor-103.json), [ABC123](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22014-202-se-dk-consignor-abc123.json)), fails with `InternationalAccountNumberError`; rating is unaffected, and [Booking rules](docs/concepts/booking-rules.md#customer-numbers) gives the sources.

```python
import karrio.sdk as karrio

gateway = karrio.gateway["dhl_freight_sweden"].create(
    dict(
        client_key="...",
        account_number="...",
        international_account_number="...",
        test_mode=True,
        config={"address_validation": "warn"},
    )
)
```

The `config` dict holds these settings.

| Setting | Default | Effect |
| --------- | --------- | -------- |
| `label_type` | `PDF` | Only `PDF` is accepted, in any letter case; any other value fails every booking with `LabelTypeError`. |
| `label_page_type` | `Label` | The Print API page layout: `Label`, `Label2xPortraitA4`, `Label3xLandscapeA4`, `LabelCompact`, or `LabelCompact2x2PortraitA4`. |
| `product_matches_check` | `enforce` | `off`, `warn`, or `enforce` the product matches check before every booking, which refuses or warns when DHL does not offer the product for the lane, as [Booking rules](docs/concepts/booking-rules.md#product-matches) describes; the `dhl_freight_sweden_product_matches_check` shipment option overrides it. |
| `address_validation` | `off` | `off`, `warn`, or `enforce` the PostalCodes check for 118 bookings, which needs the PostalCode API on the DHL application, as described under home delivery below. |
| `notification_check` | `enforce` | `off`, `warn`, or `enforce` the notification flag check before every booking, which refuses or drops the notification additional service when the product's matches answer does not list it, as [Booking rules](docs/concepts/booking-rules.md#notification-guard) describes; the `dhl_freight_sweden_notification_check` shipment option overrides it. |
| `phone_number_policy` | `always` | `always` sends both parties' phones on bookings; `omit_when_email_suffices` leaves out the shipper's when the shipper has an e-mail address, except for 402 and 502 (§5.18 p76), and always sends the recipient's; `omit_unless_required` leaves out the shipper's except for 402 and 502, and the recipient's except for 118, 401, and 601 (§5.16 p68, §5.17 p72, §5.19 p81), 103 without a recipient e-mail (§5.12 p56), 109 and 112 to SK (§9.4.2 p170), and bookings with notification (§6.38 p134) or pre-advice (§6.46 p144), as [Booking rules](docs/concepts/booking-rules.md#parties) describes; the `dhl_freight_sweden_phone_number_policy` shipment option overrides it. |
| `server_url` | | Overrides the host that `test_mode` selects. |
| `shipping_services` | all | A list of karrio service codes; karrio returns only rates for these services. |
| `shipping_options` | all | A list of option codes that the Karrio server offers on the connection; neither the connector nor the SDK reads it. |

With `test_mode` true the connector calls `https://test-api.freight-logistics.dhl.com`, and otherwise `https://api.freight-logistics.dhl.com`.

## Your first domestic shipment

This request books a DHL Paket (102) parcel from a shop in Stockholm to a home address in Stockholm.

<!-- quoted from examples/domestic_parcel.py -->
```python
def shipment_request() -> models.ShipmentRequest:
    return models.ShipmentRequest(
        service="dhl_freight_sweden_paket",
        shipper=models.Address(
            company_name="Example Shop AB",
            person_name="Sven Svensson",
            address_line1="Kungsgatan 1",
            city="Stockholm",
            postal_code="11143",
            country_code="SE",
            phone_number="+46 8 123 456",
            email="orders@example.se",
        ),
        recipient=models.Address(
            person_name="Anna Andersson",
            address_line1="Drottninggatan 10",
            city="Stockholm",
            postal_code="11151",
            country_code="SE",
            phone_number="+46 70 123 45 67",
            email="anna.andersson@example.se",
            residential=True,
        ),
        parcels=[
            models.Parcel(
                weight=1.0,
                length=30.0,
                width=20.0,
                height=10.0,
                weight_unit="KG",
                dimension_unit="CM",
            )
        ],
        reference="ORDER-1001",
    )
```

Book it with `details, messages = karrio.Shipment.create(shipment_request()).from_(gateway).parse()`.
`details.tracking_number` is the DHL transport instruction id, `details.docs.label` is the base64 PDF label, and `details.meta["carrier_tracking_link"]` is the public tracking page.
`details.meta["shipment_identifiers"]` repeats the transport instruction id as a one-element list.
`details.meta["tracking_numbers"]` lists one tracking number per parcel, as karrio's carrier integration guide prescribes: a multi-parcel booking carries its piece ids, flattened from the response's `pieces[]` rows in request order when their count equals the parcel count, and any other booking carries the transport instruction id alone.
A two-parcel 102 booking answered one row per parcel in request order, each with a single-element id list ([booking-2906788993-102-se-se-two-parcels.json](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906788993-102-se-se-two-parcels.json)).
`details.meta["product_code"]` is the booked DHL product code.
`python -m examples.domestic_parcel` prints the TransportInstruction body the connector builds for this request without contacting DHL, and the [service-point](examples/service_point_parcel.py) and [Switzerland](examples/export_to_switzerland.py) examples work the same way.
The Karrio server accepts the same fields at `POST /api/v1/shipments`.

### Labels

The connector prints the label right after booking and returns the first printed report.
The `dhl_freight_sweden_label_page_type` option overrides the `label_page_type` setting for one shipment.
The connector sends `phone_number` as given, unless the phone number policy leaves it out, and the manual allows exactly one prefix followed by digits, dashes, and spaces only (Appendix E §10.6 p197).
Products 118 and 401 need the recipient's `phone_number` (§5.16 p68, §5.17 p72) and 601 needs its `phone_number` and `email` (§5.19 p81), and the connector refuses a booking without them with `RecipientContactError`.
Products 402 and 502 need the shipper's `phone_number` (§5.18 p76), and the connector refuses a booking without it with `ShipperContactError`.
Most labels do not print the receiver's phone number, which the manual forbids for 118 and 401 and for 109 and 112 except to SK (§9.4.2 p170); [Labels](docs/concepts/labels.md) has the evidence per product.

### Home delivery with address validation

Hemleverans Paket B2C (118) delivers only to postal codes with home-delivery coverage.
The PostalCodes route's `homeDeliveryParcel` flag answers the question before booking (§10.14.7 p235), the connector's `enforce` pre-flight mirrors the route, and the booking API itself enforces the coverage: 118 to Kiruna 98138, whose route answers `homeDeliveryParcel` false, was rejected with 22036 "The postal code code 98138 is not supported for this product" ([rejection-22036-118-se-kiruna.json](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22036-118-se-kiruna.json)).

```python
details, messages = karrio.Address.validate(
    {
        "address": {"postal_code": "11120", "country_code": "SE"},
        "options": {"service": "dhl_freight_sweden_hemleverans_paket_b2c"},
    }
).from_(gateway).parse()
```

Scoped to 118 through `options.service`, `details.success` reports `homeDeliveryParcel`; unscoped, it reports the route's `bookable` flag, and `details.complete_address` carries DHL's city for the code.
A code DHL refuses returns DHL's error as a message, and the `address_validation` setting described below turns the same codes into a warning or a blocked booking.

| Code | Meaning | `warn` behaviour | `enforce` behaviour |
| ------ | --------- | ------------------ | --------------------- |
| 16009 | the route does not cover the country ([lookup-postal-code-ch-8001-16009.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-ch-8001-16009.json)) | warning, books | `PostalCodeNotServableError`, no booking |
| 16010 | post code not found ([lookup-postal-code-se-99999-16010.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-se-99999-16010.json)) | warning, books | `PostalCodeNotServableError`, no booking |
| 16011 | rural (Landsbygd) post code ([lookup-postal-code-se-84094-16011.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-se-84094-16011.json)) | warning, books | `PostalCodeNotServableError`, no booking |
| 16012 | post code known but not supported ([lookup-postal-code-se-98060-16012.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-se-98060-16012.json)) | warning, books | `PostalCodeNotServableError`, no booking |

DHL API Farm support's 2026-10-09 review of the application lists its APIs one by one as needing more tests before use, so the PostalCode API is enabled per developer application; a client key whose application lacks it cannot verify a location.
`karrio.Address.validate` then returns no details and a `postal_code_api_unavailable` warning, which says the location was not verified rather than that the address is invalid.
The sandbox answers an unknown client key with HTTP 401 ([lookup-postal-code-se-11151-401-unknown-client-key.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-se-11151-401-unknown-client-key.json)); the answer to a valid key without the PostalCode API is not captured, so the connector treats 401 and 403 alike.
Any other failed lookup, such as a timeout, a 5xx answer, a body that is not JSON, or a 4xx error outside 16009 to 16012, returns no details and an `address_validation_unavailable` warning.

The `address_validation` setting runs the same check before a 118 booking to a Swedish recipient, and `off`, the default, makes no lookup.
A refusal, meaning one of the codes in the table or a route with `homeDeliveryParcel` `false`, adds DHL's message as a warning and books under `warn`, and blocks the booking with `PostalCodeNotServableError` under `enforce`.
Missing PostalCode API access, an HTTP 401 or 403 answer, adds a `postal_code_api_unavailable` warning and books under `warn`, and blocks the booking with `PostalCodeApiUnavailableError` under `enforce`, with no booking call ([lookup-postal-code-se-11151-118-enforce-preflight-401.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-postal-code-se-11151-118-enforce-preflight-401.json)).
Any other failed lookup adds an `address_validation_unavailable` warning and books in both modes, so a PostalCodes outage cannot block bookings.
Values are read case-insensitively, a value that names no mode means `off`, and a connection can move from `off` to `warn` to `enforce`.

## Service-point (PUDO) delivery

A service-point booking picks a product that delivers to service points, picks a point near the recipient, and books the shipment to it.
Service Point B2C (103) serves Sweden and Parcel Connect B2C (109) serves the countries in the [access-point table](docs/concepts/booking-rules.md#access-points); Service Point C2B (104) takes no service-point options.

```
  1. gateway.proxy.find_product_matches()   eligible products for the address pair
  2. gateway.proxy.find_service_points()    points near the recipient
  3. karrio.Shipment.create(...)            book to the chosen point
  on a DHL AccessPoint validation error, take the next candidate
```

The two lookups are called on the proxy, because karrio has no unified interface for them, and [Service-point lookups](docs/guides/lookups.md) documents their inputs and outputs and a REST-only variant.

Unless a booking asks for it with the auto-select option below, the connector does not pick the point itself: the rules that narrow which points DHL accepts are specific to DHL Freight Sweden's own API — the 109 lookup keeps only `parcel:pick-up` service points (§10.14.2.2 p232) — and DHL checks no id against its registry at booking, as the accepted booking with the invented access point id 777777 shows ([label-2906788449](tests/dhl_freight_sweden/fixtures/sandbox/label-2906788449-109-se-dk-unregistered-access-point-id.json)), so a wrong choice would misroute rather than fail.
Distance limits and locker fit stay the merchant's to set, booking by code below resolves a caller-chosen code without choosing a point, and booking to the nearest point below lets the connector choose the nearest point when the merchant opts in.

### Find eligible products

```python
from karrio.providers.dhl_freight_sweden import product_matches

request = product_matches.product_matches_request(
    {
        "shipper": {"postal_code": "11143", "country_code": "SE"},
        "recipient": {"postal_code": "00-251", "country_code": "PL"},
        "parcels": [{"weight": 2.5, "length": 40, "width": 30, "height": 15}],
    },
    gateway.settings,
)
products, messages = product_matches.parse_product_matches_response(
    gateway.proxy.find_product_matches(request), gateway.settings
)
```

### Choose a service point

```python
from karrio.providers.dhl_freight_sweden import service_points

request = service_points.service_points_request(
    {
        "address": {"street": "Nowogrodzka 31", "city": "Warszawa",
                    "postal_code": "00-251", "country_code": "PL"},
        "service": "dhl_freight_sweden_parcel_connect_b2c",
        "parcel": {"weight": 2.5, "length": 40, "width": 30, "height": 15},
    },
    gateway.settings,
)
points, messages = service_points.parse_service_points_response(
    gateway.proxy.find_service_points(request), gateway.settings
)
```

The lookup asks for the ten closest points, as the manual says to (§5.12 p57), unless `max_items` sets another number.
With `service` set to `dhl_freight_sweden_parcel_connect_b2c`, the lookup keeps only points whose service types include `parcel:pick-up`, the ones the manual allows for 109 (§10.14.2.2 p232); booking does not re-check this for the id it is given ([booking-2906761289](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761289-109-se-hu.json)).

Filter and rank the candidates in this order, so that the fallback loop works through a fixed list.

1. Keep points with an `id` and all four address fields, because DHL does not check ids or names against its registry at booking ([label-2906788449](tests/dhl_freight_sweden/fixtures/sandbox/label-2906788449-109-se-dk-unregistered-access-point-id.json)), so an incomplete or invented point misroutes rather than fails.
2. Pass the parcel the point must fit as `parcel`, and keep a local margin for lockers.
3. Apply your distance limit with `distance` and `distance_unit`.
4. Keep only the sub types the destination accepts, for example ParcelShop only for 109 to DE.
5. Do not promise opening hours, which the Servicepoint API does not return.

### Book to the point

Map the chosen point to the booking options and add them to an ordinary shipment request, as `examples/service_point_parcel.py` does for 103 to point SE-982000.

<!-- quoted from examples/service_point_parcel.py -->
```python
address = point["address"]
return {
    "dhl_freight_sweden_service_point": point["id"],
    "dhl_freight_sweden_service_point_type": (
        "ParcelStation" if point["type"] == "locker" else "ParcelShop"
    ),
    "dhl_freight_sweden_service_point_name": point["name"],
    "dhl_freight_sweden_service_point_street": address["street"],
    "dhl_freight_sweden_service_point_city": address["city"],
    "dhl_freight_sweden_service_point_postal_code": address["postal_code"],
    "dhl_freight_sweden_service_point_country_code": address["country_code"],
}
```

For 103 the connector sends the point's four-digit terminal id, 9820 for SE-982000, as the product manual requires (§10.14.2.1 p231), and for 109 the lookup's `id` field as the AccessPoint party id, refusing a `servicePointId`-shaped value (§10.14.2.2 p232, [booking-2906785361](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906785361-109-se-dk-lookup-id.json)); [Booking rules](docs/concepts/booking-rules.md#access-points) gives the details.
The recipient address stays on the request beside the AccessPoint party.
When DHL rejects the AccessPoint party, take the next candidate, but only when the response carries no booking id, because booking is not idempotent.

### Book to the point by code

Pass the point's identifier alone as `dhl_freight_sweden_service_point_code` and the connector fills the seven options itself: it calls `findnearestservicepoints` anchored on the recipient address, asks for the ten nearest points, names the booked service so the 109 `parcel:pick-up` drop applies, and sends the first parcel as the capacity filter (§5.12 p57, §10.14.2.2 p232).

```python
options = {"dhl_freight_sweden_service_point_code": "8009-591371"}
```

The code's shape picks the field it is matched against: a `servicePointId`-shaped value such as `8009-591371` matches the lookup's unique `service_point_id`, and anything else the `id`, where a bare four-digit value also matches the `SE-nnnn00` id whose terminal form it is (§10.14.2.1 p231).
Comparison strips and uppercases both sides, and several points sharing one `id` (Åland's `3201`, PL's `101`) resolve to the first in the locator's response order, which is not always ascending distance ([booking-2906992967](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json)); the party still books the point's `id`, so the ambiguity is the same one the explicit options carry.
The access-point sub type follows the matched point's location type, `locker` booking as `ParcelStation` and every other type as `ParcelShop`, and the rebuilt request then passes through the same id checks, eligibility tables, and guards as an explicit-options booking.

The option conflicts with the explicit family: both present fails before any request with `ServicePointCodeError` naming the code option and the offending explicit options.
A code no window point carries fails with no booking request, as a `Message` with code `SERVICE_POINT_CODE_NOT_FOUND` whose text lists the ids and `servicePointId` values the window did carry; a locator error or a failed lookup surfaces the same way, as the locator's own message.
A point beyond the ten nearest is still reachable through the explicit family options above, which is the escape hatch for a deliberate far-point choice.

### Book to the nearest point

Set `dhl_freight_sweden_service_point_auto_select` to true on 103 or 109 and pass no service point, and the connector books the point with the smallest reported distance in the same lookup the code option runs: anchored on the recipient address, ten points, the booked service so the 109 `parcel:pick-up` drop applies, and the first parcel as the capacity filter.

```python
options = {"dhl_freight_sweden_service_point_auto_select": True}
```

The point is chosen among those the locator returns after the 109 drop, lockers included, by the `distance` each point reports; DHL's Servicepoint API states no order, and the sandbox does not always answer in ascending distance.
The 103 window for Drottninggatan 10, 11151 Stockholm listed SE-602300 at 1.11 km first and the nearest point, SE-982000 at 0.58 km, eighth, and auto-select, which then booked the first point, booked SE-602300 as the terminal id 6023 ([booking-2906992967](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json)); the 109 window for Vesterbrogade 10, 1620 København V listed its points by ascending distance and auto-select booked the nearest, 115191 ([booking-2906992975](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992975-109-se-dk-auto-select.json)).
Distances compare in one scale after each point's `distanceUnit` (`m`, `km`, or `mi`, ignoring case; every recorded point reports `km`); points at equal distance keep the locator's order, a point whose distance is missing or not a finite number, or whose unit is missing or unknown, ranks after every point with a usable distance, and a window with none books its first point.
The request is rebuilt with that point's seven options, so the same id checks, eligibility tables, and guards apply, and the shipment's `meta.service_point` reports the point as `{id, lookup_id, name, street, postal_code, city, country_code, auto_selected: true}`, where `id` is the AccessPoint id the booking sent (the four-digit terminal id for 103, 9820 for SE-982000) and `lookup_id` the lookup's own `id`.
A code or any explicit service point option wins over the option, which then does nothing and adds no `meta.service_point`; other products ignore it, it is off by default, and it is never sent to DHL.

A lookup without a point, including the locator's HTTP 400 answer "No matching servicepoint was found", fails with no booking request as a `Message` with code `SERVICE_POINT_NOT_FOUND` naming the searched street, postal code, city, and country, followed by the locator's text when it gave one, and carrying the same address as `details.references` `{street, postal_code, city, country_code}`.
A lookup that raises (a timeout or a connection error) or answers HTTP 5xx fails the same way as `SHIPPING_SDK_INTERNAL_ERROR` whose text starts with `service point lookup failed: ` followed by `HTTP <status>:` or `<urlopen error`, which tells the caller that no booking request was sent; any other failing locator answer surfaces as the locator's own message.

## Choosing a product

Product matches decide what DHL offers on a lane; this catalogue maps karrio service codes to DHL products.

| Karrio service code | DHL code | Product | Lane | Default payer code |
| --------------------- | ---------- | --------- | ------ | -------------------- |
| `dhl_freight_sweden_paket` | 102 | DHL Paket | within SE | 1 |
| `dhl_freight_sweden_service_point_b2c` | 103 | Service Point B2C | within SE | 1 |
| `dhl_freight_sweden_service_point_c2b` | 104 | Service Point C2B | within SE | 3 |
| `dhl_freight_sweden_hemleverans_paket_b2c` | 118 | Hemleverans Paket B2C | within SE | 1 |
| `dhl_freight_sweden_home_delivery_b2c` | 401 | Home Delivery B2C | within SE | 1 |
| `dhl_freight_sweden_home_delivery_c2b`, `..._c2b_502` | 402, 502 | Home Delivery Return C2B | within SE | none |
| `dhl_freight_sweden_special`, `_pall`, `_stycke`, `_parti` | 209, 210, 211, 212 | Special, Pall, Stycke, Parti | within SE | 1 |
| `dhl_freight_sweden_parcel_connect_b2c` | 109 | Parcel Connect B2C | from SE | 022 |
| `dhl_freight_sweden_parcel_connect_plus` | 112 | Parcel Connect Plus | from SE | 023 |
| `dhl_freight_sweden_home_delivery_international_b2c` | 601 | Home Delivery International B2C | to and from SE | none |
| `dhl_freight_sweden_parcel_return_connect_c2b` | 107 | Parcel Return Connect C2B | returns to SE | 001 |
| `dhl_freight_sweden_road_freight_standard`, `_direct`, `_priority` | 202, 205, 233 | Road Freight Standard, Direct, Priority | to and from SE | none |
| `dhl_freight_sweden_standard_pallet_international` | SPI | Standard Pallet International | to and from SE | none |

Rating and booking accept each product only on the lanes the manual's valid countries allow, so none of 109, 112, 107, 202, 205, 233, SPI, and 601 rates or books within SE, and a booking on another lane fails with `ProductLaneError`; [Products](docs/concepts/products.md#lanes) lists the countries.
Each product section of the manual states minimum piece dimensions, for example 15 × 11 × 2 cm for 102 and 112 and 15 × 11 × 3 cm for 601, and the committed sandbox evidence of DHL checking them at booking is one rejection, 205's chargeable-weight minimum ([rejection-22020-205-se-no.json](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22020-205-se-no.json)); [Products](docs/concepts/products.md) lists them all.
Home Delivery B2C (401) takes its door access code through `dhl_freight_sweden_doorstep_access_code`.

### Payer codes and Incoterms

The payer code is DHL's terms-of-delivery code.
The connector takes `dhl_freight_sweden_payer_code` when set, else `customs.incoterm` when it is valid for the product, else the product default.
109 and 112 accept only Combiterms, so an Incoterm is translated for them, CPT, CIP, DAP, and DPU to 022 and DDP to 023 (§7.6 p163).
112 accepts only 023 (§5.3 p19), so of the Incoterms only DDP is valid for it, and an explicit 022 fails with `PayerCodeError`.
A product without a default, such as 601, needs an explicit payer code or a valid Incoterm, and [Booking rules](docs/concepts/booking-rules.md#payer-codes) has every product's valid codes.

## Exporting

Whether a shipment carries customs data depends on the EU VAT area for goods, not on the EU itself.
Åland, the Canary Islands, Ceuta and Melilla, and the other territories in [Destinations](docs/concepts/destinations.md#the-eu-vat-area) lie outside it, and Northern Ireland lies inside it for goods.

### Inside the EU VAT area

Within the area the connector drops customs data and customs services and adds a `customs_omitted_intra_eu` warning, so a shop can send the same customs data on every order.
Three lanes carry a transport declaration: SENT to or from PL, and EKAER and UIT to or from HU and RO on the products that require them.
Without a declaration option the connector declares SENT free, and EKAER or UIT free below 500 kg total gross weight; at or above 500 kg it refuses an undeclared EKAER or UIT shipment.
These defaults suit typical e-commerce and are not customs or tax advice: the integrator or shipper is responsible for every declaration sent, including the defaults, and DHL charges fines and missing-information fees to the booking party.
Products 202, SPI, and 601 to or from GR need a VAT number or TIN for both parties.
[Booking rules](docs/concepts/booking-rules.md) describes the options for each.

### Outside the EU VAT area

A shipment that crosses the EU VAT area border needs customs data, meaning `customs.commodities`, `customs.invoice`, or `customs.invoice_date`, and the connector refuses one without any of them with `CustomsInformationRequiredError`.
The refusal follows the manual, under which customs proceedings are mandatory for shipments delivered outside the European Union or the tax area, Åland (FI 22) included (§7.4 p162).
The sandbox booked a 109 parcel to Åland without customs data before the connector applied this rule ([booking-2906761917-109-se-fi-aland.json](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761917-109-se-fi-aland.json)).
A `documents` shipment without commodities needs at least `customs.invoice`.

The customs document needs an invoice number, `customs.invoice` or else the shipment reference, and its date falls back to the shipping date.
Its amount is `customs.duty.declared_value`, or else the sum of the commodity lines (value times quantity) when every line has a value; otherwise no amount is sent.
Commodity currencies must match `customs.duty.currency` or one another, and the procedure code defaults to 1042 unless `dhl_freight_sweden_customs_procedure_code` sets another.

This part of `examples/export_to_switzerland.py` sends a 601 parcel to Zürich with the options and customs data of sandbox booking 2906762477.

<!-- quoted from examples/export_to_switzerland.py -->
```python
options={
    "dhl_freight_sweden_payer_code": "DAP",
    "dhl_freight_sweden_customs_handling_full_service": True,
},
customs=models.Customs(
    incoterm="DAP",
    invoice="INV-1003",
    invoice_date="2026-10-06",
    content_type="merchandise",
    commercial_invoice=True,
    duty=models.Duty(paid_by="recipient", currency="SEK", declared_value=200),
    commodities=[
        models.Commodity(
            title="Cotton T-shirt",
            description="Cotton T-shirt",
            quantity=1,
            weight=0.5,
            weight_unit="KG",
            value_amount=200,
            value_currency="SEK",
            origin_country="SE",
            hs_code="610910",
        )
    ],
),
```

### Customs services

The manual offers four customs services, and the connector sends none unless an option selects it; each carries a DHL fee, and the manual allows only one per shipment.

| Service | Option | Requires | Manual |
| --------- | -------- | ---------- | -------- |
| Customs handling - Full service | `dhl_freight_sweden_customs_handling_full_service` | nothing further | §6.5 p92 |
| Customs handling - Standard | `dhl_freight_sweden_customs_handling_standard` | `customs.options.eori_number`; valid to NO and Åland only | §6.6 p94 |
| Customs, customers own declaration | `dhl_freight_sweden_customs_own_declaration` | the MRN in `..._own_declaration_id`; a separate agreement | §6.7 p96 |
| Customs, joint declaration | `dhl_freight_sweden_customs_joint_declaration` | the SFID in `..._joint_declaration_id`; a separate agreement; to NO (the manual) or CH (DHL's Product API product matches) | §6.8 p98 |

The manual lists each service as one that cannot be combined with the other three (§6.5 p92, §6.6 p94, §6.7 p96, §6.8 p98), and the connector enforces this before booking: across the EU VAT area border, more than one selected service fails with `CustomsServiceCombinationError` keyed by every selected option.
A selected service's missing identifier fails with `CustomsServiceIdentifierError`, and payer code 023 on 109 requires the joint declaration.
VOEC (VAT on e-commerce, NO) is sent from `customs.options.voec_number` and has not been booked in the sandbox.
The manual lists NO as the joint declaration's valid country (§6.8 p98), and DHL's Product API product matches on account 999999 list `customsJointDeclaration` among the customs services of 601 to NO 0154 ([NO 0154](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-no-0154-customs.json)) and to CH ([CH 8001](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-8001.json), [CH 8001, 20 kg](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-8001-20kg.json), [CH 1201](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-1201.json), [CH 3011](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-3011.json), [CH 6900](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-6900.json)), so the connector allows the service to both.
No booking has sent the service; across the EU VAT area border the connector refuses it before booking to any recipient country other than NO and CH, compared after the territory mapping, with `JointDeclarationDestinationError`.

To or from Åland the connector refuses full service and Standard with `AlandCustomsServiceError`.
The manual lists Åland as valid for both (§6.5 p92, §6.6 p94), and the sandbox rejected both with 24003 ([full service](tests/dhl_freight_sweden/fixtures/sandbox/rejection-24003-112-se-fi-aland.json), [Standard](tests/dhl_freight_sweden/fixtures/sandbox/rejection-24003-112-se-fi-aland-standard.json)); where the sandbox rejects what the manual allows, the connector refuses it before booking.
An Åland shipment therefore sends its customs data without a customs service, which the sandbox booked for 109 as booking 2906762592 ([booking-2906762592-109-se-fi-aland-customs.json](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906762592-109-se-fi-aland-customs.json)); the evidence shows that the sandbox stored the customs data, not how DHL clears it.

### Commercial or proforma invoice

`customs.commercial_invoice` is a field of the Karrio customs model, not a shipping option.
True sends a `CommercialInvoice` document, and false or unset sends a `ProformaInvoice`.
Outside the EU VAT area, content counts as a sale unless `customs.content_type` is `documents`, `gift`, `return_merchandise`, or `sample`, and a sale without `customs.commercial_invoice` true fails with `CommercialInvoiceRequiredError`.
The manual requires a commercial invoice to be sent to DHL for each of the customs services full service, Standard, and customers own declaration (§6.5 p92, §6.6 p94, §6.7 p96), and the connector applies that to every sale outside the EU VAT area.
The sandbox booked 109 to NO with full service and a `ProformaInvoice` ([booking-2906761305-109-se-no.json](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761305-109-se-no.json)); where the sandbox accepts more than the manual, the connector follows the manual.

### Sending the invoice copy to DHL

The manual asks for more than the booking carries.
For 109, 112, 202, and 601 it says that customs documents and invoices must be sent by email to <dhlfreight.int.se@dhl.com> (§5.14 p62, §5.3 p18, §5.4 p22, §5.19 p81), and for 109 it asks for two copies of the customs documents on the outside of the package (§5.14 p62).
Each customs handling service also says that the commercial invoice must be sent to DHL (§6.5 p92, §6.6 p94, §6.7 p96).
DHL has not said whether this still applies to API bookings that carry full customs data, and the connector neither emails nor uploads anything, so the shipper must arrange these steps.

### Norway, Switzerland, and Great Britain

Bookings to NO, CH, and GB carry customs data like any lane outside the EU VAT area, but the products differ: on account 999999 product matches to CH offered HDI, 202, 601, and 233 and none of 109, 112, and 107 ([lookup-product-matches-se-ch-8001.json](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ch-8001.json)), and the manual lists GB for 109 and 112 only under a separate agreement with DHL (§5.3 p18, §5.14 p63).
The sandbox rejected both to GB with 22005 and 22026 ([rejection-22005-112-se-gb.json](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22005-112-se-gb.json), [rejection-22005-109-se-gb.json](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22005-109-se-gb.json)), and the connector adds a `separate_agreement_lane` warning explaining the agreement to such a rejection.
Product matches did not offer 109 or 112 for the GB lane in the same exchanges, so with the default `product_matches_check` setting the connector refuses these bookings with `ProductNotOfferedError` before sending them.
[Products](docs/concepts/products.md) has the bookings, rejections, and lookups for each destination.

## Special territories and excluded postal codes

DHL product matches answered nothing for the territory codes AX, JE, GG, and FO ([AX 22100](tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-ax-22100.json)), so the connector sends a territory under its parent country with the postal code as given.
For AX, IC, EA, FO, and GL the postal code must lie in the territory, for example FI 22000-22999 for AX, or the booking fails with `TerritoryPostalCodeError`.

| Territory | Code | Sent as | Outside the EU VAT area | Excluded from |
| ----------- | ------ | --------- | ------------------------- | --------------- |
| Åland | AX | FI | yes | none |
| Jersey, Guernsey | JE, GG | GB | yes | 109, 112, 202, 601 |
| Isle of Man | IM | GB | yes | none |
| Northern Ireland | XI | GB | no | 109, 112 |
| Faroe Islands, Greenland | FO, GL | DK | yes | 109, 112, 202, 233, 601 |
| Canary Islands | IC | ES | yes | 109, 112, 202, 233, 601 |
| Ceuta, Melilla | EA | ES | yes | 202, 233, 601; postal codes 51080 and 52080 from 109 and 112 |

Each product also excludes the postal codes the manual's "Excluded regions/areas" list, such as Svalbard from 109 and 112 and FR 97100-99999 from 112.
An excluded booking fails with `ExcludedDestinationError` keyed by the party's `postal_code`, and rating leaves the product out.
[Destinations](docs/concepts/destinations.md) has the full tables, the postal-code normalisation, and the evidence.

## Options reference

| Option | Type | Purpose |
| -------- | ------ | --------- |
| `dhl_freight_sweden_payer_code` | string | The terms-of-delivery code, see payer codes above |
| `dhl_freight_sweden_service_point`, `..._type`, `..._name`, `..._street`, `..._city`, `..._postal_code`, `..._country_code` | string | The AccessPoint party, see service-point delivery |
| `dhl_freight_sweden_service_point_code` | string | A lookup identifier the connector resolves against the ten nearest points, filling the service point options from the match; conflicts with them; never sent to DHL |
| `dhl_freight_sweden_service_point_auto_select` | boolean | On 103 and 109 without a code or explicit point, book the first of the ten nearest points and report it as `meta.service_point`; never sent to DHL |
| `dhl_freight_sweden_customs_handling_full_service`, `..._standard` | boolean | Customs services, see customs services |
| `dhl_freight_sweden_customs_own_declaration`, `..._joint_declaration` | boolean | Customs services, with the identifier in `..._id` |
| `dhl_freight_sweden_customs_procedure_code` | string, 4 characters | The commodity procedure code, 1042 by default |
| `dhl_freight_sweden_sent_free`, `..._sent_ref`, `..._sent_carkey` | boolean, string | SENT for PL, declared free when none is given |
| `dhl_freight_sweden_ekaer_free`, `..._ekaer_number`, `..._uit_free`, `..._uit_number` | boolean, string | EKAER for HU and UIT for RO, declared free below 500 kg when none is given and required at or above |
| `dhl_freight_sweden_additional_information` | list | Further `additionalInformation` entries |
| `dhl_freight_sweden_qr_code` | boolean | A print QR code for 107 returns from BE, BG, CZ, DE, ES, LU, and PT |
| `dhl_freight_sweden_label_page_type` | string | The page layout for one shipment |
| `dhl_freight_sweden_doorstep_access_code` | integer | The door access code for 401 |
| `dhl_freight_sweden_pickup_instruction`, `..._delivery_instruction` | string, 140 characters | Driver instructions; karrio's `shipper_instructions` and `recipient_instructions` map to them |
| `dhl_freight_sweden_notification`, `..._pre_advice`, `..._tail_lift_unloading` | boolean | DHL additional services; karrio's `email_notification` and `sms_notification` map to the first |
| `dhl_freight_sweden_product_matches_check`, `dhl_freight_sweden_notification_check` | string | `off`, `warn`, or `enforce` the product matches check or the notification guard for one shipment, overriding the connection setting of the same name; never sent to DHL |
| `dhl_freight_sweden_phone_number_policy` | string | `always`, `omit_when_email_suffices`, or `omit_unless_required` for the party phones on one booking, overriding the `phone_number_policy` connection setting; never sent to DHL |
| `dhl_freight_sweden_insurance` | number | Insurance value in the `currency` option; karrio's `insurance` maps to it |
| `shipment_date` | date | The shipping date, also the invoice date fallback |

A boolean option accepts true, `"true"`, `"1"`, 1, or `"yes"` and false, `"false"`, `"0"`, 0, or `"no"` (strings in any case), treats null or an empty string as unset, and fails with `OptionValueError` on any other value.
A check option accepts `off`, `warn`, or `enforce` in any case, treats null or an empty string as unset, and fails with `OptionValueError` on any other value.
The phone number policy option does the same with `always`, `omit_when_email_suffices`, and `omit_unless_required`.
`customs.options` takes `eori_number` for Standard and `voec_number` for VOEC.
No additional service other than the customs services has been sent to the sandbox ([findings](docs/notes/sandbox/sandbox-findings.md#coverage)).

## Errors reference

The connector checks these rules before it sends a booking, and each fails with a `SHIPPING_SDK_FIELD_ERROR` whose `details` name the field to fix.

| Error | Raised when | `details` key |
| ------- | ------------- | --------------- |
| `LabelTypeError` | a label type other than PDF | `label_type` or `config.label_type` |
| `OptionValueError` | a boolean option that spells neither true nor false, or a check option that names neither off, warn, nor enforce | each such option |
| `CustomsInformationRequiredError` | no customs data across the EU VAT area border, including a service point outside the area | `customs` |
| `CommercialInvoiceRequiredError` | a sale without `customs.commercial_invoice` | `customs.commercial_invoice` |
| `CustomsInvoiceNumberError` | neither `customs.invoice` nor a reference | `customs.invoice` |
| `DeclarationCurrencyError` | commodity currencies that conflict | `customs.commodities.value_currency` |
| `CustomsServiceCombinationError` | more than one customs service across the EU VAT area border | each selected option |
| `CustomsServiceIdentifierError` | a customs service without its EORI, MRN, or SFID | the missing field |
| `AlandCustomsServiceError` | full service or Standard to or from Åland, including a service point in Åland | the option |
| `JointDeclarationDestinationError` | the joint declaration across the EU VAT area border to a recipient country other than NO or CH | `dhl_freight_sweden_customs_joint_declaration` |
| `PayerCodeError` | no valid payer code, or 023 on 109 without the joint declaration | the option, `customs.incoterm`, or `dhl_freight_sweden_customs_joint_declaration` |
| `ServicePointDetailsError` | an incomplete AccessPoint party | the missing service-point option |
| `ServicePointCodeError` | the service point code option together with any explicit `dhl_freight_sweden_service_point*` option | the code option and the explicit options |
| `ServicePointEligibilityError` | a sub type or product without that access point, or a type name as id | the service-point option |
| `ServicePointCountryError` | a 103 service point outside SE, or a 109 service point outside the recipient's country on a lane from or to a country outside the EU | `dhl_freight_sweden_service_point_country_code` |
| `ServicePointIdError` | a 103 id that is neither SE-nnnn00 nor a four-digit terminal id, or a 109 id shaped like the lookup's `servicePointId` instead of its `id` | the service-point option |
| `ExcludedDestinationError` | an excluded postal code | `shipper.postal_code`, `recipient.postal_code`, or `dhl_freight_sweden_service_point_postal_code` |
| `TerritoryPostalCodeError` | a territory code AX, IC, EA, FO, or GL with a missing postal code or one outside the territory | `shipper.postal_code`, `recipient.postal_code`, or `dhl_freight_sweden_service_point_postal_code` |
| `ProductLaneError` | a lane outside the product's valid countries in the manual | `shipper.country_code` or `recipient.country_code` |
| `InternationalAccountNumberError` | 202, 205, 233, SPI, or 601 without `international_account_number`, or with one longer than 15 characters | `international_account_number` |
| `SentInformationError`, `TransportDeclarationError` | a missing or contradictory SENT, EKAER, or UIT declaration, including an undeclared EKAER or UIT shipment at or above 500 kg | the option |
| `PartyTaxIdError` | 202, SPI, or 601 to or from GR without both VAT numbers or TINs | `shipper.federal_tax_id` or `recipient.federal_tax_id` |
| `QrCodeEligibilityError` | a QR code outside 107 from the listed countries | `dhl_freight_sweden_qr_code` |
| `AdditionalInformationError` | an entry without a code, or a SENT, EKAER, or UIT code where its option applies | `dhl_freight_sweden_additional_information` |
| `ProductNotOfferedError` | `enforce` product matches that do not list the product for the booking's postal codes and pieces | `service` |
| `NotificationNotOfferedError` | `enforce` notification guard when the product's matches answer lists no `notification` service | `notification` |
| `PostalCodeNotServableError` | `enforce` validation of an unservable 118 postal code | `recipient.postal_code` |
| `PostalCodeApiUnavailableError` | `enforce` validation with a client key whose DHL application lacks the PostalCode API | `recipient.postal_code` |
| `ProductMatchPartiesError`, `UnexpectedPayloadKeysError` | a lookup without both parties, or with an unknown key | the party or key |
| `ServicePointServiceError` | a service points lookup whose `service` is not a DHL Freight service name | `service` |

DHL's own validation errors seen in the sandbox are these.

| Code | Meaning | Evidence |
| ------ | --------- | ---------- |
| 22001 | a mandatory field is missing, such as the AccessPoint name and address or the SENT identifiers | [103](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22001-103-se-access-point-id-only.json), [109 PL](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22001-109-se-pl-without-sent.json) on 2026-10-05, [accepted](tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769613-109-se-pl-without-sent.json) on 2026-10-08 |
| 22005, 22026 | no valid product for the countries | [112 GB](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22005-112-se-gb.json) |
| 22006 | no linehaul for the AccessPoint postal code | [103](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22001-103-se-access-point-id-only.json) |
| 22015 | an AccessPoint party on a product without one | [112 PL](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22015-112-se-pl-access-point.json) |
| 22020 | an invalid payer code, or a chargeable weight under the product minimum | [112 PL](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22020-112-se-pl-payer-code-1.json), [205 NO](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22020-205-se-no.json) |
| 22036 | a postal code without the product's home-delivery coverage | [118 Kiruna 98138](tests/dhl_freight_sweden/fixtures/sandbox/rejection-22036-118-se-kiruna.json) |
| 24003 | a customs service not available for the lane | [112 Åland](tests/dhl_freight_sweden/fixtures/sandbox/rejection-24003-112-se-fi-aland.json) |

## Operational notes

The lookups are live carrier calls, so cache them per address pair when volume justifies it.
Product eligibility is decided by DHL, while the static rate sheet can drift, so query product matches before offering a service; the booking itself repeats the check unless `product_matches_check` is `off`.
A booking that DHL accepted stays booked, so never retry a request that returned a booking id.
Duplicating a shipment in the Karrio dashboard is reported to copy hidden service-point and SENT options that can make a changed service fail; the [working note](docs/notes/ux/duplicate-shipment-carries-connector-options.md) records the report, which is unverified and has no fix yet.
A driver that cannot import the connector can call the lookups over REST and book through the Karrio REST API, as [Service-point lookups](docs/guides/lookups.md#lookups-and-booking-over-rest) describes.

## Optional: nordic_conventions advisories

The separate [nordic_conventions](https://github.com/PrimePack-AB/karrio-advisor-nordic-conventions) plugin adds non-blocking advisories, warnings only, to DHL Freight Sweden and PostNord shipments that leave the EU VAT area.
It needs the shipment advisors hook, which only the karrio fork branch `feat-shipment-advisors` provides; with released karrio it loads but registers no advisors.
Its advice for Åland and its handling of territory codes are known gaps.
Its territory tables match this connector's, and a test in that repository checks the parity.

## Further documentation

The rules cite the DHL Freight (Sweden) product manual as `§x.y pN`, and [Product manual citations](docs/development/index.md#product-manual-citations) names the cited version, its sha256, and where DHL lists the current manual.
[Booking rules](docs/concepts/booking-rules.md), [Destinations](docs/concepts/destinations.md), [Products](docs/concepts/products.md), and [Labels](docs/concepts/labels.md) explain each rule with its citation and evidence, [Service-point lookups](docs/guides/lookups.md) documents the lookups, and [Pickups](docs/guides/pickups.md) documents pickup scheduling.
Every sandbox claim cites a redacted evidence file in [tests/dhl_freight_sweden/fixtures/sandbox/](tests/dhl_freight_sweden/fixtures/sandbox/), and the [sandbox findings](docs/notes/sandbox/sandbox-findings.md) record every booking, rejection, and deviation from the manual.
[Development](docs/development/index.md) covers setup and tests, [Running the sandbox suite](docs/guides/sandbox-runs.md) runs the opt-in suite that books against the DHL sandbox, and [Sandbox suite and evidence](docs/development/traceability/sandbox-suite.md) describes its segments and the evidence it produces.

## Licence

Copyright (c) 2026 PrimePack AB.
This Karrio Connector Plugin is distributed under the GNU Lesser General Public License v3.0; see [LICENSE](LICENSE).

## Trademarks and affiliation

PrimePack AB is not affiliated with, endorsed by, or sponsored by DHL or any of its subsidiaries, including DHL Freight Sweden.
PrimePack AB does not own karrio and is not affiliated with Karrio Inc.
DHL and karrio are names or trademarks of their respective owners and are used only to identify the carrier and the SDK this plugin works with.
The DHL Freight Sweden API specifications are not included in this repository; see [the development guide](docs/development/index.md#api-farm-specification-citations) for where to obtain them.
