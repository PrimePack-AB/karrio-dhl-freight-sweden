# DHL Freight Sweden service point code resolution at booking

| Field | Value |
|-------|-------|
| Project | karrio-dhl-freight-sweden |
| Version | 1.0 |
| Date | 2026-11-20 |
| Status | Planning |
| Owner | PrimePack AB |
| Type | Enhancement |
| Sibling PRD | [karrio-postnord PRDs/POSTNORD_SERVICE_POINT_CODE_RESOLUTION.md](https://github.com/PrimePack-AB/karrio-postnord) |

## Executive summary

A caller booking a Service Point B2C (103) or Parcel Connect B2C (109) shipment can pass a single new shipment option, `dhl_freight_sweden_service_point_code`, carrying a service point identifier from the lookup API.
The connector implicitly calls `findnearestservicepoints` anchored on the recipient address, matches the code against the returned points, and synthesizes the existing explicit service point options so the booking proceeds exactly as today, with the access point sub type derived from the matched point's location type.
If the code is absent from the nearest window, or a related precondition fails, the booking fails with an in-band error message before anything reaches DHL.

Key decisions, ruled by the product owner on 2026-11-20:

- The resolution is connector-internal and lives in the proxy; no karrio core, server, serializer, or dashboard change.
- The membership window is the ten nearest points, requested with the booked service so the 109 `parcel:pick-up` drop applies, and with the parcel for capacity filtering.
- Both identifier shapes are accepted: the lookup `id` and the `servicePointId`; ambiguous id matches resolve to the first point in the locator's response order.
- The new option conflicts with the explicit service point option family: both present is a hard build-time error.
- Failures surface as synthesized in-band errors through the shared error parser, matching the lookup API's own error convention.

## Open questions and decisions

All design rulings are recorded in the executive summary; one research item is scheduled inside the plan:

| Item | Disposition |
|------|-------------|
| Whether a 103 serviceTypes rule exists | Phase 2 research task: inspect `DHL-FREIGHT-SWEDEN-PRODUCT-MANUAL-v5.26.pdf` §10.14.2.1 (p231); if the manual documents a rule, add a 103 entry to `REQUIRED_SERVICE_TYPES`, otherwise document that 103 lookups return all location types |
| Sandbox probes for code-resolved bookings | Phase 6; lookups are budget-free, each resolved booking consumes budget and is never retried after rejection |
| Upstream unified `options.service_point_code` | Out of scope; karrio core has no unified service point contract (verified against the fork and upstream main on 2026-11-20), so any upstream proposal is a separable capability-contract PR |

Non-goals:

- No dashboard UI work (standing decision 2026-09-11).
- No change to the semantics of the seven explicit `dhl_freight_sweden_service_point*` options.
- No new connection config; the feature is opt-in per shipment through the option itself.
- No opening-hours or recommended-flag surfacing; the locator API returns neither.

## Problem statement

Current state:

- Booking to a chosen service point requires the option family `dhl_freight_sweden_service_point` plus `_type` and the five detail options (`karrio/providers/dhl_freight_sweden/units.py:992-1011`).
- `_service_point_party` refuses an incomplete party with `ServicePointDetailsError` and enforces per-product id semantics: 103 accepts only `SE-nnnn00` or a bare four-digit terminal id, 109 accepts the lookup `id` and refuses `servicePointId`-shaped values with `ServicePointIdError` (`karrio/providers/dhl_freight_sweden/shipment/create.py:1617-1665`).
- The caller must run `find_service_points` out of band and copy the details into options; the README documents this three-step external flow and defers the one-click form ("A one-click booking that chooses the point itself may come later").
- Nothing at booking time re-checks the point against the lookup: the documented sandbox booking with the invented id `777777` was accepted with the same routing code as the real point, because DHL does not registry-validate the access point id.
- A wrong choice misroutes rather than fails; the nearest-window membership check is the only applicability signal available.

Desired state:

- `options.dhl_freight_sweden_service_point_code` alone books to a chosen point for 103 and 109.
- The connector resolves the code through the nearest lookup, validates membership, derives the access point sub type from the matched point's location type, and reuses the existing party construction and guards unchanged.
- A code outside the window, a conflict, or a lookup failure fails the booking with a stable error code and no request to DHL.

## Goals and success criteria

| Goal | Success criterion |
|------|-------------------|
| One-call code booking | A shipment create with only `dhl_freight_sweden_service_point_code` produces the same wire request as the explicit-options form, including the AccessPoint party with the per-product id semantics |
| Applicability validation | A code absent from the ten-nearest window yields a `Message` with error code `SERVICE_POINT_CODE_NOT_FOUND` and no booking request leaves the proxy |
| Sub type derivation | The AccessPoint sub type follows the matched point's location type: locker books `ParcelStation`, everything else books `ParcelShop` |
| Deterministic conflicts | The code option plus any explicit family option yields a build-time error naming both keys |
| Guard reuse | Postal-code territory checks, country consistency, and sub type eligibility run unchanged against the synthesized details |
| Zero core impact | No change outside this repository; the option reaches the connector verbatim through the free-form options dict |
| Regression safety | Full offline suite passes; existing explicit-options and no-point behaviors unchanged |

## Alternatives considered

| Alternative | Pros | Cons | Decision |
|-------------|------|------|----------|
| Karrio core generic pre-booking step | Uniform across carriers | Fork change to upstream core; no unified contract exists to hook into | Rejected |
| Client or SDK two-call orchestration | No connector change | Contradicts the implicit-resolution requirement; every client re-implements matching | Rejected |
| Status quo external driver | Documented, live-verified | Pushes correctness onto callers; no applicability guard; two round trips per booking | Rejected |
| Connector-internal proxy resolution | Reuses the lookup, party builder, and guards; single guard point; `product_matches_check` already established the implicit pre-flight pattern in this proxy | Booking latency grows by one POST when the option is present | Chosen |

## Technical design

### Option

| Aspect | Value |
|--------|-------|
| Name | `dhl_freight_sweden_service_point_code` |
| Enum member | `ShippingOption.dhl_freight_sweden_service_point_code = lib.OptionEnum("servicepointCode", str, meta=dict(category="PUDO"))` in `units.py` |
| Wire | Never sent to DHL; a connector-behavior option that rides the `Serializable` ctx, like `dhl_freight_sweden_product_matches_check` and `dhl_freight_sweden_notification_check` |
| Value | A lookup `id` (for example `SE-982000`, `115191`, `3201`) or a `servicePointId` (for example `8009-115191`); for 103 also the bare four-digit terminal form |

### Resolution flow

```
            options.dhl_freight_sweden_service_point_code
                              │
                              ▼
              ┌───────────────────────────────┐
              │ shipment_request (pure build) │
              │  conflict check vs family     │──error──> ServicePointCodeError
              │  stash resolution spec in ctx │
              └──────────────┬────────────────┘
                             ▼
              ┌───────────────────────────────┐
              │ proxy.create_shipment         │
              │  ctx carries resolution spec? │
              └──────┬───────────────┬────────┘
                no   │               │ yes
                     │               ▼
                     │   ┌────────────────────────────┐
                     │   │ POST findnearestservice-   │
                     │   │ points                     │
                     │   │  address     = recipient   │
                     │   │  maxNumberOfItems = 10     │
                     │   │  service     = booked svc  │
                     │   │  parcel      = first piece │
                     │   └─────────────┬──────────────┘
                     │                 ▼
                     │   ┌────────────────────────────┐
                     │   │ match code: shape decides  │
                     │   │  servicePointId-shape ->   │
                     │   │    service_point_id field  │
                     │   │  otherwise     -> id field │
                     │   │  ambiguity: first in order │
                     │   └──────┬─────────────┬──────┘
                     │      hit │          miss │
                     │          ▼               ▼
                     │  ┌──────────────┐  ┌────────────────────┐
                     │  │ synthesize   │  │ synthesized        │
                     │  │ family opts  │  │ in-band error:     │
                     │  │ subType from │  │ SERVICE_POINT_CODE │
                     │  │ locationType │  │ _NOT_FOUND + ids   │
                     │  │ rebuild pure │  └─────────┬──────────┘
                     │  │ request      │            │
                     │  └──────┬───────┘            │
                     ▼         ▼                    ▼
              ┌─────────────────────────────────────────┐
              │ error parser -> (messages, shipment)    │
              └─────────────────────────────────────────┘
```

### Lookup parameters

| Parameter | Value | Source |
|-----------|-------|--------|
| `address` | Recipient street, number, city, postal code, country (parent-country normalized) | `recipient.address` |
| `maxNumberOfItems` | `10` | Ruling; also the manual's own recommendation ("Always search for ten closest service points") |
| `service` | The booked karrio service name, carried in ctx | Applies the 109 `parcel:pick-up` drop through `REQUIRED_SERVICE_TYPES` at parse time |
| `parcel` | The first parcel, metric-converted | Capacity filtering; effective for PL, documented as not applied for SE |

### Matching

The code's shape selects the comparison field, reusing the existing `SERVICE_POINT_LOCATOR_SERVICE_POINT_ID` pattern (`80\d{2}(-[A-Z]{2})?-\d+`) as the discriminator:

| Caller code shape | Matched field | Notes |
|-------------------|---------------|-------|
| `servicePointId`-shaped (`8009-115191`) | `service_point_id` | Unique; the party id still books the point's `id` per the 2026-10-13 clarification |
| Anything else | `id` | For 103 the code may also be the bare four-digit terminal form, matched against the `SE-nnnn00` id |
| Comparison | Strip and uppercase both sides | Letter-prefixed shapes are case-insensitive |

Non-unique `id` values are documented (the Åland points share `3201`; PL `101` covers several shops): when several points match, the first in response order wins, which is not always ascending distance: the 2026-12-15 SE sandbox window listed SE-982000 at 0.58 km eighth ([booking-2906992967](../tests/dhl_freight_sweden/fixtures/sandbox/booking-2906992967-103-se-se-auto-select.json)).
The ambiguity is carrier-inherent because the booking payload sends the `id` regardless; the resolution takes the first match and names the point in the message trail.

### Synthesis and rebuild

On a hit, the proxy drops the code option and injects the explicit family mapped from the matched point:

| Explicit option | Matched point source |
|-----------------|----------------------|
| `dhl_freight_sweden_service_point` | `id` (the party id source for 109; reduced to the terminal id for 103 by the existing builder) |
| `dhl_freight_sweden_service_point_type` | Derived from `locationType`: `locker` maps to `ParcelStation`, everything else to `ParcelShop` |
| `dhl_freight_sweden_service_point_name` | `name` |
| `dhl_freight_sweden_service_point_street` | `address.street` |
| `dhl_freight_sweden_service_point_city` | `address.city` |
| `dhl_freight_sweden_service_point_postal_code` | `address.postal_code` |
| `dhl_freight_sweden_service_point_country_code` | `address.country_code` |

The proxy then re-invokes `create_shipment_request` on the enriched payload.
Because the builder is pure, the rebuilt request is identical to the explicit-options form, and the existing machinery applies unchanged: the per-product id checks, sub type eligibility tables, `ServicePointDetailsError` completeness, postal-code territory rules, and country consistency.

### Failure taxonomy

| Failure | When | Shape |
|---------|------|-------|
| Conflict with the explicit family | Build time | Error naming `dhl_freight_sweden_service_point_code` and the offending explicit keys, in the `ServicePoint*Error` family pattern; no lookup, no booking |
| Lookup transport failure or in-band `status`/`errorMessage` | Proxy, after the POST | Carrier `Message` through the existing lookup error path |
| Code not in window, or empty result | Proxy, after the POST | Synthesized in-band error body with error code `SERVICE_POINT_CODE_NOT_FOUND`; the message lists candidate ids and `servicePointId`s from the window; parsed to a `Message`, no booking |
| Matched point fails a rebuild guard (for example country ineligibility for the product) | Proxy, at rebuild | The existing guard's own error surfaces; the synthesis introduced no new guard semantics |

The synthesized in-band error matches how the locator API itself reports failures, so the shared error parser handles it without a new pathway.

Points outside the ten-nearest window are reachable through the explicit family options; that is the documented escape hatch for deliberate far-point choices.

## Edge cases and failure modes

| Case | Handling |
|------|----------|
| Code option arrives via rate meta merge rather than caller options | The connector sees the merged dict; the option behaves identically regardless of origin |
| Caller passes a `servicePointId` for 103 | Accepted if it matches a point; the party id still reduces to the four-digit terminal form through the existing builder |
| Multiple points share the matched `id` | First in response (carrier distance) order wins; documented carrier-inherent ambiguity |
| 103 lookup returns every location type | Phase 2 research decides whether a 103 `REQUIRED_SERVICE_TYPES` rule exists; until then 103 membership checks distance only |
| Lookup capacity filter not applied for SE | Documented DHL behavior; not a connector concern |
| Existing callers passing the explicit family | Unchanged path; the code option is simply absent |
| Recipient address lacks street components | The locator accepts partial addresses; the lookup runs with what is present |

## Implementation plan

| Phase | Files | Content | Effort |
|-------|-------|---------|--------|
| 1 | `karrio/providers/dhl_freight_sweden/units.py` | Option enum member riding ctx (connector-behavior pattern); window-size constant | S |
| 2 | Manual research, `DHL-FREIGHT-SWEDEN-PRODUCT-MANUAL-v5.26.pdf` §10.14.2.1 | Decide the 103 `REQUIRED_SERVICE_TYPES` entry; record the finding in `karrio/providers/dhl_freight_sweden/service_points.py` next to the existing constant | S |
| 3 | `karrio/providers/dhl_freight_sweden/shipment/create.py` | Read the option; conflict check against the family; stash `{code, address fields, service, parcel}` in `Serializable.ctx` | M |
| 4 | `karrio/providers/dhl_freight_sweden/service_points.py` | Resolution helper: booking-time nearest query from a recipient address plus code matching by shape | S |
| 5 | `karrio/mappers/dhl_freight_sweden/proxy.py` | In `create_shipment`: detect the ctx spec, run the lookup, on hit synthesize the family options and rebuild through `create_shipment_request`, on miss synthesize the in-band `SERVICE_POINT_CODE_NOT_FOUND` error | M |
| 6 | `tests/dhl_freight_sweden/test_service_point_code.py` | New module per the testing strategy | M |
| 7 | `sandbox_tests/dhl_freight_sweden/` | Extend `test_booking_pudo.py` with implicit-code cases for 103-SE and 109-PL or 109-DK; one booking each, never retried after rejection | S |
| 8 | `README.md`, `docs/concepts/booking-rules.md`, `docs/guides/lookups.md` | Options reference entry, booking rules section, lookup guide update with the implicit path and the doc-to-fixture citation the test suite enforces | S |

No generated files are touched: `mapper.py` and `karrio/schemas/dhl_freight_sweden/*` are untouched by this design.

## Testing strategy

All offline tests use the repo unittest conventions (`tests/dhl_freight_sweden/`, module-level constant fixtures, mocked `lib.request`, `maxDiff = None`).

| Test | Asserts |
|------|---------|
| `test_create_shipment_request_with_code_option` | The serialized request carries the ctx resolution spec and no AccessPoint party yet |
| `test_create_shipment_request_code_conflicts_with_family` | Error naming both keys; `mock.assert_not_called()` |
| `test_create_shipment_resolves_id_code` | Proxy performs the nearest POST with the ruled parameters; the rebuilt booking request equals the explicit-options wire fixture for 109 |
| `test_create_shipment_resolves_service_point_id_code` | A `servicePointId`-shaped code matches the unique field but still books the `id` |
| `test_create_shipment_resolves_103_terminal_code` | Both `SE-nnnn00` and bare four-digit forms match; the party id reduces to the terminal form; sub type derives from location type |
| `test_create_shipment_ambiguous_id_first_wins` | Two points sharing the id resolve to the first in response order |
| `test_create_shipment_code_not_in_window` | Synthesized in-band error parses to `Message` with code `SERVICE_POINT_CODE_NOT_FOUND`; candidates listed; booking not sent |
| `test_create_shipment_lookup_failure` | In-band lookup error surfaces as a carrier `Message`; booking not sent |
| `test_create_shipment_guard_failure_on_synthesized_details` | A matched point violating country eligibility fails through the existing guard |
| Existing suites | `test_access_points.py`, `test_service_points.py`, `test_shipment.py` unchanged and green |

Verification command: `.venv/bin/python -m unittest discover -s tests` from the repo root.

Sandbox verification follows the repo's evidence conventions: each resolved booking lands a committed fixture JSON, lookups are budget-free, and rejected bookings are never retried.

## Risk assessment

| Risk | Impact | Probability | Mitigation |
|------|--------|-------------|------------|
| Membership window rejects a valid far point | Caller friction | Medium | Documented escape hatch through the explicit family options |
| Ambiguous id resolves to the wrong shop | Misroute within same-id cluster | Low | First-in-distance matches the external driver's candidate ranking; `servicePointId` shape available for disambiguation |
| 103 lacks a serviceTypes rule, so membership checks distance only | Weak applicability signal for 103 | Medium | Phase 2 manual research; documented outcome either way |
| Synthesized in-band error confuses the parser | Wrong failure shape | Low | Mirrors the locator's real error body; covered by dedicated tests |
| Extra POST latency on the booking path | Slower one-click | Low | One POST, only when the option is present |

## Migration and rollback

The change is additive: without the new option, every code path behaves exactly as before.
No schema, mapper, settings, or connection-config change is involved.
Rollback is reverting the branch; no data or persisted shipments are affected.
