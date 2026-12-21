"""Eligibility shared by the API and the parser, independent of the relay."""

import re

from retailprintguard.common.config import DeviceConfig, DeviceType, ParserKind


def has_order_beeper(device: DeviceConfig) -> bool:
    labels = f"{device.name} {device.role or ''}".lower()
    return (
        device.enabled
        and device.type is DeviceType.POS
        and device.parser is ParserKind.ESCPOS
        and "comande" in re.split(r"[^a-z0-9]+", labels)
    )
