"""Notify entity: the car as a notification target (notify.send_message).

It queues the same command as the ha_mmi.send_message service (type message,
default TTL 600 s): the car shows the text on the head unit. Like the service
and unlike the Reboot MMI button, it works while the car is off: the message
waits in the queue until the car picks it up or the TTL expires.
"""

from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .car import AudiCar, AudiMmiConfigEntry
from .const import DEFAULT_TTL, DOMAIN
from .entity import AudiMmiEntity
from .services import MAX_TEXT_LEN

PARALLEL_UPDATES = 0

# No push ever changes this entity (its state is the time of the last message).
KEY_NOTIFY = "__notify__"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the notify entity."""
    async_add_entities([AudiMmiNotify(entry.runtime_data)])


def message_text(message: str, title: str | None) -> str:
    """Text of the message command: "<title>: <message>" with a title.

    ServiceValidationError for an empty message or a text longer than the
    ha_mmi.send_message service accepts (MAX_TEXT_LEN characters).
    """
    if not message or not message.strip():
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="empty_message"
        )
    text = f"{title}: {message}" if title and title.strip() else message
    if len(text) > MAX_TEXT_LEN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="message_too_long",
            translation_placeholders={"max": str(MAX_TEXT_LEN), "length": str(len(text))},
        )
    return text


class AudiMmiNotify(AudiMmiEntity, NotifyEntity):
    """notify.send_message -> a message command for this car (TTL 600 s)."""

    _attr_translation_key = "message"
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_NOTIFY)
        self._attr_unique_id = f"{car.unique_prefix}_notify"

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Queue the message; the enqueue pokes the car over the control socket."""
        text = message_text(message, title)
        try:
            self._car.enqueue("message", {"text": text}, DEFAULT_TTL)
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={"error": str(err)},
            ) from err
