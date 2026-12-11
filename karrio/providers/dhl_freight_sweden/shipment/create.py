"""Karrio DHL Freight shipment API implementation."""

import karrio.schemas.dhl_freight_sweden.transport_instruction_request as dhl_freight_sweden_req
import karrio.schemas.dhl_freight_sweden.transport_instruction_response as dhl_freight_sweden_res
import karrio.schemas.dhl_freight_sweden.print_request as dhl_freight_sweden_print
import karrio.schemas.dhl_freight_sweden.print_response as dhl_freight_sweden_report

import base64
import datetime
import re
import typing
import karrio.lib as lib
import karrio.core.models as models
import karrio.core.units as units
import karrio.core.errors as errors
import karrio.providers.dhl_freight_sweden.error as error
import karrio.providers.dhl_freight_sweden.utils as provider_utils
import karrio.providers.dhl_freight_sweden.units as provider_units


class OptionValueError(errors.ShippingSDKDetailedError):
    """Raised when a bool-typed option spells neither true, false, nor unset,
    a check-mode option names neither off, warn, enforce, nor unset, or the
    phone number policy option names neither always,
    omit_when_email_suffices, omit_unless_required, nor unset."""

    code = "SHIPPING_SDK_FIELD_ERROR"


def _check_flag_options(payload: models.ShipmentRequest) -> None:
    invalid = provider_units.invalid_flags(payload.options or {})

    if not any(invalid):
        return

    raise OptionValueError(
        f"Options {', '.join(invalid)} must be true or false "
        "(true, 1, yes or false, 0, no)",
        details={
            option: dict(
                code="invalid",
                message=f"expected true or false, got {value!r}",
            )
            for option, value in invalid.items()
        },
    )


def _check_mode_options(payload: models.ShipmentRequest) -> None:
    invalid = provider_units.invalid_check_modes(payload.options or {})

    if not any(invalid):
        return

    raise OptionValueError(
        f"Options {', '.join(invalid)} must be off, warn, or enforce",
        details={
            option: dict(
                code="invalid",
                message=f"expected off, warn, or enforce, got {value!r}",
            )
            for option, value in invalid.items()
        },
    )


def _check_phone_number_policy_option(payload: models.ShipmentRequest) -> None:
    invalid = provider_units.invalid_phone_number_policy(payload.options or {})

    if not any(invalid):
        return

    raise OptionValueError(
        f"Options {', '.join(invalid)} must be always, omit_when_email_suffices, "
        "or omit_unless_required",
        details={
            option: dict(
                code="invalid",
                message=(
                    "expected always, omit_when_email_suffices, "
                    f"or omit_unless_required, got {value!r}"
                ),
            )
            for option, value in invalid.items()
        },
    )


def _check_service_point_code_conflict(options) -> None:
    code = options.dhl_freight_sweden_service_point_code.state

    if not code or not str(code).strip():
        return

    explicit = sorted(
        name
        for name in provider_units.SERVICE_POINT_FAMILY_OPTIONS
        if getattr(options, name).state
    )

    if not any(explicit):
        return

    raise ServicePointCodeError(
        f"Options {provider_units.SERVICE_POINT_CODE_OPTION} and "
        f"{', '.join(explicit)} cannot be combined; pass the code alone and "
        "the connector fills the service point options from the nearest lookup",
        details={
            name: dict(
                code="conflict",
                message=(
                    "the service point code replaces the explicit "
                    "service point options"
                ),
            )
            for name in (provider_units.SERVICE_POINT_CODE_OPTION, *explicit)
        },
    )


