---
title: "Booking rules"
---

The connector checks these rules before it sends the booking request, and a violation fails with a `SHIPPING_SDK_FIELD_ERROR` whose `details` are keyed by the option or field to fix.
The README's errors reference lists every such error.
Manual references are to [product manual v5.26](../development/index.md#product-manual-citations), written `§x.y pN`.
Customs rules are in the README's exporting section, and destination rules (the EU VAT area, special territories, and excluded postal codes) are in [Destinations](destinations.md).

## Product lanes

A product books only from the shipper's country to the recipient's on a lane its valid countries in the manual allow, comparing territory codes as their parent country; [Products](products.md#lanes) lists the lanes.
Another lane fails with `ProductLaneError`, for example "Product 107 does not ship from CH to SE (product manual v5.26 §5.15 p66)", keyed by `shipper.country_code` when no lane starts in the shipper's country and by `recipient.country_code` otherwise.

## Product matches

Before a booking the connector asks the DHL Product API for the products matching the booking's Consignor and Consignee country and postal code and its piece weights and measurements, taken from the transport instruction it is about to send, so a territory is matched under its parent country.
A Consignee without a country or postal code is matched by the AccessPoint party's address, the delivery address (DP) of a service point booking (§5.12 p56, §5.14 p63).
When neither yields a postal code, or the Consignor lacks one, the booking proceeds in every mode but `off` with a `product_availability_unverified` warning naming the missing code, for example "Product availability was not verified (no consignee or access point postal code for product matches); the booking proceeded without the check".
The `product_matches_check` connection setting decides what happens when the product is not among the matched codes: `enforce`, the default, fails with `ProductNotOfferedError` keyed by `service` and sends no booking, `warn` books and adds a `product_not_offered` warning, and `off` makes no lookup.
The `dhl_freight_sweden_product_matches_check` shipment option takes the same values and, when set, overrides the connection setting for that booking in either direction; it is never sent to DHL, and any other value fails with `OptionValueError` keyed by the option.
The message names the product's code and service name, the lane, and the offered products, with the codes the connector does not implement, such as HDI, listed by code only.
For 109 to GB the sandbox exchange offered HDI, 202, 601, and 233 ([rejection-22005-109-se-gb.json](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22005-109-se-gb.json)), and a refusal of 109 or 112 to GB adds the [separate-agreement](products.md#fr-gb-ch-and-li) explanation.
A lookup that fails, whether with an error answer, an HTTP error, a client key whose DHL application lacks the Product API, or a network error, leaves availability unverified: the booking proceeds in every mode with a `product_availability_unverified` warning that carries DHL's error text.
The check skips 205, 209, 210, 212, SPI, and 107, because no committed product matches answer lists them: 205 was not listed from SE to NO ([rejection-22020-205-se-no.json](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22020-205-se-no.json)), the only SE to SE answer used a parcel-sized piece ([lookup-product-matches-se-se.json](../../tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-se.json)), and no SPI or inbound 107 lookup has been captured.

## Notification guard

The `notification_check` connection setting guards the notification additional service that karrio's `email_notification` and `sms_notification` options and the connector's `dhl_freight_sweden_notification` option set on the transport instruction.
`enforce`, the default, fails with `NotificationNotOfferedError` keyed by `notification` and sends no booking when the product's product matches answer does not list the `notification` service, `warn` drops the flag and books with a `notification_not_offered` warning, and `off` sends the flag verbatim.
The `dhl_freight_sweden_notification_check` shipment option takes the same values and, when set, overrides the connection setting for that booking in either direction; it is never sent to DHL, and any other value fails with `OptionValueError` keyed by the option.
The notification flag itself stays a true or false request for the service.
The message names the product, the lane, and the additional services the answer does list.
The capability is read from the same product matches answer as [product matches](#product-matches), and when both checks are on one lookup serves both guards.
When the product matches check is `off` and the notification check is `warn` or `enforce` with the flag set, the notification guard makes the lookup itself and its answer feeds only the notification guard, so the product guard adds no refusal or warning; with the flag false or unset, or both checks `off`, no lookup is made.
A product that the answer does not list at all leaves the notification unverified: in `warn` and `enforce` the booking keeps the flag and adds a `notification_availability_unverified` warning naming the product and the lane, for example "Notification support was not verified (product 118 is not listed in the product matches answer from SE 11143 to SE 41103); the booking proceeded without the check".
With the product matches check in `warn` that warning follows the `product_not_offered` warning, and in `enforce` the `ProductNotOfferedError` refusal comes first, so no notification warning is added.
When no answer is available, because a party lacks a postal code or the lookup failed, the booking proceeds with a `notification_availability_unverified` warning and the flag unchanged, like a failed product matches lookup.
The guard makes no lookup for the products that product matches skips (205, 209, 210, 212, SPI, and 107), because no committed product matches answer lists them; in `warn` and `enforce` a set flag is sent unchanged with a `notification_availability_unverified` warning, "Notification support was not verified (no product matches answer covers product 210); the booking proceeded without the check", and in `off` with no warning.
An explicit `notification: false` passes through untouched in every mode.
The sandbox SE to SE answer lists `notification` for 102 and 211 only, and neither `notification` nor any delivery monitoring service for 118 ([lookup-product-matches-se-se-additional-services.json](../../tests/dhl_freight_sweden/fixtures/sandbox/lookup-product-matches-se-se-additional-services.json)).
The SMS and e-mail channels belong to the separate `deliveryMonitoring*` services instead, whose `DeliveryMonitoringOptions` the [TransportInstruction 2.10.0 spec](../development/index.md#api-farm-specification-citations) gives an `email` address and an `smsPhoneNumber`; the notification flag itself carries no channel.

## Customer numbers

The Consignor party id carries the DHL customer number, and DHL Freight Sweden books products in two systems that number customers separately.
Of the connector's products, the [IFTMIN shipment instruction v3.7](../development/index.md#iftmin-shipment-instruction-citations) addresses 102, 103, 107, 109, 112, 118, 209, 210, 211, 212, 401, 402, and 502 to the domestic system and 202, 205, 233, SPI, and 601 to the international one (p10), and the manual's "DHL account number format" rows agree.
The same page also lists 501 under the domestic system and 232 and PPI under the international one, products the connector does not implement.

| Products | Account number format | Setting | Manual |
|----------|-----------------------|---------|--------|
| 102, 103, 104, 109, 112, 118, 209, 210, 211, 212, 401, 402, 502 | 6 digits | `account_number` | §5.2 p15, §5.12 p57, §5.13 p60, §5.14 p63, §5.3 p19, §5.16 p69, §5.5 p27, §5.6 p30, §5.7 p35, §5.8 p39, §5.17 p73, §5.18 p77 |
| 107 | none in §5.15 | `account_number` | §5.15 pp65-67 |
| 202, 205, 233, SPI, 601 | up to 35 alphanumeric characters | `international_account_number` | §5.4 p24, §5.9 p43, §5.10 p48, §5.11 p53, §5.19 p83 |

The IFTMIN addresses 104 to a third recipient, DPST, and the connector sends 104 the domestic number that its 6-digit format row asks for.
The IFTMIN also lists a third-party freight payer party for most products, carrying only the account number for the domestic products and all party details for 202, 205, 233, SPI, and 601 (IFTMIN v3.7 pp59-61); the connector sends no freight payer party.
An international product without `international_account_number` fails with `InternationalAccountNumberError` keyed by `international_account_number`.
The TransportInstruction 2.10.0 spec, cited in [API Farm specification citations](../development/index.md#api-farm-specification-citations), caps the party id at 15 characters, below the manual's 35, so an international number longer than 15 characters fails with the same error; a domestic booking ignores the international number.
The IFTMIN allows up to 17 characters for a party id (IFTMIN v3.7 p32), and which limit applies to the international number in the API is an open question for DHL API Farm.
DHL API Farm support said on 2026-10-09 that 202 and 233 take the international customer number.
Sandbox bookings made before that review with the domestic customer number were not rejected on 202 ([booking-2906762121-202-se-dk.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906762121-202-se-dk.json)), 233 ([booking-2906762147-233-se-dk.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906762147-233-se-dk.json)), and 601 ([booking-2906761248-601-se-dk.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761248-601-se-dk.json)).
On 2026-10-13 the sandbox rejected a three-digit Consignor id and a six-character alphanumeric one on 202 with 22014 ([rejection-22014-202-se-dk-consignor-103.json](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22014-202-se-dk-consignor-103.json), [rejection-22014-202-se-dk-consignor-abc123.json](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22014-202-se-dk-consignor-abc123.json)) and accepted a five-digit and a seven-digit id ([booking-2906784463-202-se-dk-consignor-12345.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906784463-202-se-dk-consignor-12345.json), [booking-2906784471-202-se-dk-consignor-1234567.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906784471-202-se-dk-consignor-1234567.json)), so the connector requires digits only and sets no length rule beyond the 15-character cap.
Whether the real international customer number is numeric is open in the DHL API Farm questions.

## Payer codes

`payerCode` carries the product's terms-of-delivery code, validated against the product's "Payer codes" table.

| Product | Valid codes | Default | Manual |
|---------|-------------|---------|--------|
| 102, 210, 211, 212 | 1, 3, 4 | 1 | §5.2 p15, §5.6 p30, §5.7 p35, §5.8 p39 |
| 209 | 1, 3, 4, 8 (manual invoicing, separate agreement needed) | 1 | §5.5 p27 |
| 103, 118, 401 | 1, 4 | 1 | §5.12 p57, §5.16 p69, §5.17 p73 |
| 104 | 3 | 3 | §5.13 p60 |
| 402, 502 | 3, 4 | none | §5.18 p77 |
| 107 | 001 | 001 | §5.15 p66 |
| 109 | 022, 023 (023 only with customs joint declaration) | 022 | §5.14 p63 |
| 112 | 023 | 023 | §5.3 p19 |
| 202, 233, SPI, 601 | export EXW, FCA, CPT, CIP, DAP, DPU, DDP; import EXW, FCA | none | §5.4 p24, §5.10 p48, §5.11 p53, §5.19 p83 |
| 205 | export CPT, CIP, DAP, DPU, DDP; import EXW, FCA | none | §5.9 p43 |

A lane is an import when the recipient is in SE and the shipper is not; the import column applies only to the products that list one.
The code resolves in this order:

```mermaid
flowchart TD
  known{"Product in the table?"} -- no --> fallback["Option, else customs.incoterm, else 1"]
  known -- yes --> option{"dhl_freight_sweden_payer_code set?"}
  option -- yes --> valid["Must be a valid code for the lane"]
  option -- no --> incoterm{"customs.incoterm is a valid code, or the product accepts only Combiterms?"}
  incoterm -- yes --> translate["Use the Incoterm, translated to its Combiterm for 109 and 112"]
  incoterm -- no --> default["Product default; error when the product has none"]
  translate --> valid
  default --> valid
```

The Combiterm translation follows §7.6 p163: CPT, CIP, DAP, and DPU become 022, and DDP becomes 023.

Payer code 023 on 109 additionally requires the `dhl_freight_sweden_customs_joint_declaration` option.
The manual conflicts with itself here: the 109 section requires the joint declaration for 023 (§5.14 p63), while the joint declaration section says such bookings must not be sent for 109 and 112 (§6.8 p98).
The connector follows §5.14, and the question is open with DHL.

For 112 the connector accepts only the manual's 023 (§5.3 p19), so an explicit 022 and the Incoterms CPT, CIP, DAP, and DPU, which translate to 022, fail before the booking request with `PayerCodeError`, and only DDP translates to a valid code.
The sandbox booked 112 with 022 and with 023 and rejected payer code 1, and the Product API catalog lists CPT, 022, DPU, DAP, 023, CIP, and DDP for 112 ([022 booked](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761149-112-se-pl-payer-022.json), [023 booked](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761131-112-se-pl.json), [1 rejected](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22020-112-se-pl-payer-code-1.json), [catalog](../../tests/dhl_freight_sweden/fixtures/sandbox/lookup-products-109-112-payer-codes.json)); where the sandbox or the catalog accepts more than the manual, the connector follows the manual.

## Access points

The `dhl_freight_sweden_service_point` options produce an AccessPoint party only where the manual lists an access-point delivery for the product and the recipient country.

| Product | Country | Sub types | Manual |
|---------|---------|-----------|--------|
| 103 | SE | ParcelShop, ParcelStation | §5.12 p55-56 |
| 109 | AT, BE, BG, CZ, DK, EE, FI, HU, IT, LT, LV, NL, PL, SK | ParcelShop, ParcelStation | Appendix C.3, §10.4.2 p192-194 |
| 109 | DE, ES, FR, GB, HR, NO, PT, RO, SI | ParcelShop | Appendix C.3, §10.4.2 p192-193 |

Every other product and country accepts no AccessPoint party, including 109 to IE and LU and all of 112 (§5.3 p19), for which DHL answers 22015 "AccessPoint Party is not allowed for this product" ([rejection-22015-112-se-pl-access-point.json](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22015-112-se-pl-access-point.json)).
The service point's country, `dhl_freight_sweden_service_point_country_code`, is sent as its parent country for a territory code, so an IM point goes as GB and an AX point as FI, and it is checked after that mapping.
The service point is the delivery address, so its postal code meets the same rules as the recipient's: a territory code needs a postal code of the territory, failing with `TerritoryPostalCodeError`, and the product's excluded regions apply under the parent country, failing with `ExcludedDestinationError`, both keyed by `dhl_freight_sweden_service_point_postal_code`.
For 109 a JE or GY point and a DK point in 3800-3999 are therefore refused, for example "Product 109 does not ship to GB postal codes JE*, GY*, BT* (Jersey, Guernsey, and Northern Ireland); got service point postal code JE2 3AB" (§5.14 p63).
A service point in Åland (FI 22000-22999) applies the Åland customs rules even for a mainland FI recipient, as [Destinations](destinations.md#the-eu-vat-area) describes.
For 103 it must be SE, the product's only valid country, whose delivery address (DP) is the service point (§5.12 p56).
For 109 it must be the recipient's country when the shipper, the recipient, or the service point is outside the EU, because the manual requires the consignee (CN) and the delivery address (DP) in the same country for shipments from or to countries outside the EU (§5.14 p63); among 109's countries that concerns GB and NO.
A mismatch fails with `ServicePointCountryError` keyed by `dhl_freight_sweden_service_point_country_code`, for example "Product 109 from or to a country outside the EU delivers to a service point in the consignee's country; the service point country DK differs from the recipient country GB".
The manual is silent on a service point in another EU country than an EU recipient's, so the connector sends such a 109 booking unchanged, and whether DHL delivers it is an open question for DHL API Farm.

A `dhl_freight_sweden_service_point` value that is a sub type or location type name (`ParcelShop`, `ParcelStation`, `servicepoint`, `locker`, `postoffice`, `postbank`, in any case) is rejected: the option takes the service point id, and the sub type goes in `dhl_freight_sweden_service_point_type`.

Appendix M (§10.14.2.2 p232) states that the AccessPoint `subtype` carries the location type (`servicepoint`, `locker`, `postoffice`), while the transport-instruction booking spec enumerates `ParcelShop` and `ParcelStation`.
The connector sends `ParcelShop` and `ParcelStation`, and which values the sub type takes is an open question for DHL API Farm.
The sandbox booked 109 with `ParcelShop` to PL, RO, NO, and DK and with `ParcelStation` to a HU locker ([booking-2906761123-109-se-pl.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761123-109-se-pl.json), [booking-2906761263-109-se-ro.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761263-109-se-ro.json), [booking-2906761305-109-se-no.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761305-109-se-no.json), [booking-2906761354-109-se-dk.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761354-109-se-dk.json), [booking-2906761289-109-se-hu.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761289-109-se-hu.json)).

For 103 the connector sends only the four-digit terminal id nnnn of a service point id SE-nnnn00, so SE-651400 goes as 6514, because the manual and the IFTMIN shipment instruction use only that four-digit value for 103 (§10.14.2.1 p231, IFTMIN v3.7 p59).
A four-digit terminal id passes unchanged, and any other 103 id fails before the booking request with `ServicePointIdError` keyed by `dhl_freight_sweden_service_point`.
Booking 2906761230 predates this rule and carried the full id SE-982000 ([booking-2906761230-103-se-se.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761230-103-se-se.json)).
Booking 2906771650 used the four-digit terminal id 9820 for the same service point ([booking-2906771650-103-se-se-terminal-id.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906771650-103-se-se-terminal-id.json)).
For 109 the connector sends the ServicePointLocator response's `id` field, because the manual names `id` as the AccessPoint party id (§10.14.2.2 p232) and DHL's 2026-10-13 clarification says the short id is that field.
The sandbox accepted the lookup's id 115191 with the same routing code as the earlier `servicePointId` booking ([booking-2906785361-109-se-dk-lookup-id.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906785361-109-se-dk-lookup-id.json)).
A value shaped like the locator's `servicePointId` (for example 8009-115191 or 8005-PL-4507446) fails before the booking request with `ServicePointIdError` keyed by `dhl_freight_sweden_service_point`; every other value is sent as given, and the id is not unique per point in some countries (Åland's five Posti points share 3201, see [Lookups](../guides/lookups.md#service-points)).
The connector does not check the point's service types.
For 109 the manual allows only shops and stations with service type `parcel:pick-up` (§10.14.2.2 p232).
A service points lookup with `service` `dhl_freight_sweden_parcel_connect_b2c` drops other points (see [Lookups](../guides/lookups.md#service-points)), but booking does not re-check the service types of the id it is given; the sandbox booked 109 to the HU locker 8013-118530, whose lookup entry lists only `parcel:pick-up-unregistered` ([booking-2906761289-109-se-hu.json](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761289-109-se-hu.json)).

The `dhl_freight_sweden_service_point_code` option books to a chosen point without the seven explicit options: the connector calls the nearest lookup anchored on the recipient address, with ten points, the booked service, and the first parcel as the capacity filter, and fills the explicit options from the matched point (see [Lookups](../guides/lookups.md#service-points) for the response fields).
The option is never sent to DHL, and it conflicts with the explicit family: both present fails at build time with `ServicePointCodeError` naming the code option and the offending explicit options, before any lookup or booking call.
The lookup runs inside the booking, so it carries the recipient address exactly as the request states it and asks for the ten nearest points, which the manual recommends (§5.12 p57); a point beyond that window needs the explicit options instead.

The code's shape selects the field it matches: a `servicePointId`-shaped value (for example `8009-591371`, §10.14.2.2 p232) matches the lookup's unique `service_point_id`, and any other value the `id`, where a bare four-digit code also matches the `SE-nnnn00` id whose terminal form it is (§10.14.2.1 p231).
Comparison strips and uppercases both sides.
Ids are not unique per point — Åland's five Posti points share `3201` and PL's `101` covers several shops — so several matches resolve to the first in the locator's response order, which is not always ascending distance ([booking-2906992967](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json)), and the booking payload still carries the `id` as any explicit-options booking would.
The sub type follows the matched point's location type: `locker` books as `ParcelStation`, every other type as `ParcelShop`.

The connector rebuilds the request through the pure builder with the synthesized options, so every rule on this page applies unchanged to a code-resolved booking: the per-product id semantics, the sub type eligibility table, the postal-code territory and exclusion rules, and the country checks.
A failure in any of them surfaces as that rule's own error, with the lookup already spent.
A code no window point carries, or an empty window, fails with no booking request as a `Message` with code `SERVICE_POINT_CODE_NOT_FOUND` whose text lists the ids and `servicePointId` values the window carried; a locator in-band error or a failed lookup surfaces the same way, as the locator's own message.
For 103 the manual documents no serviceTypes rule (§10.14.2.1 p231 lists id, name, street, postalCode, cityName, and featureCodes only), so a 103 code membership checks distance alone.

The `dhl_freight_sweden_service_point_auto_select` option books 103 and 109 to the point with the smallest reported distance in the same lookup when the shipment carries neither a code nor any explicit service point option; a code or an explicit option wins, other products ignore it, and it is off by default and never sent to DHL.
The point is chosen after the 109 `parcel:pick-up` drop, lockers included, because the locator does not always list its window in ascending distance ([booking-2906992967](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json)); distances compare in one scale after each point's `distanceUnit` (`m`, `km`, or `mi`), points at equal distance keep the locator's order, and a point whose distance is missing or not a finite number, or whose unit is missing or unknown, ranks after every point with a usable distance.
The request is rebuilt with its options as for a code, so every rule on this page applies to it; the shipment reports it as `meta.service_point` with `auto_selected` true, `id` the AccessPoint id the booking sent (the four-digit terminal id for 103), and `lookup_id` the lookup's own `id`.
A lookup without a point, including the locator's HTTP 400 no-match answer, fails with no booking request as `SERVICE_POINT_NOT_FOUND` naming the searched street, postal code, city, and country in its text and in `details.references`; a lookup that raises or answers HTTP 5xx fails as `SHIPPING_SDK_INTERNAL_ERROR` whose text is `service point lookup failed: ` followed by an `HTTP <status>:` or urlopen detail, and any other failing locator answer as the locator's own message.

## SENT

Lanes with the shipper or the recipient in PL carry SENT entries under the shipment's `additionalInformation`.
The related-fields tables of 202 (§5.4 p23), 205 (§5.9 p42), 233 (§5.10 p47), SPI (§5.11 p52), and 601 (§5.19 p82) make the question "Is shipment SENT free?" (`SENT_FREE`) mandatory for shipments to or from PL, and the SENT reference and carrier key mandatory when the answer is no; the sections of 109 and 112 do not mention SENT.

| Option | Type | Sent as |
|--------|------|---------|
| `dhl_freight_sweden_sent_ref` | string, at most 20 characters | `SENT_REF` |
| `dhl_freight_sweden_sent_carkey` | string, at most 20 characters | `SENT_CARKEY` |
| `dhl_freight_sweden_sent_free` | boolean | `SENT_FREE` |

| Input | Result | Sandbox evidence |
|-------|--------|------------------|
| both identifiers | `SENT_FREE` `"false"`, then `SENT_REF` and `SENT_CARKEY`, as in the manual's API example (§5.4 p23) | [601 to PL, placeholder identifiers](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769654-601-se-pl-sent-identifiers.json) |
| one identifier without the other | fails | |
| free flag `true` and either identifier | fails as contradictory | |
| free flag `true` | `SENT_FREE` `"true"` | [109 to PL](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761123-109-se-pl.json), [112 to PL](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761131-112-se-pl.json) |
| free flag `false` without identifiers | fails | |
| neither | `SENT_FREE` `"true"`, whatever the weight | [601 to PL](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769647-601-se-pl-default-sent-free.json) |

The sandbox rejected a 109 booking to PL with no SENT entries with 22001 "SENT_REF and SENT_CARKEY are mandatory unless SENT_FREE is true." on 2026-10-05 and booked the same request on 2026-10-08 ([rejection](../../tests/dhl_freight_sweden/fixtures/sandbox/rejection-22001-109-se-pl-without-sent.json), [booking](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769613-109-se-pl-without-sent.json)), and the connector sends `SENT_FREE` `"true"` when no SENT option is given.
Whether 109 and 112 to PL take SENT entries is an open question for DHL API Farm.
The TransportInstruction 2.10.0 spec defines the `AdditionalInformation` schema but does not reference it from the shipment; the sandbox booked it at shipment level.

## EKAER and UIT

Lanes with the shipper or the recipient in HU carry EKAER entries, and lanes with the shipper or the recipient in RO carry UIT entries, under the shipment's `additionalInformation`.
EKAER is the Hungarian electronic road trade and transport control system, governed by decree 13/2020 (XII.23.) PM.
UIT is the transport identification code of the Romanian RO e-Transport system, governed by OUG 41/2022, art. 8^1.
The "Related fields" tables of products 202 (§5.4 p23), 205 (§5.9 p42), 233 (§5.10 p47), SPI (§5.11 p52), and 601 (§5.19 p82) list these entries for shipments to or from HU and RO.

| Option | Type | Sent as |
|--------|------|---------|
| `dhl_freight_sweden_ekaer_free` | boolean | `EKAER_FREE` |
| `dhl_freight_sweden_ekaer_number` | string, at most 20 characters | `EKAER_NUMBER` |
| `dhl_freight_sweden_uit_free` | boolean | `UIT_FREE` |
| `dhl_freight_sweden_uit_number` | string, at most 19 characters, e.g. `1234-5678-9012-3456` | `UIT_NUMBER` |

On 202, 205, 233, SPI, and 601 the options resolve as below, where the total gross weight is the sum of the shipment's parcel weights in kilograms.

| Input | Total gross weight | Result | Sandbox evidence |
|-------|--------------------|--------|------------------|
| free flag `true` | any | `EKAER_FREE` or `UIT_FREE` `"true"` | |
| number | any | the free code `"false"`, then `EKAER_NUMBER` or `UIT_NUMBER` | [601 to HU, placeholder EKAER number](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761339-601-se-hu.json), [601 to RO, placeholder UIT number](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769662-601-se-ro-uit-number.json) |
| free flag `true` and number | any | fails as contradictory | |
| number over its length limit | any | fails | |
| EKAER free flag `false` without a number | any | fails, because the manual marks the EKAER number mandatory for a shipment that is not EKAER free | |
| UIT free flag `false` without a number | any | `UIT_FREE` `"false"` alone, because the manual marks the UIT code conditional, "Code should be provided if possible" (e.g. §5.4 p23) | [601 to RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761347-601-se-ro.json) |
| neither | below 500 kg | `EKAER_FREE` or `UIT_FREE` `"true"`, following the manual's "to/from" wording | 601 to [HU](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769555-601-se-hu-default-ekaer-free.json) and [RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769563-601-se-ro-default-uit-free.json), 202 to [HU](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769969-202-se-hu-default-ekaer-free.json) and [RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769977-202-se-ro-default-uit-free.json), 233 to [HU](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769985-233-se-hu-default-ekaer-free.json) and [RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906769993-233-se-ro-default-uit-free.json) |
| neither | 500 kg or more | fails with `TransportDeclarationError`, asking for `dhl_freight_sweden_ekaer_number` or `dhl_freight_sweden_uit_number`, or an explicit free flag | |

On other products the options are optional and sent when given, and the sandbox accepted 109 and 112 bookings to HU and RO without these entries ([109 to RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761263-109-se-ro.json), [112 to RO](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761271-112-se-ro.json), [109 to HU](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761289-109-se-hu.json), [112 to HU](../../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906761297-112-se-hu.json)).

## Transport declaration defaults

SENT free, EKAER free, and UIT free are legal declarations made on the shipper's or the consignee's behalf, and the connector makes them by default only because they suit typical e-commerce shipments.
The defaults are not customs or tax advice, and the consumer of the connector, the integrator or the shipper, is responsible for every declaration sent, including the defaults, and for the consequences of misconfigured usage.
DHL charges fines and missing-information fees to the booking party.
The sandbox accepted placeholder SENT, EKAER, and UIT identifiers (see the tables above), so it does not show whether DHL checks them; the connector checks only their length and combination.

DHL describes SENT from 17 March 2026 as covering B2B shipments of clothing (CN 61, 62, and 6309) over 10 kg gross per shipment and of footwear (CN 64) over 20 items, declared by the receiver in PL, and states "B2C = no SENT ever" ([DHL Global Forwarding Poland](https://www.dhl.com/pl-en/home/global-forwarding/latest-news-and-webinars/poland_sent_2026.html), [DHL Express Poland](https://dhlexpress.pl/en/sent-2/)).
Those sources do not cover the older SENT goods categories, such as fuels; a shipment of such goods, or a B2B shipment above those thresholds, needs `dhl_freight_sweden_sent_ref` and `dhl_freight_sweden_sent_carkey`, and identifying it is the consumer's responsibility.
The UIT exception covers goods with a value less than 10,000 RON and a weight less than 500 kg ([DHL Denmark](https://www.dhl.com/dk-en/home/about-us/local-news/071024.html)); the connector checks the weight only, not the value.
The EKAER thresholds for risky products, a fiscal-risk product list that is distinct from ADR dangerous goods, are 500 kg and HUF 1,000,000 ([RSM Hungary](https://www.rsm.hu/tax-to-know/ekaer-obligation)); the connector checks the weight only and cannot detect whether goods are risky products.

## Parties

The connector maps each karrio address to a DHL party in the same way, on bookings the shipper as Consignor and the recipient as Consignee, and on pickups the pickup address as Consignor and Pickup party (see [Pickups](../guides/pickups.md)).
The party's `name` is the address's `company_name`, else its `person_name`, and its `contactName` is the `person_name`, else the `company_name`.
The party's `phone` is `phone_number` and its `email` is `email`, both sent as given, except that the phone number policy below can omit the Consignor and Consignee `phone` on bookings.
On bookings the party's `vatEoriSocialSecurityNumber` is the `federal_tax_id`, else the `state_tax_id`; pickups send no tax identifier.

The `phone_number_policy` connection setting takes `always`, the default, `omit_when_email_suffices`, or `omit_unless_required`, and the `dhl_freight_sweden_phone_number_policy` shipment option overrides it for one booking: the shipment option applies first, then the connection setting, then `always`.
Under `omit_when_email_suffices` a booking sends no Consignor `phone` when the shipper's `email` is not blank, unless the product requires the sender phone, as 402 and 502 do (see [Sender phone](#sender-phone)); the Consignor `email` is still sent, and the Consignee `phone` is sent as given.
Under `omit_unless_required` a booking sends no Consignor `phone` unless the product requires the sender phone (402 and 502), whether or not the shipper has an e-mail address, and no Consignee `phone` unless one of the rules below requires it; both parties' `email` is still sent.

| The Consignee `phone` is kept for | Because | Manual |
|-----------------------------------|---------|--------|
| 118, 401, and 601 | the shipment information must carry the receiver phone (see [Recipient phone and e-mail](#recipient-phone-and-e-mail)) | §5.16 p68, §5.17 p72, §5.19 p81 |
| 103 when the recipient's `email` is blank | the consignee is notified by sms or e-mail, so a mobile phone number or an e-mail address must be sent | §5.12 p56 |
| 109 and 112 to SK | the label must print the receiver phone (see [Labels](labels.md#phone-numbers)) | §9.4.2 p170 |
| any product with `notification` true | the notification service requires the consignee or delivery party phone | §6.38 p134 |
| any product with `preAdvice` true | the pre-advice delivery service requires the consignee or delivery party phone | §6.46 p144 |

The notification row covers karrio's `email_notification` and `sms_notification`, which set the same flag; a flag the [notification guard](#notification-guard) later drops in `warn` mode still keeps the phone.
The manual also requires the consignee or delivery party phone for cash on delivery (§6.3 p88), collection at terminal (§6.4 p90), indoor delivery (§6.32 p128), and time slot booking for delivery and for pickup (§6.55 p157, §6.56 p158), additional services the connector does not send today; a connector change that sends one of them must add it to these rules.
Pickups send the pickup address's phone on every party under every value.
The shipment option accepts any of the three values trimmed and in any case, treats null or an empty string as unset, and fails with `OptionValueError` on any other value, while a connection setting naming none of them resolves to `always`, so an unrecognized setting never omits a phone.
[Labels](labels.md#phone-numbers) gives the motivation.

Apart from that policy, the connector drops no party field per product, so a field DHL does not use for a product, such as the receiver phone on a label that may not print it, is still sent; what a label prints is DHL's rendering, compared with the manual in [Labels](labels.md#phone-numbers).

## VAT number/TIN for GR

Products 202 (§5.4 p22), SPI (§5.11 p51), and 601 (§5.19 p81) make a VAT number/TIN mandatory for all parties in the shipment information of shipments to or from Greece (GR).
The connector transmits two parties, the shipper as Consignor and the recipient as Consignee, each with its `federal_tax_id`, else its `state_tax_id`, as `vatEoriSocialSecurityNumber`.
On these products, a shipment with the shipper or the recipient in GR fails when either party has neither identifier, with `details` keyed by `shipper.federal_tax_id` or `recipient.federal_tax_id`.
Other products and lanes send the identifiers when given and do not require them.
No GR booking has been sent to the sandbox.

## Recipient phone and e-mail

Product 118 makes the receiver's mobile phone number mandatory (§5.16 p68), product 401 makes the consignee's phone number mandatory (§5.17 p72), and product 601 makes the consignee's phone number and e-mail address mandatory (§5.19 p81).
Booking 118 or 401 without the recipient's `phone_number`, or 601 without its `phone_number` or `email`, fails before the booking request with `RecipientContactError`, a `SHIPPING_SDK_FIELD_ERROR` whose `details` are keyed by `recipient.phone_number` and `recipient.email`, one entry per missing field, each with code `required`.
A value that is empty or only whitespace counts as missing.
The check is for presence only: the connector does not tell a mobile number from a landline for 118, and it does not check the format of either field.
Other products send the fields when given and do not require them.

## Sender phone

Products 402 and 502 make the sender's phone number mandatory (§5.18 p76).
Booking either without the shipper's `phone_number` fails before the booking request with `ShipperContactError`, a `SHIPPING_SDK_FIELD_ERROR` whose `details` are keyed by `shipper.phone_number` with code `required`.
As for the recipient, a value that is empty or only whitespace counts as missing, and the check is for presence only.
Other products send the shipper's `phone_number` when given and do not require it.

## QR code for 107

Product manual v5.26 offers a QR code for Parcel Return Connect (107), shown by the consumer when handing over the return parcel, through the print API selection `"qrCode": true`, valid for BE, BG, CZ, DE, ES, LU, and PT (§5.15 p65), the countries a 107 return is sent from.
The `dhl_freight_sweden_qr_code` option `true` adds `qrCode` `true` to the print-by-id options of 107 shipments whose shipper is in one of these countries.
On other products or from other countries the option fails with `details` keyed by `dhl_freight_sweden_qr_code`, as access points do where the manual lists none, and `false` or no option requests no QR code.
The Print API 2.10.0 spec defines `qrCode` as a print option, but its `PrintResult` is a list of reports with `name`, `content`, `contentType`, `type`, and `valid`, and it does not say how a QR code report is named, typed, or ordered.
The connector returns the first report as the label and does not surface a QR code document; no 107 booking with `qrCode` has been sent to the sandbox.

## Additional information pass-through

The `dhl_freight_sweden_additional_information` option passes further entries through, as a list of `{"code": ..., "stringValue": ...}` objects (`dateValue` and `numericValue` are also accepted).
Entries follow the SENT, EKAER, and UIT entries.
An entry without a code fails, and so does an entry with a SENT, EKAER, or UIT code on a lane where the typed options of that family apply (PL, HU, or RO respectively); on other lanes these codes pass through.
