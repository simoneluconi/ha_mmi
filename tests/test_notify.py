"""The notify entity: notify.send_message queues a message command for the car."""

from __future__ import annotations

from aiohttp import WSMsgType
import pytest

from homeassistant.components.notify import (
    ATTR_MESSAGE,
    ATTR_TITLE,
    DOMAIN as NOTIFY_DOMAIN,
    SERVICE_SEND_MESSAGE,
    NotifyEntityFeature,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.ha_mmi.const import DOMAIN

from .conftest import PUSH, auth, load_payload
from .test_control import POKE, _connect, _next

NOTIFY = "notify.audi_a4_message"


async def _push(client, payload) -> dict:
    resp = await client.post(PUSH, json=payload, headers=auth())
    assert resp.status == 200
    return await resp.json()


async def _notify(hass: HomeAssistant, message: str, title: str | None = None) -> None:
    data = {ATTR_ENTITY_ID: NOTIFY, ATTR_MESSAGE: message}
    if title is not None:
        data[ATTR_TITLE] = title
    await hass.services.async_call(NOTIFY_DOMAIN, SERVICE_SEND_MESSAGE, data, blocking=True)


def _queued(hass: HomeAssistant) -> list[dict]:
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    return car.queue.as_list()


async def test_notify_entity(hass: HomeAssistant, client) -> None:
    """One notify entity per car: translated name, unique id, title support."""
    state = hass.states.get(NOTIFY)
    assert state is not None
    assert state.state == STATE_UNKNOWN
    assert state.attributes["friendly_name"] == "Audi A4 Message"
    assert state.attributes["supported_features"] == NotifyEntityFeature.TITLE
    entry = er.async_get(hass).async_get(NOTIFY)
    assert entry.unique_id == "a4b9_notify"
    assert entry.translation_key == "message"
    assert entry.platform == DOMAIN


async def test_send_message_queues_like_the_service(hass: HomeAssistant, client) -> None:
    """Same command as ha_mmi.send_message (type, text, TTL 600 s), car offline too."""
    # No push yet: the car is offline, the message waits in the queue anyway.
    await _notify(hass, "Garage door open")
    await hass.services.async_call(
        DOMAIN, "send_message", {"text": "Garage door open"}, blocking=True
    )
    via_notify, via_service = _queued(hass)
    for cmd in (via_notify, via_service):
        assert cmd["type"] == "message"
        assert cmd["fields"] == {"text": "Garage door open"}
        assert cmd["expires"] - cmd["created"] == 600
    assert hass.states.get(NOTIFY).state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

    # The car picks it up with the next push.
    body = await _push(client, load_payload("startup"))
    assert [(c["type"], c["text"]) for c in body["commands"]] == [
        ("message", "Garage door open"),
        ("message", "Garage door open"),
    ]


async def test_send_message_with_title(hass: HomeAssistant, client) -> None:
    """A title becomes a prefix: "<title>: <message>"; an empty title is ignored."""
    await _notify(hass, "Door open", title="Garage")
    await _notify(hass, "No title", title="")
    assert [cmd["fields"]["text"] for cmd in _queued(hass)] == [
        "Garage: Door open",
        "No title",
    ]


async def test_invalid_messages(hass: HomeAssistant, client) -> None:
    """Empty, blank or too long (title included, max 500 as the service): refused."""
    for message in ("", "   "):
        with pytest.raises(ServiceValidationError) as err:
            await _notify(hass, message, title="Garage")
        assert err.value.translation_key == "empty_message"

    with pytest.raises(ServiceValidationError) as err:
        await _notify(hass, "x" * 495, title="Garage")
    assert err.value.translation_key == "message_too_long"
    assert err.value.translation_placeholders == {"max": "500", "length": "503"}
    assert _queued(hass) == []
    assert hass.states.get(NOTIFY).state == STATE_UNKNOWN

    # 500 characters exactly are fine.
    await _notify(hass, "x" * 492, title="Garage")
    assert len(_queued(hass)[0]["fields"]["text"]) == 500


async def test_send_message_pokes(hass: HomeAssistant, client) -> None:
    """The enqueue pokes the car over the control socket (instant delivery)."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    await _push(client, load_payload("startup"))
    ws = await _connect(hass, client)
    await _notify(hass, "hello", title="HA")
    msg = await _next(ws)
    assert msg.type is WSMsgType.TEXT and msg.data == POKE
    assert car.control.pokes_sent == 1
    body = await _push(client, load_payload("update"))
    assert [(c["type"], c["text"]) for c in body["commands"]] == [("message", "HA: hello")]
    await ws.close()


async def test_unload(hass: HomeAssistant, client, setup_integration) -> None:
    """Unload: the entity goes unavailable; setting up again brings it back."""
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert setup_integration.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get(NOTIFY).state == STATE_UNAVAILABLE

    assert await hass.config_entries.async_setup(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(NOTIFY).state == STATE_UNKNOWN
    await _notify(hass, "back")
    assert [cmd["fields"]["text"] for cmd in _queued(hass)] == ["back"]