class DeclarationCurrencyError(errors.ShippingSDKDetailedError):
    """Raised when commodity value currencies conflict with the declaration."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class CustomsServiceIdentifierError(errors.ShippingSDKDetailedError):
    """Raised when a selected customs service lacks its required identifier."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class CustomsServiceCombinationError(errors.ShippingSDKDetailedError):
    """Raised when more than one customs service is selected for a shipment."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class CustomsInvoiceNumberError(errors.ShippingSDKDetailedError):
    """Raised when a customs document has neither invoice number nor reference."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ServicePointDetailsError(errors.ShippingSDKDetailedError):
    """Raised when an access point party is missing service point details."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ServicePointIdError(errors.ShippingSDKDetailedError):
    """Raised when a service point id has the wrong shape for the product."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ServicePointCodeError(errors.ShippingSDKDetailedError):
    """Raised when the service point code option is combined with an explicit service point option."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ServicePointEligibilityError(errors.ShippingSDKDetailedError):
    """Raised when the product or destination accepts no such access point."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ServicePointCountryError(errors.ShippingSDKDetailedError):
    """Raised when the access point lies in a country the product does not deliver to."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class AdditionalInformationError(errors.ShippingSDKDetailedError):
    """Raised when a pass-through additionalInformation entry is invalid."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class PayerCodeError(errors.ShippingSDKDetailedError):
    """Raised when no payer code valid for the product can be resolved."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class SentInformationError(errors.ShippingSDKDetailedError):
    """Raised when the SENT options for a lane to or from PL are inconsistent."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class TransportDeclarationError(errors.ShippingSDKDetailedError):
    """Raised when the EKAER (HU) or UIT (RO) options are missing or inconsistent."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class TerritoryPostalCodeError(errors.ShippingSDKDetailedError):
    """Raised when a territory country code carries a postal code outside the territory."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ProductLaneError(errors.ShippingSDKDetailedError):
    """Raised when the product does not ship from the shipper's to the recipient's country."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ExcludedDestinationError(errors.ShippingSDKDetailedError):
    """Raised when the product excludes the shipper or recipient postal code."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class AlandCustomsServiceError(errors.ShippingSDKDetailedError):
    """Raised when a customs handling service is requested to or from Åland."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class QrCodeEligibilityError(errors.ShippingSDKDetailedError):
    """Raised when the product or origin country offers no print API QR code."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class PartyTaxIdError(errors.ShippingSDKDetailedError):
    """Raised when a party lacks the VAT number/TIN its product and lane require."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class RecipientContactError(errors.ShippingSDKDetailedError):
    """Raised when the recipient lacks the phone number or e-mail address its product requires."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class ShipperContactError(errors.ShippingSDKDetailedError):
    """Raised when the shipper lacks the phone number its product requires."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class JointDeclarationDestinationError(errors.ShippingSDKDetailedError):
    """Raised when the customs joint declaration is requested to a recipient country other than NO or CH."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class CommercialInvoiceRequiredError(errors.ShippingSDKDetailedError):
    """Raised before booking when an export of goods for sale lacks a commercial invoice."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class LabelTypeError(errors.ShippingSDKDetailedError):
    """Raised when the requested label type is not a format the Print API returns."""

    code = "SHIPPING_SDK_FIELD_ERROR"


class CustomsInformationRequiredError(errors.ShippingSDKDetailedError):
    """Raised before booking when a lane leaving the EU VAT area carries no customs data."""

    code = "SHIPPING_SDK_FIELD_ERROR"


def parse_shipment_response(
    _response: lib.Deserializable[typing.List[dict]],
    settings: provider_utils.Settings,
) -> typing.Tuple[models.ShipmentDetails, typing.List[models.Message]]:
    # The proxy appends address-validation warning messages as optional
    # trailing elements after the booking and print bodies.
    booking, printed, *warnings = _response.deserialize()
    customs_omitted = (_response.ctx or {}).get("customs_omitted")
    messages = [
        *error.parse_error_response([booking, printed], settings),
        *(lib.to_object(models.Message, warning) for warning in warnings),
        *lib.identity(
            [_customs_omitted_message(customs_omitted, settings)]
            if customs_omitted
            else []
        ),
    ]
    messages += _separate_agreement_messages(
        (_response.ctx or {}).get("separate_agreement"), messages, settings
    )

    instruction = (booking or {}).get("transportInstruction") or {}
    tracking_number = instruction.get("id")
    details = lib.identity(
        _extract_details(
            instruction,
            printed,
            tracking_number,
            settings,
            (_response.ctx or {}).get("service_point"),
        )
        if tracking_number
        else None
    )

    return details, messages


def separate_agreement_lane(request: dict) -> typing.Optional[dict]:
    """The product and country of a booking that needs a separate agreement with DHL.

    ``request`` is the serialized TransportInstruction, whose territory
    country codes are already sent as their parent country; the Consignee
    and AccessPoint parties are checked.
    """
    product = str(request.get("productCode") or "")
    countries = provider_units.SEPARATE_AGREEMENT_COUNTRIES.get(product, frozenset())
    country = next(
        (
            code
            for party in request.get("parties") or []
            if party.get("type") in ("Consignee", "AccessPoint")
            for code in [str((party.get("address") or {}).get("countryCode") or "").upper()]
            if code in countries
        ),
        None,
    )
    return dict(product=product, country=country) if country else None


def _separate_agreement_messages(
    lane: typing.Optional[dict],
    messages: typing.List[models.Message],
    settings: provider_utils.Settings,
) -> typing.List[models.Message]:
    rejected = any(
        message.code in provider_units.SEPARATE_AGREEMENT_REJECTION_CODES
        for message in messages
    )
    return lib.identity(
        [
            models.Message(
                carrier_name=settings.carrier_name,
                carrier_id=settings.carrier_id,
                code=provider_units.SEPARATE_AGREEMENT_LANE,
                level="warning",
                message=provider_units.separate_agreement_message(
                    lane["product"], lane["country"], bool(settings.test_mode)
                ),
                details=lane,
            )
        ]
        if lane and rejected
        else []
    )


def _customs_omitted_message(
    countries: dict,
    settings: provider_utils.Settings,
) -> models.Message:
    dropped_services = countries.get("dropped_services") or []

    return models.Message(
        carrier_name=settings.carrier_name,
        carrier_id=settings.carrier_id,
        code=provider_units.CUSTOMS_OMITTED_INTRA_EU,
        level="warning",
        message=(
            "Customs data was not sent: the shipment from "
            f"{countries['shipper_country_code']} to "
            f"{countries['recipient_country_code']} stays within the EU VAT area"
            + lib.identity(
                f"; dropped customs services: {', '.join(dropped_services)}"
                if any(dropped_services)
                else ""
            )
        ),
        details=countries,
    )


def _extract_details(
    instruction_data: dict,
    printed: typing.Optional[dict],
    tracking_number: str,
    settings: provider_utils.Settings,
    service_point: typing.Optional[dict] = None,
) -> models.ShipmentDetails:
    instruction = lib.to_object(
        dhl_freight_sweden_res.TransportInstructionType, instruction_data
    )
    product_code = instruction.productCode if instruction else None
    result = lib.to_object(dhl_freight_sweden_report.PrintResponseType, printed)
    report = next(iter(result.reports or []), None) if result else None

    return models.ShipmentDetails(
        carrier_id=settings.carrier_id,
        carrier_name=settings.carrier_name,
        tracking_number=tracking_number,
        shipment_identifier=tracking_number,
        label_type=_label_type(report, settings),
        docs=models.Documents(label=getattr(report, "content", None) or ""),
        meta=dict(
            tracking_numbers=_tracking_numbers(instruction, tracking_number),
            shipment_identifiers=[tracking_number],
            carrier_tracking_link=settings.tracking_url.format(tracking_number),
            product_code=str(product_code) if product_code is not None else None,
            **lib.identity(dict(service_point=service_point) if service_point else {}),
        ),
    )


def _tracking_numbers(
    instruction: typing.Optional[dhl_freight_sweden_res.TransportInstructionType],
    tracking_number: str,
) -> typing.List[str]:
    """Tracking numbers for the booked parcels, in parcel order.

    The karrio server writes ``tracking_numbers[i]`` into parcel ``i``'s
    ``reference_number``, so a multi-parcel booking lists its piece ids
    positionally: booking 2906788993 answered one ``pieces[]`` row per
    parcel in request order, each with a single-element id list
    (tests/dhl_freight_sweden/fixtures/sandbox/
    booking-2906788993-102-se-se-two-parcels.json). A row may stand for
    several identical parcels, so the flattened ids are used only when
    their count equals the response's parcel count, and every other shape
    — single-parcel bookings included — keeps the transport instruction id.
    """
    parcel_count = instruction.totalNumberOfPieces if instruction else None
    piece_ids = [
        piece_id
        for piece in ((instruction.pieces if instruction else None) or [])
        for piece_id in (piece.id or [])
    ]

    if parcel_count and parcel_count > 1 and len(piece_ids) == parcel_count:
        return piece_ids

    return [tracking_number]


# The Print API has no raster-format parameter, so the emitted document
# format is governed by the DHL account and is identified from the decoded
# report bytes' magic prefix. The sandbox account returned a 105 x 210 mm
# PDF for page type Label (tests/dhl_freight_sweden/fixtures/sandbox/
# label-2906761354-109-se-dk-parcelshop.json).
LABEL_MAGICS: typing.Tuple[typing.Tuple[bytes, str], ...] = (
    (b"%PDF-", "PDF"),
    (b"^XA", "ZPL"),
)
CONTENT_TYPE_LABELS: typing.Tuple[typing.Tuple[str, str], ...] = (
    ("pdf", "PDF"),
    ("zpl", "ZPL"),
    ("png", "PNG"),
)


def _label_type(report, settings: provider_utils.Settings) -> str:
    prefix = (
        lib.failsafe(
            lambda: base64.b64decode(getattr(report, "content", None) or "")[:16].strip()
        )
        or b""
    )
    content_type = (getattr(report, "contentType", None) or "").lower()

    return (
        next((label for magic, label in LABEL_MAGICS if prefix.startswith(magic)), None)
        or next(
            (label for keyword, label in CONTENT_TYPE_LABELS if keyword in content_type),
            None,
        )
        or "PDF"
    )


def _check_label_type(
    payload: models.ShipmentRequest, settings: provider_utils.Settings
) -> None:
    supported = provider_units.SUPPORTED_LABEL_TYPES
    field, label_type = next(
        (
            (field, value)
            for field, value in [
                ("label_type", payload.label_type),
                ("config.label_type", settings.connection_config.label_type.state),
            ]
            if value and str(value).upper() not in supported
        ),
        (None, None),
    )

    if field is not None:
        raise LabelTypeError(
            f"Label type {label_type} is not supported; the DHL Freight Sweden "
            f"Print API returns {', '.join(supported)} labels only",
            details={
                field: dict(
                    code="invalid",
                    message=f"Unsupported label type {label_type}",
                )
            },
        )


def shipment_request(
    payload: models.ShipmentRequest,
    settings: provider_utils.Settings,
) -> lib.Serializable:
    _check_label_type(payload, settings)
    _check_flag_options(payload)
    _check_mode_options(payload)
    _check_phone_number_policy_option(payload)
    _check_territory_postal_codes(dict(shipper=payload.shipper, recipient=payload.recipient))
    shipper = lib.to_address(provider_units.with_parent_country(payload.shipper))
    recipient = lib.to_address(provider_units.with_parent_country(payload.recipient))
    packages = lib.to_packages(payload.parcels)
    service = provider_units.ShippingService.map(payload.service).value_or_key
    options = lib.to_shipping_options(
        payload.options,
        package_options=packages.options,
        initializer=provider_units.shipping_options_initializer,
    )
    _check_service_point_code_conflict(options)

    _check_destination(service, dict(shipper=shipper, recipient=recipient))
    _check_lane(service, shipper.country_code, recipient.country_code)
    _check_aland_customs_services(options, dict(shipper=shipper, recipient=recipient))
    _check_party_tax_ids(service, dict(shipper=shipper, recipient=recipient))
    _check_party_contacts(service, dict(shipper=shipper, recipient=recipient))
    consignor_id = provider_utils.customer_number(service, settings)
    payer_code = _payer_code(
        service,
        options,
        payload.customs.incoterm if payload.customs else None,
        shipper.country_code,
        recipient.country_code,
    )
    # lib.fdate declares `date_str: str = None` and returns None for None.
    shipping_date = lib.fdate(payload.options.get("shipment_date"))  # pyright: ignore[reportArgumentType]
    procedure_code = (
        options.dhl_freight_sweden_customs_procedure_code.state or "1042"
    )
    service_point_party = _service_point_party(
        options, service, shipper.country_code, recipient.country_code
    )
    # The service point is the delivery address (DP), so an Åland point
    # carries the parcel across the EU VAT area border like an Åland recipient.
    service_point = lib.identity(
        models.Address(
            country_code=service_point_party.address.countryCode or "",
            postal_code=str(service_point_party.address.postalCode),
        )
        if service_point_party and service_point_party.address
        else None
    )
    delivery_parties = dict(
        shipper=shipper,
        recipient=recipient,
        **({"service point": service_point} if service_point else {}),
    )
    if service_point:
        _check_aland_customs_services(options, {"service point": service_point})
    lane_countries = {shipper.country_code, recipient.country_code}
    additional_information = [
        *_sent_information(options, lane_countries),
        *_transport_declarations(
            options, service, lane_countries, packages.weight.KG or 0.0
        ),
        *_additional_information(
            options.dhl_freight_sweden_additional_information.state or [],
            _typed_information_codes(lane_countries),
        ),
    ]
    customs_options = lib.to_customs_info(
        payload.customs, option_type=provider_units.CustomsOption
    ).options
    page_type = provider_units.PageType.map(
        options.dhl_freight_sweden_label_page_type.state
        or settings.connection_config.label_page_type.state
        or provider_units.PageType.Label.value
    ).value_or_key
    has_customs_data = bool(
        payload.customs
        and any(
            [
                payload.customs.commodities,
                payload.customs.invoice,
                payload.customs.invoice_date,
            ]
        )
    )
    # Callers may send customs data maximally; within the EU VAT area no
    # customs declaration is required, so customs information and the priced
    # customs services are dropped instead of validated.
    within_eu_vat_area = all(
        provider_units.in_eu_vat_area(address.country_code, address.postal_code)
        for address in delivery_parties.values()
    )
    requested_customs_services = _customs_services(options, customs_options)
    customs_services = lib.identity(
        {} if within_eu_vat_area else requested_customs_services
    )
    customs_omitted = within_eu_vat_area and any(
        [
            has_customs_data,
            payload.customs and payload.customs.options,
            requested_customs_services,
        ]
    )
    if not (within_eu_vat_area or has_customs_data):
        _refuse_without_customs_data(shipper, recipient, service_point)
    if not within_eu_vat_area:
        _check_customs_service_combination(options)
        _check_joint_declaration_destination(options, recipient.country_code)
        _check_customs_service_identifiers(options, customs_options)
    if has_customs_data and not within_eu_vat_area:
        _check_commercial_invoice(
            payload.customs, shipper.country_code, recipient.country_code
        )
    customs = lib.identity(
        _customs_information(
            payload.customs,
            customs_options,
            shipper.country_code,
            recipient.country_code,
            procedure_code,
            payload.reference,
            shipping_date,
        )
        if has_customs_data and not within_eu_vat_area
        else None
    )

    phone_policy = provider_units.phone_number_policy(
        options.dhl_freight_sweden_phone_number_policy.state,
        settings.connection_config.phone_number_policy.state,
    )
    shipper_phone_required = "phone_number" in provider_units.SHIPPER_CONTACT_FIELDS.get(
        str(service), ()
    )
    omit_shipper_phone = not shipper_phone_required and (
        phone_policy == provider_units.PhoneNumberPolicy.omit_unless_required
        or (
            phone_policy == provider_units.PhoneNumberPolicy.omit_when_email_suffices
            and bool((shipper.email or "").strip())
        )
    )
    omit_recipient_phone = (
        phone_policy == provider_units.PhoneNumberPolicy.omit_unless_required
        and not provider_units.recipient_phone_required(
            str(service),
            recipient.country_code,
            recipient.email,
            options.dhl_freight_sweden_notification.state is True
            or options.dhl_freight_sweden_pre_advice.state is True,
        )
    )

    parties = [
        # The consignor id is the customer/agreement number and is mandatory
        # according to the payer code; the consignor-pays default always needs it.
        _party(
            provider_units.PartyType.Consignor,
            shipper,
            id=consignor_id,
            omit_phone=omit_shipper_phone,
        ),
        _party(
            provider_units.PartyType.Consignee,
            recipient,
            omit_phone=omit_recipient_phone,
        ),
        *lib.identity([service_point_party] if service_point_party else []),
    ]

    weights = [provider_utils.weight_kg(package, str(service)) for package in packages]

    request = dhl_freight_sweden_req.TransportInstructionRequestType(
        # productCode is generated as Optional[int]; the SPI product and codes
        # such as 402/502 must serialize as strings on the wire.
        productCode=str(service),  # pyright: ignore[reportArgumentType]
        shippingDate=shipping_date,
        pickupInstruction=options.dhl_freight_sweden_pickup_instruction.state,
        deliveryInstruction=options.dhl_freight_sweden_delivery_instruction.state,
        totalNumberOfPieces=len(packages),
        totalWeight=provider_utils.total_weight_kg(weights),
        references=lib.identity(
            [
                dhl_freight_sweden_req.ReferenceType(
                    # DHL Freight (Sweden) shipment-level reference qualifiers
                    # (product manual appendix F); the qualifier is limited to
                    # 3 characters and karrio's reference is the consignor's.
                    qualifier="CU",
                    value=payload.reference,
                )
            ]
            if payload.reference
            else []
        ),
        payerCode=lib.identity(
            dhl_freight_sweden_req.PayerCodeType(code=payer_code) if payer_code else None
        ),
        parties=parties,
        pieces=[
            dhl_freight_sweden_req.PieceType(
                # packageType/goodsType are product-documentation dependent and
                # not enumerated in the API Farm spec, so they are omitted.
                marksAndNumbers=package.reference_number,
                numberOfPieces=1,
                weight=weight,
                volume=provider_utils.volume_m3(package, str(service)),
                length=sides[0] or None,
                width=sides[1] or None,
                height=sides[2] or None,
            )
            for package, weight, sides in zip(
                packages,
                weights,
                [provider_utils.dimensions_cm(package, str(service)) for package in packages],
            )
        ],
        additionalServices=dhl_freight_sweden_req.AdditionalServicesType(
            notification=options.dhl_freight_sweden_notification.state,
            preAdvice=options.dhl_freight_sweden_pre_advice.state,
            tailLiftUnloading=options.dhl_freight_sweden_tail_lift_unloading.state,
            doorstepDelivery=lib.identity(
                dhl_freight_sweden_req.DoorstepDeliveryType(
                    accessCode=options.dhl_freight_sweden_doorstep_access_code.state
                )
                if options.dhl_freight_sweden_doorstep_access_code.state is not None
                else None
            ),
            insurance=lib.identity(
                dhl_freight_sweden_req.InsuranceType(
                    value=options.dhl_freight_sweden_insurance.state,
                    currency=options.currency.state,
                )
                if options.dhl_freight_sweden_insurance.state is not None
                else None
            ),
            **customs_services,
        ),
        customsInformation=customs,
        additionalInformation=additional_information,
    )

    print_options = dhl_freight_sweden_print.OptionsType(
        label=True,
        qrCode=_qr_code(options, service, shipper.country_code),
        pageOptions=dhl_freight_sweden_print.PageOptionsType(pageType=page_type),
    )

    return lib.Serializable(
        request,
        provider_utils.to_dict,
        dict(
            print_options=provider_utils.to_dict(print_options),
            notification_check=options.dhl_freight_sweden_notification_check.state,
            product_matches_check=options.dhl_freight_sweden_product_matches_check.state,
            service_point_code=_service_point_code_resolution(options, recipient, payload),
            service_point_auto_select=_service_point_auto_select(
                options, recipient, payload
            ),
            separate_agreement=separate_agreement_lane(provider_utils.to_dict(request)),
            customs_omitted=lib.identity(
                dict(
                    shipper_country_code=shipper.country_code,
                    recipient_country_code=recipient.country_code,
                    **lib.identity(
                        dict(dropped_services=list(requested_customs_services))
                        if requested_customs_services
                        else {}
                    ),
                )
                if customs_omitted
                else None
            ),
        ),
    )


def _customs_information(
    customs: models.Customs,
    customs_options: units.CustomsOptions,
    origin_country: str,
    destination_country: str,
    procedure_code: str,
    reference: typing.Optional[str],
    shipping_date: typing.Optional[str],
) -> dhl_freight_sweden_req.CustomsInformationType:
    duty = customs.duty
    commodities = customs.commodities or []
    # A customs declaration carries a single currency: the duty currency when
    # present, otherwise the commodities' common currency. Commodity lines
    # without a currency are gap-filled from it, and a line carrying a
    # different currency would corrupt the declaration, so it is rejected.
    declaration_currency = lib.identity(
        (duty.currency if duty else None)
        or next(
            (c.value_currency for c in commodities if c.value_currency), None
        )
    )
    conflicting = {
        commodity.value_currency
        for commodity in commodities
        if commodity.value_currency
        and declaration_currency
        and commodity.value_currency != declaration_currency
    }
    if any(conflicting):
        raise DeclarationCurrencyError(
            "Commodity value currencies must match the customs declaration "
            f"currency {declaration_currency}; "
            f"found {', '.join(sorted(conflicting))}",
            details={
                "customs.commodities.value_currency": dict(
                    code="invalid",
                    message="mixed commodity currencies",
                )
            },
        )

    invoice_number = customs.invoice or reference
    if not invoice_number:
        raise CustomsInvoiceNumberError(
            "A customs document requires an invoice number "
            "(customs.invoice) or a shipment reference",
            details={
                "customs.invoice": dict(
                    code="required", message="invoice number is required"
                )
            },
        )

    # The API requires at least one customs document whenever the customs
    # information section is present, so the document is always emitted.
    # DHL records a missing invoice date as 0001-01-01 (booking 2906745548),
    # so it falls back to the shipping date, then the booking date.
    document = dhl_freight_sweden_req.CustomsDocumentType(
        id=invoice_number,
        type=lib.identity(
            provider_units.CustomsDocumentType.CommercialInvoice.value
            if customs.commercial_invoice
            else provider_units.CustomsDocumentType.ProformaInvoice.value
        ),
        transportMovement=lib.identity(
            provider_units.TransportMovement.Export.value
            if destination_country and destination_country != origin_country
            else None
        ),
        invoiceDate=lib.identity(
            lib.fdate(customs.invoice_date)
            or shipping_date
            or datetime.date.today().isoformat()
        ),
        invoiceCurrency=declaration_currency,
        invoiceAmount=lib.identity(
            duty.declared_value
            if duty and duty.declared_value is not None
            else _invoice_amount_from_lines(commodities)
        ),
        eori=customs_options.eori_number.state or None,
    )

    return dhl_freight_sweden_req.CustomsInformationType(
        customsDocuments=[document],
        customsCommodities=[
            _customs_commodity(commodity, declaration_currency, procedure_code)
            for commodity in commodities
        ],
    )


def _commodity_line_value(commodity: models.Commodity) -> typing.Optional[float]:
    if commodity.value_amount is None:
        return None
    return lib.to_money(commodity.value_amount * (commodity.quantity or 1))


def _invoice_amount_from_lines(
    commodities: typing.List[models.Commodity],
) -> typing.Optional[float]:
    # A partial sum would understate the invoice to customs, so the amount is
    # derived only when every line carries a value.
    line_values = [_commodity_line_value(c) for c in commodities]
    if not line_values or any(value is None for value in line_values):
        return None
    return lib.to_money(sum(value for value in line_values if value is not None))


def _customs_commodity(
    commodity: models.Commodity,
    declaration_currency: typing.Optional[str],
    procedure_code: str,
) -> dhl_freight_sweden_req.CustomsCommodityType:
    # DHL stores each line as a quantity total: the line values must sum to
    # the invoice amount (booking 2906745548 recorded a per-unit value 30
    # against an invoice amount 60 for 2 units).
    quantity = commodity.quantity or 1

    return dhl_freight_sweden_req.CustomsCommodityType(
        countryCodeOfOrigin=commodity.origin_country,
        customsValueCurrency=commodity.value_currency or declaration_currency,
        customsValue=_commodity_line_value(commodity),
        # hsItemId and procedureCode are strings on the wire even though the
        # generated type annotates them as int.
        hsItemId=commodity.hs_code,  # pyright: ignore[reportArgumentType]
        commodityDescription=commodity.description or commodity.title,
        procedureCode=procedure_code,  # pyright: ignore[reportArgumentType]
        # A commodity without a weight unit keeps the kilogram reading it had
        # before unit conversion, unlike the SDK Product default of pounds.
        netWeight=lib.identity(
            units.Weight(
                commodity.weight * quantity,
                commodity.weight_unit or units.WeightUnit.KG.name,
            ).KG
            if commodity.weight is not None
            else None
        ),
        numberOfUnits=quantity,
    )


def _customs_services(
    options: units.ShippingOptions,
    customs_options: units.CustomsOptions,
) -> typing.Dict[str, typing.Any]:
    """Selected DHL customs services keyed by transport-instruction field."""
    services = dict(
        customsHandlingStandard=lib.identity(
            True if options.dhl_freight_sweden_customs_handling_standard.state else None
        ),
        customsHandlingFullService=lib.identity(
            True
            if options.dhl_freight_sweden_customs_handling_full_service.state
            else None
        ),
        customsCustomersOwnDeclaration=lib.identity(
            dhl_freight_sweden_req.CustomsCustomersOwnDeclarationType(
                customsId=options.dhl_freight_sweden_customs_own_declaration_id.state
            )
            if options.dhl_freight_sweden_customs_own_declaration.state
            else None
        ),
        customsJointDeclaration=lib.identity(
            dhl_freight_sweden_req.CustomsJointDeclarationType(
                sfid=options.dhl_freight_sweden_customs_joint_declaration_id.state
            )
            if options.dhl_freight_sweden_customs_joint_declaration.state
            else None
        ),
        voecSupplyVAT=lib.identity(
            dhl_freight_sweden_req.VoecSupplyVATType(
                vatId=customs_options.voec_number.state
            )
            if customs_options.voec_number.state
            else None
        ),
    )

    return {key: value for key, value in services.items() if value is not None}


def _named_services(services: typing.Dict[str, str]) -> str:
    """Karrio option names, each followed by its transport-instruction field."""
    return ", ".join(f"{option} ({field})" for option, field in services.items())


def _check_customs_service_combination(options: units.ShippingOptions) -> None:
    selected = {
        option: service
        for option, service in provider_units.EXCLUSIVE_CUSTOMS_SERVICES.items()
        if options[option].state
    }

    if len(selected) < 2:
        return

    raise CustomsServiceCombinationError(
        f"Customs services {_named_services(selected)} cannot be combined; "
        "product manual v5.26 allows one customs service per shipment "
        f"({provider_units.EXCLUSIVE_CUSTOMS_SERVICES_CITATION}), so select only one",
        details={
            option: dict(code="invalid", message="cannot be combined with another customs service")
            for option in selected
        },
    )


def _check_customs_service_identifiers(
    options: units.ShippingOptions,
    customs_options: units.CustomsOptions,
) -> None:
    def is_blank(value: typing.Optional[str]) -> bool:
        return not (value or "").strip()

    missing = {
        field: label
        for field, label, is_missing in [
            (
                "customs.options.eori_number",
                "the EORI number for standard customs handling",
                bool(options.dhl_freight_sweden_customs_handling_standard.state)
                and is_blank(customs_options.eori_number.state),
            ),
            (
                "dhl_freight_sweden_customs_own_declaration_id",
                "the customs identifier (MRN) for customer's own declaration",
                bool(options.dhl_freight_sweden_customs_own_declaration.state)
                and is_blank(options.dhl_freight_sweden_customs_own_declaration_id.state),
            ),
            (
                "dhl_freight_sweden_customs_joint_declaration_id",
                "the joint-declaration identifier (SFID) for joint declaration",
                bool(options.dhl_freight_sweden_customs_joint_declaration.state)
                and is_blank(
                    options.dhl_freight_sweden_customs_joint_declaration_id.state
                ),
            ),
        ]
        if is_missing
    }

    if any(missing):
        raise CustomsServiceIdentifierError(
            "The selected customs services require "
            f"{'; '.join(missing.values())}",
            details={
                field: dict(code="required", message=label)
                for field, label in missing.items()
            },
        )


def _qr_code(
    options: units.ShippingOptions,
    product_code: str,
    origin_country: typing.Optional[str],
) -> typing.Optional[bool]:
    if not options.dhl_freight_sweden_qr_code.state:
        return None

    countries = provider_units.QR_CODE_COUNTRIES.get(product_code, frozenset())

    if (origin_country or "").upper() not in countries:
        raise QrCodeEligibilityError(
            f"Product {product_code} from {origin_country} offers no print API "
            "QR code"
            + lib.identity(
                f"; it is available from {', '.join(sorted(countries))}"
                if any(countries)
                else ""
            ),
            details={
                "dhl_freight_sweden_qr_code": dict(
                    code="invalid",
                    message="QR code not available for product and country",
                )
            },
        )

    return True


def _check_territory_postal_codes(
    addresses: typing.Dict[str, models.Address],
    detail_keys: typing.Optional[typing.Dict[str, str]] = None,
) -> None:
    mismatched = next(
        (
            (party, country, territory, address.postal_code)
            for party, address in addresses.items()
            for country in [(address.country_code or "").upper()]
            for territory in [provider_units.TERRITORY_POSTAL_CODES.get(country)]
            if territory is not None and not territory.matches(address.postal_code)
        ),
        None,
    )

    if mismatched is None:
        return

    party, country, territory, postal_code = mismatched
    missing = not str(postal_code or "").strip()
    raise TerritoryPostalCodeError(
        f"Country code {country} ({territory.name}) is booked as {territory.parent} "
        f"and needs {territory.describe()}; "
        + lib.identity(
            f"got no {party} postal code"
            if missing
            else f"got {party} postal code {postal_code!r}"
        ),
        details={
            (detail_keys or {}).get(party, f"{party}.postal_code"): dict(
                code="required" if missing else "invalid",
                message=f"{territory.describe()} required",
            )
        },
    )


def _check_lane(
    product_code: str,
    origin: typing.Optional[str],
    destination: typing.Optional[str],
) -> None:
    if provider_units.lane_served(product_code, origin, destination):
        return

    party = lib.identity(
        "recipient"
        if provider_units.lane_served(product_code, origin, None)
        else "shipper"
    )
    raise ProductLaneError(
        provider_units.unserved_lane_message(product_code, origin, destination),
        details={
            f"{party}.country_code": dict(
                code="invalid",
                message=f"product {product_code} does not ship "
                f"{'to' if party == 'recipient' else 'from'} "
                f"{destination if party == 'recipient' else origin}",
            )
        },
    )


def _check_destination(product_code: str, addresses: typing.Dict[str, typing.Any]) -> None:
    excluded = provider_units.excluded_party(
        product_code,
        {
            party: dict(country_code=address.country_code, postal_code=address.postal_code)
            for party, address in addresses.items()
        },
    )

    if excluded is None:
        return

    raise ExcludedDestinationError(
        provider_units.excluded_party_message(product_code, excluded),
        details={
            f"{excluded.party}.postal_code": lib.identity(
                dict(
                    code="invalid",
                    message=f"excluded postal codes {excluded.exclusion.describe()}",
                )
                if excluded.well_formed
                else dict(
                    code="required",
                    message=f"{excluded.exclusion.required_code()} required",
                )
            )
        },
    )


def _check_aland_customs_services(
    options: units.ShippingOptions,
    addresses: typing.Dict[str, typing.Any],
) -> None:
    requested = {
        option: service
        for option, service in provider_units.ALAND_REJECTED_CUSTOMS_SERVICES.items()
        if options[option].state
    }
    parties = [
        party
        for party, address in addresses.items()
        if provider_units.in_aland(address.country_code, address.postal_code)
    ]

    if not (requested and parties):
        return

    raise AlandCustomsServiceError(
        f"DHL rejects {_named_services(requested)} for shipments to or from Åland "
        f"(FI 22000-22999, {' and '.join(parties)}) with 24003 \"not available for this "
        f"country combination\" ({', '.join(provider_units.ALAND_CUSTOMS_EVIDENCE)}); "
        "book without the customs handling service",
        details={
            option: dict(code="invalid", message="not available to or from Åland (DHL 24003)")
            for option in requested
        },
    )


def _check_joint_declaration_destination(
    options: units.ShippingOptions,
    destination: typing.Optional[str],
) -> None:
    option = provider_units.JOINT_DECLARATION_OPTION
    countries = provider_units.JOINT_DECLARATION_COUNTRIES
    if not options[option].state or destination in countries:
        return

    raise JointDeclarationDestinationError(
        "Customs, joint declaration is valid only to NO, the manual's only valid "
        "country (§6.8 p98), and CH, which product matches offer; "
        f"got recipient country {destination}",
        details={option: dict(code="invalid", message=f"valid only to {' and '.join(countries)}")},
    )


def _check_commercial_invoice(
    customs: typing.Optional[models.Customs],
    origin_country: str,
    destination_country: str,
) -> None:
    if customs is None or customs.commercial_invoice or not provider_units.sale_like(customs):
        return

    content_type = provider_units.content_type_of(customs)
    content = lib.identity(
        f"customs.content_type {content_type}"
        if content_type
        else "an unset customs.content_type"
    )
    non_sale = sorted(provider_units.NOT_SALE_LIKE_CONTENT)

    raise CommercialInvoiceRequiredError(
        "Customs requires a commercial invoice for an export of goods for sale "
        f"({origin_country} to {destination_country}), and {content} counts as a sale, "
        "so the connector refuses the booking before sending it. "
        "Set customs.commercial_invoice to true, or set customs.content_type to "
        f"{', '.join(non_sale[:-1])} or {non_sale[-1]} to book a proforma invoice.",
        details={
            "customs.commercial_invoice": dict(
                code="required",
                message="commercial invoice required for goods for sale",
            )
        },
    )


def _refuse_without_customs_data(
    shipper: units.ComputedAddress,
    recipient: units.ComputedAddress,
    service_point: typing.Optional[models.Address] = None,
) -> typing.NoReturn:
    def described(address) -> str:
        return " ".join(
            part for part in (address.country_code, address.postal_code) if part
        )

    lane = f"{described(shipper)} to {described(recipient)}" + lib.identity(
        f" via service point {described(service_point)}"
        if service_point
        and not provider_units.in_eu_vat_area(
            service_point.country_code, service_point.postal_code
        )
        else ""
    )

    raise CustomsInformationRequiredError(
        f"Shipment from {lane} crosses the EU VAT area border without customs data; "
        "the connector refuses the booking before sending it. "
        "Add customs.commodities, customs.invoice, or customs.invoice_date. "
        "A documents shipment without commodities needs customs.invoice.",
        details={
            "customs": dict(
                code="required",
                message="customs.commodities, customs.invoice, or customs.invoice_date is required",
            )
        },
    )


def _check_party_tax_ids(
    product_code: str,
    parties: typing.Dict[str, typing.Any],
) -> None:
    country = provider_units.PARTY_TAX_ID_COUNTRY
    applies = product_code in provider_units.PARTY_TAX_ID_PRODUCTS and any(
        address.country_code == country for address in parties.values()
    )
    missing = [
        f"{name}.federal_tax_id"
        for name, address in parties.items()
        if applies and not (address.tax_id or "").strip()
    ]

    if any(missing):
        raise PartyTaxIdError(
            f"Product {product_code} to or from {country} requires a VAT "
            f"number/TIN for every party; missing {', '.join(missing)}",
            details={
                field: dict(
                    code="required",
                    message="VAT number/TIN (federal_tax_id or state_tax_id) is required",
                )
                for field in missing
            },
        )


def _check_party_contacts(
    product_code: str, parties: typing.Dict[str, typing.Any]
) -> None:
    for role, required_fields, error_type in [
        ("shipper", provider_units.SHIPPER_CONTACT_FIELDS, ShipperContactError),
        ("recipient", provider_units.RECIPIENT_CONTACT_FIELDS, RecipientContactError),
    ]:
        _check_party_contact(
            product_code,
            role,
            parties[role],
            required_fields.get(product_code, ()),
            error_type,
        )


def _check_party_contact(
    product_code: str,
    role: str,
    party: typing.Any,
    required: typing.Tuple[str, ...],
    error_type: typing.Type[errors.ShippingSDKDetailedError],
) -> None:
    missing = [
        f"{role}.{field}"
        for field in required
        if not (getattr(party, field, None) or "").strip()
    ]

    if any(missing):
        raise error_type(
            f"Product {product_code} requires the {role}'s "
            f"{' and '.join(_CONTACT_FIELD_NAMES[field] for field in required)}; "
            f"missing {', '.join(missing)}",
            details={
                field: dict(
                    code="required",
                    message=f"{_CONTACT_FIELD_NAMES[field.split('.')[1]]} is required",
                )
                for field in missing
            },
        )


_CONTACT_FIELD_NAMES = {"phone_number": "phone number", "email": "e-mail address"}


def _payer_code(
    product_code: str,
    options: units.ShippingOptions,
    incoterm: typing.Optional[str],
    shipper_country: typing.Optional[str],
    recipient_country: typing.Optional[str],
) -> typing.Optional[str]:
    explicit = (options.dhl_freight_sweden_payer_code.state or "").strip().upper()
    incoterm = (incoterm or "").strip().upper()
    payer_codes = provider_units.PAYER_CODES.get(product_code)

    if payer_codes is None:
        return explicit or incoterm or "1"

    is_import = recipient_country == "SE" and shipper_country != "SE"
    valid_codes = lib.identity(
        payer_codes.import_codes
        if is_import and payer_codes.import_codes is not None
        else payer_codes.codes
    )
    lane = " (import)" if is_import and payer_codes.import_codes is not None else ""
    combiterms_only = set(valid_codes) <= set(
        provider_units.COMBITERM_BY_INCOTERM.values()
    )

    if explicit:
        payer_code, field = explicit, "dhl_freight_sweden_payer_code"
    elif incoterm and (incoterm in valid_codes or combiterms_only):
        payer_code = lib.identity(
            provider_units.COMBITERM_BY_INCOTERM.get(incoterm, incoterm)
            if combiterms_only
            else incoterm
        )
        field = "customs.incoterm"
    else:
        payer_code = payer_codes.default or provider_units.default_payer_code(
            valid_codes
        )
        field = "dhl_freight_sweden_payer_code"

    if payer_code is None:
        raise PayerCodeError(
            f"Product {product_code}{lane} has no default payer code; set "
            f"dhl_freight_sweden_payer_code to one of {', '.join(valid_codes)}",
            details={
                field: dict(
                    code="required",
                    message=f"one of {', '.join(valid_codes)} is required",
                )
            },
        )

    if payer_code not in valid_codes:
        raise PayerCodeError(
            f"Payer code {payer_code} is not valid for product {product_code}{lane}; "
            f"valid codes: {', '.join(valid_codes)}",
            details={
                field: dict(
                    code="invalid",
                    message=f"valid codes: {', '.join(valid_codes)}",
                )
            },
        )

    if (
        payer_code in payer_codes.joint_declaration_codes
        and not options.dhl_freight_sweden_customs_joint_declaration.state
    ):
        raise PayerCodeError(
            f"Payer code {payer_code} for product {product_code} requires the "
            "customs joint declaration service "
            "(dhl_freight_sweden_customs_joint_declaration)",
            details={
                "dhl_freight_sweden_customs_joint_declaration": dict(
                    code="required",
                    message=f"required by payer code {payer_code}",
                )
            },
        )

    return payer_code


def _sent_information(
    options: units.ShippingOptions,
    country_codes: typing.Set[str],
) -> typing.List[dhl_freight_sweden_req.AdditionalInformationType]:
    if provider_units.SENT_COUNTRY not in country_codes:
        return []

    codes = provider_units.AdditionalInformationCode
    identifiers = [
        (
            "dhl_freight_sweden_sent_ref",
            codes.SENT_REF,
            (options.dhl_freight_sweden_sent_ref.state or "").strip(),
        ),
        (
            "dhl_freight_sweden_sent_carkey",
            codes.SENT_CARKEY,
            (options.dhl_freight_sweden_sent_carkey.state or "").strip(),
        ),
    ]
    given = [(name, code, value) for name, code, value in identifiers if value]
    missing = [name for name, _, value in identifiers if not value]
    too_long = [
        name
        for name, _, value in given
        if len(value) > provider_units.SENT_VALUE_MAX_LENGTH
    ]
    sent_free = options.dhl_freight_sweden_sent_free.state

    if any(too_long):
        raise SentInformationError(
            f"SENT values are limited to {provider_units.SENT_VALUE_MAX_LENGTH} "
            f"characters: {', '.join(too_long)}",
            details={
                name: dict(
                    code="invalid",
                    message=f"at most {provider_units.SENT_VALUE_MAX_LENGTH} characters",
                )
                for name in too_long
            },
        )

    if sent_free is True and any(given):
        given_names = [name for name, _, _ in given]
        raise SentInformationError(
            "dhl_freight_sweden_sent_free contradicts the SENT identifiers "
            f"{', '.join(given_names)}; send either SENT free or the SENT "
            "reference and carrier key",
            details={
                name: dict(code="invalid", message="SENT free with SENT identifiers")
                for name in ["dhl_freight_sweden_sent_free", *given_names]
            },
        )

    if len(given) == len(identifiers):
        return [
            dhl_freight_sweden_req.AdditionalInformationType(
                code=code.value, stringValue=value
            )
            for code, value in [(codes.SENT_FREE, "false")]
            + [(code, value) for _, code, value in given]
        ]

    if any(given) or sent_free is False:
        raise SentInformationError(
            "A shipment to or from PL that is not SENT free requires both the "
            f"SENT reference and carrier key; missing {', '.join(missing)}",
            details={
                name: dict(code="required", message="SENT identifier is required")
                for name in missing
            },
        )

    return [
        dhl_freight_sweden_req.AdditionalInformationType(
            code=codes.SENT_FREE.value, stringValue="true"
        )
    ]


def _transport_declarations(
    options: units.ShippingOptions,
    product_code: str,
    lane_countries: typing.Set[str],
    total_weight_kg: float,
) -> typing.List[dhl_freight_sweden_req.AdditionalInformationType]:
    return [
        entry
        for declaration in provider_units.TRANSPORT_DECLARATIONS
        if declaration.country in lane_countries
        for entry in _transport_declaration(
            declaration,
            options,
            required=product_code in provider_units.TRANSPORT_DECLARATION_PRODUCTS,
            total_weight_kg=total_weight_kg,
        )
    ]


def _transport_declaration(
    declaration: provider_units.TransportDeclaration,
    options: units.ShippingOptions,
    required: bool,
    total_weight_kg: float,
) -> typing.List[dhl_freight_sweden_req.AdditionalInformationType]:
    free = options[declaration.free_option].state
    number = (options[declaration.number_option].state or "").strip()

    def entry(
        code: provider_units.AdditionalInformationCode, value: str
    ) -> dhl_freight_sweden_req.AdditionalInformationType:
        return dhl_freight_sweden_req.AdditionalInformationType(
            code=code.value, stringValue=value
        )

    if len(number) > declaration.number_max_length:
        raise TransportDeclarationError(
            f"The {declaration.name} number is limited to "
            f"{declaration.number_max_length} characters",
            details={
                declaration.number_option: dict(
                    code="invalid",
                    message=f"at most {declaration.number_max_length} characters",
                )
            },
        )

    if free is True and number:
        raise TransportDeclarationError(
            f"{declaration.free_option} contradicts {declaration.number_option}; "
            f"send either {declaration.name} free or the {declaration.name} number",
            details={
                name: dict(
                    code="invalid",
                    message=f"{declaration.name} free with {declaration.name} number",
                )
                for name in [declaration.free_option, declaration.number_option]
            },
        )

    if free is True:
        return [entry(declaration.free_code, "true")]

    if number:
        return [
            entry(declaration.free_code, "false"),
            entry(declaration.number_code, number),
        ]

    if free is False and declaration.number_required:
        raise TransportDeclarationError(
            f"A shipment to or from {declaration.country} that is not "
            f"{declaration.name} free requires {declaration.number_option}",
            details={
                declaration.number_option: dict(
                    code="required",
                    message=f"{declaration.name} number is required",
                )
            },
        )

    if free is False:
        return [entry(declaration.free_code, "false")]

    if not required:
        return []

    threshold = provider_units.TRANSPORT_DECLARATION_FREE_WEIGHT_LIMIT_KG
    if total_weight_kg >= threshold:
        raise TransportDeclarationError(
            f"A shipment to or from {declaration.country} with this product at "
            f"or above {threshold:g} kg total gross weight requires "
            f"{declaration.number_option} or an explicit {declaration.name} "
            f"declaration ({declaration.free_option})",
            details={
                name: dict(
                    code="required",
                    message=f"{declaration.name} number or explicit "
                    f"{declaration.name} declaration is required at or above "
                    f"{threshold:g} kg",
                )
                for name in [declaration.free_option, declaration.number_option]
            },
        )

    return [entry(declaration.free_code, "true")]


def _typed_information_codes(lane_countries: typing.Set[str]) -> typing.Set[str]:
    codes = provider_units.AdditionalInformationCode
    sent_codes = lib.identity(
        {codes.SENT_FREE.value, codes.SENT_REF.value, codes.SENT_CARKEY.value}
        if provider_units.SENT_COUNTRY in lane_countries
        else set()
    )

    return sent_codes | {
        code.value
        for declaration in provider_units.TRANSPORT_DECLARATIONS
        if declaration.country in lane_countries
        for code in (declaration.free_code, declaration.number_code)
    }


def _additional_information(
    entries: typing.List[typing.Any],
    typed_codes: typing.AbstractSet[str],
) -> typing.List[dhl_freight_sweden_req.AdditionalInformationType]:
    def invalid(message: str) -> AdditionalInformationError:
        return AdditionalInformationError(
            message,
            details={
                "dhl_freight_sweden_additional_information": dict(
                    code="invalid", message=message
                )
            },
        )

    if any(not isinstance(entry, dict) or not entry.get("code") for entry in entries):
        raise invalid("Each additionalInformation entry requires a code")

    duplicates = sorted({entry["code"] for entry in entries} & typed_codes)
    if any(duplicates):
        raise invalid(
            f"additionalInformation codes {', '.join(duplicates)} are set "
            "through the SENT, EKAER, or UIT options on this lane"
        )

    return [
        dhl_freight_sweden_req.AdditionalInformationType(
            code=entry["code"],
            stringValue=entry.get("stringValue"),
            dateValue=entry.get("dateValue"),
            numericValue=entry.get("numericValue"),
        )
        for entry in entries
    ]


def _service_point_code_resolution(
    options, recipient, payload: models.ShipmentRequest
) -> typing.Optional[dict]:
    """The spec the proxy resolves the service point code option through.

    Carries the caller's code, the recipient address the nearest lookup is
    anchored on (already parent-country normalized), the booked karrio
    service name so the 109 ``parcel:pick-up`` drop applies, the first
    parcel for the piece capacity filter, and the payload itself, which the
    proxy enriches with the matched point's explicit options and rebuilds
    through this builder.
    """
    code = options.dhl_freight_sweden_service_point_code.state

    if not code or not str(code).strip():
        return None

    return dict(code=str(code).strip(), **_service_point_lookup_anchor(recipient, payload))


def _service_point_auto_select(
    options, recipient, payload: models.ShipmentRequest
) -> typing.Optional[dict]:
    """The spec the proxy books the first nearest point through.

    Set only when the auto-select option is true on 103 or 109 and the
    shipment carries neither a service point code nor any explicit service
    point option, so a code or an explicit point wins. It carries the same
    lookup anchor as the code resolution spec.
    """
    service = provider_units.ShippingService.map(payload.service).name_or_key

    if (
        options.dhl_freight_sweden_service_point_auto_select.state is not True
        or service not in provider_units.SERVICE_POINT_AUTO_SELECT_SERVICES
        or str(options.dhl_freight_sweden_service_point_code.state or "").strip()
        or any(
            getattr(options, name).state
            for name in provider_units.SERVICE_POINT_FAMILY_OPTIONS
        )
    ):
        return None

    return _service_point_lookup_anchor(recipient, payload)


def _service_point_lookup_anchor(recipient, payload: models.ShipmentRequest) -> dict:
    return dict(
        address=dict(
            street=recipient.address_line1,
            additional_address_info=recipient.address_line2,
            city=recipient.city,
            postal_code=recipient.postal_code,
            country_code=recipient.country_code,
        ),
        service=provider_units.ShippingService.map(payload.service).name_or_key,
        parcel=lib.to_dict(next(iter(payload.parcels or []), None)),
        payload=payload,
    )


# Manual v5.26 §10.14.2.1 p231 and IFTMIN v3.7 Appendix A p59: for 103 the
# ServicePointLocator id SE-nnnn00 is sent as its four-digit terminal id nnnn.
SERVICE_POINT_TERMINAL_ID = re.compile(
    r"(?:SE-(?P<located>\d{4})00|(?P<terminal>\d{4}))", re.IGNORECASE
)

# Manual v5.26 §10.14.2.2 p232: the 109 AccessPoint party id is the lookup
# response's ``id`` field, per DHL's 2026-10-13 clarification. The response's
# other identifier, the ``servicePointId`` (8009-115191, 8005-PL-4507446),
# belongs to that field's shape and is refused for 109.
SERVICE_POINT_LOCATOR_SERVICE_POINT_ID = re.compile(
    r"80\d{2}(?:-[A-Z]{2})?-\d+", re.IGNORECASE
)


def _service_point_terminal_id(service_point: str) -> str:
    match = SERVICE_POINT_TERMINAL_ID.fullmatch(service_point.strip())

    if match is None:
        raise ServicePointIdError(
            f"Product 103 books a service point by its four-digit terminal id; "
            f"{service_point!r} is neither a SE-nnnn00 service point id nor a "
            "four-digit terminal id",
            details={
                "dhl_freight_sweden_service_point": dict(
                    code="invalid",
                    message="expected a SE-nnnn00 service point id or a four-digit terminal id",
                )
            },
        )

    return match["located"] or match["terminal"]


def _parcel_connect_access_point_id(service_point: str) -> str:
    if SERVICE_POINT_LOCATOR_SERVICE_POINT_ID.fullmatch(service_point.strip()):
        raise ServicePointIdError(
            f"Product 109 books a service point by the lookup's id field; "
            f"{service_point!r} is a ServicePointLocator servicePointId, not "
            "the lookup's id",
            details={
                "dhl_freight_sweden_service_point": dict(
                    code="invalid",
                    message="expected the lookup's id field, not its servicePointId",
                )
            },
        )

    return service_point


def _service_point_party(
    options,
    product_code: str,
    shipper_country_code: typing.Optional[str],
    country_code: typing.Optional[str],
) -> typing.Optional[dhl_freight_sweden_req.PartyType]:
    service_point = options.dhl_freight_sweden_service_point.state

    if not service_point:
        return None

    if service_point.strip().lower() in provider_units.ACCESS_POINT_TYPE_NAMES:
        raise ServicePointEligibilityError(
            f"The service point option carries the type name {service_point!r} "
            "instead of a service point id; set the id there and the sub type "
            "in dhl_freight_sweden_service_point_type",
            details={
                "dhl_freight_sweden_service_point": dict(
                    code="invalid",
                    message="expected a service point id, not a type name",
                )
            },
        )

    sub_type = provider_units.PartySubType.map(
        options.dhl_freight_sweden_service_point_type.state
        or provider_units.PartySubType.ParcelShop.value
    ).value_or_key
    allowed_sub_types = provider_units.ACCESS_POINT_SUB_TYPES.get(
        product_code, {}
    ).get(country_code or "", frozenset())

    if sub_type not in allowed_sub_types:
        raise ServicePointEligibilityError(
            f"Product {product_code} to {country_code} accepts "
            + lib.identity(
                f"only {', '.join(sorted(allowed_sub_types))} access points"
                if any(allowed_sub_types)
                else "no access point"
            )
            + f"; got {sub_type}",
            details={
                lib.identity(
                    "dhl_freight_sweden_service_point_type"
                    if any(allowed_sub_types)
                    else "dhl_freight_sweden_service_point"
                ): dict(
                    code="invalid",
                    message="access point not available for product and country",
                )
            },
        )

    if (
        product_code
        == provider_units.ShippingService.dhl_freight_sweden_service_point_b2c.value
    ):
        access_point_id = _service_point_terminal_id(service_point)
    elif (
        product_code
        == provider_units.ShippingService.dhl_freight_sweden_parcel_connect_b2c.value
    ):
        access_point_id = _parcel_connect_access_point_id(service_point)
    else:
        access_point_id = service_point

    # Keys double as the ``dhl_freight_sweden_service_point_{key}`` option names.
    point_country = (
        options.dhl_freight_sweden_service_point_country_code.state or ""
    ).upper()
    details = dict(
        name=options.dhl_freight_sweden_service_point_name.state,
        street=options.dhl_freight_sweden_service_point_street.state,
        city=options.dhl_freight_sweden_service_point_city.state,
        postal_code=options.dhl_freight_sweden_service_point_postal_code.state,
        country_code=provider_units.parent_country(point_country),
    )
    missing = [key for key, value in details.items() if not value]

    # DHL rejects an AccessPoint party without name and address: 22001 for
    # the missing name and address, 22006 for the postal code, and 22026
    # for the absent country code (tests/dhl_freight_sweden/fixtures/sandbox/
    # rejection-22001-103-se-access-point-id-only.json). Incomplete details
    # fail here with the missing option names instead of as a carrier 400.
    if any(missing):
        raise ServicePointDetailsError(
            "The service point option requires the full service point details; "
            f"missing {', '.join(missing)}",
            details={
                f"dhl_freight_sweden_service_point_{key}": dict(
                    code="required", message="service point detail is required"
                )
                for key in missing
            },
        )

    _check_service_point_postal_code(
        product_code, point_country, details["country_code"], str(details["postal_code"])
    )
    _check_service_point_country(
        product_code, details["country_code"], shipper_country_code, country_code
    )

    return dhl_freight_sweden_req.PartyType(
        id=access_point_id,
        type=provider_units.PartyType.AccessPoint.value,
        subType=sub_type,
        name=details["name"],
        address=dhl_freight_sweden_req.AddressType(
            street=details["street"],
            cityName=details["city"],
            # postalCode is generated as Optional[int]; keep it a string so
            # alphanumeric/space-bearing postal codes survive serialization.
            postalCode=str(details["postal_code"]) if details["postal_code"] else None,  # pyright: ignore[reportArgumentType]
            countryCode=details["country_code"],
        ),
    )


def _check_service_point_postal_code(
    product_code: str,
    point_country: str,
    sent_country: typing.Optional[str],
    postal_code: str,
) -> None:
    """Apply the recipient's territory and excluded-region rules to the DP address."""
    detail_key = "dhl_freight_sweden_service_point_postal_code"
    _check_territory_postal_codes(
        {"service point": models.Address(country_code=point_country, postal_code=postal_code)},
        {"service point": detail_key},
    )
    excluded = provider_units.excluded_party(
        product_code,
        {"recipient": dict(country_code=sent_country, postal_code=postal_code)},
    )

    if excluded is None:
        return

    excluded_codes = excluded.exclusion.excluded_codes()
    raise ExcludedDestinationError(
        lib.identity(
            f"Product {product_code} does not ship to {excluded_codes}; "
            f"got service point postal code {postal_code}"
            if excluded.well_formed
            else f"Product {product_code} to {excluded.exclusion.country} requires a "
            f"service point {excluded.exclusion.required_code()} to rule out "
            f"{excluded_codes}; got {postal_code!r}"
        ),
        details={
            detail_key: lib.identity(
                dict(
                    code="invalid",
                    message=f"excluded postal codes {excluded.exclusion.describe()}",
                )
                if excluded.well_formed
                else dict(
                    code="required",
                    message=f"{excluded.exclusion.required_code()} required",
                )
            )
        },
    )


def _check_service_point_country(
    product_code: str,
    point_country: typing.Optional[str],
    shipper_country: typing.Optional[str],
    recipient_country: typing.Optional[str],
) -> None:
    if (
        product_code
        == provider_units.ShippingService.dhl_freight_sweden_service_point_b2c.value
        and point_country != "SE"
    ):
        # Manual v5.26 §5.12 p56: valid countries SE; DP is the SERVICE POINT.
        message = (
            f"Product {product_code} delivers to a service point in SE; "
            f"the service point country {point_country} is not SE"
        )
    elif (
        product_code
        == provider_units.ShippingService.dhl_freight_sweden_parcel_connect_b2c.value
        and point_country != recipient_country
        and any(
            country not in provider_units.EU_MEMBER_STATES
            for country in (shipper_country, recipient_country, point_country)
        )
    ):
        # Manual v5.26 §5.14 p63: from/to countries outside of EU the CN and
        # DP parties must be within the same country; it is silent within the EU.
        message = (
            f"Product {product_code} from or to a country outside the EU "
            "delivers to a service point in the consignee's country; the "
            f"service point country {point_country} differs from the "
            f"recipient country {recipient_country}"
        )
    else:
        return

    raise ServicePointCountryError(
        message,
        details={
            "dhl_freight_sweden_service_point_country_code": dict(
                code="invalid",
                message="service point country not valid for product and recipient",
            )
        },
    )


def _party(
    role: str,
    address,
    id: typing.Optional[str] = None,
    omit_phone: bool = False,
) -> dhl_freight_sweden_req.PartyType:
    return dhl_freight_sweden_req.PartyType(
        type=role,
        id=id,
        name=address.company_name or address.person_name,
        contactName=address.contact,
        vatEoriSocialSecurityNumber=address.tax_id,
        phone=None if omit_phone else address.phone_number,
        email=address.email,
        address=dhl_freight_sweden_req.AddressType(
            street=address.address_line1,
            additionalAddressInfo=address.address_line2,
            cityName=address.city,
            # postalCode is generated as Optional[int]; keep it a string so
            # alphanumeric/space-bearing postal codes survive serialization.
            postalCode=str(address.postal_code) if address.postal_code else None,  # pyright: ignore[reportArgumentType]
            countryCode=address.country_code,
        ),
    )
