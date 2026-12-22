"""Constants for the MMI Bridge integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "ha_mmi"

CONF_CAR_ID: Final = "car_id"
CONF_CAR_TOKEN: Final = "car_token"
CONF_INTERVAL: Final = "interval_s"
CONF_REGENERATE_TOKEN: Final = "regenerate_token"

DEFAULT_NAME: Final = "Audi A4"
DEFAULT_CAR_ID: Final = "a4b9"
DEFAULT_INTERVAL: Final = 30
# The daemon clamps the interval to 10-300 s, so offer the same range.
MIN_INTERVAL: Final = 10
MAX_INTERVAL: Final = 300

PUSH_URL: Final = "/api/ha_mmi/push"
PUSH_VIEW_NAME: Final = "api:ha_mmi:push"
TUNNEL_URL: Final = "/api/ha_mmi/tunnel"
TUNNEL_VIEW_NAME: Final = "api:ha_mmi:tunnel"
CONTROL_URL: Final = "/api/ha_mmi/control"
CONTROL_VIEW_NAME: Final = "api:ha_mmi:control"

# Control socket (protocol v1.2). The car pings every 45 s (its control_ping_s,
# at most 55 s); nothing from it for this long means the connection is dead.
CONTROL_RECEIVE_TIMEOUT: Final = 120
# Messages from the car are never larger than this (it sends none; pings are
# control frames).
CONTROL_MAX_MSG: Final = 1024
# Closing a connection (close frame + the car's reply) takes at most this long.
CONTROL_CLOSE_TIMEOUT: Final = 5

# SSH tunnel (protocol v1.1) options.
CONF_TUNNEL_BIND: Final = "tunnel_bind"
CONF_TUNNEL_PORT: Final = "tunnel_port"
CONF_TUNNEL_IDLE: Final = "tunnel_idle_min"
DEFAULT_TUNNEL_BIND: Final = "0.0.0.0"
DEFAULT_TUNNEL_PORT: Final = 2223
DEFAULT_TUNNEL_IDLE: Final = 10
EVENT_TUNNEL: Final = "ha_mmi_tunnel"
TUNNEL_HEARTBEAT: Final = 30
# Data from the car towards a LAN client is queued per channel and written by
# the channel's own task, so a slow client never blocks the WebSocket receive
# loop (and its heartbeat). A client that does not take data for this long, or
# lets more than TUNNEL_CHANNEL_BUFFER bytes pile up, loses its channel; the
# other channels and the WebSocket are not affected.
TUNNEL_DRAIN_TIMEOUT: Final = 20
TUNNEL_CHANNEL_BUFFER: Final = 1024 * 1024
TUNNEL_OPEN_TIMEOUT: Final = 15

STORAGE_VERSION: Final = 1
STORAGE_KEY_PREFIX: Final = "ha_mmi"
# Sensor values change every push; batch the disk writes.
STORAGE_SAVE_DELAY: Final = 15

EVENT_COMMAND_RESULT: Final = "ha_mmi_command_result"

SERVICE_SEND_MESSAGE: Final = "send_message"
SERVICE_SEND_COMMAND: Final = "send_command"

ATTR_TEXT: Final = "text"
ATTR_TTL: Final = "ttl_s"
ATTR_TYPE: Final = "type"
ATTR_DATA: Final = "data"
ATTR_CAR_ID: Final = "car_id"
ATTR_DEVICE_ID: Final = "device_id"

DEFAULT_TTL: Final = 600
MAX_TTL: Final = 7 * 24 * 3600

# "Reboot MMI" button: only offered to a car that pushed within this many
# seconds (the daemon sends a heartbeat every 60 s while the ignition is on).
REBOOT_ONLINE_WINDOW: Final = 180

# binary_sensor.<car>_mmi_awake: on while the last push says more reports follow
# and is at most this old (heartbeat 60 s with the ignition on, 120 s while the
# car reports with the ignition off; the unit gives no warning when it powers
# down).
AWAKE_WINDOW: Final = 180

# Dispatcher signals (formatted with the config entry id).
SIGNAL_NEW_ENTITIES: Final = "ha_mmi_new_entities_{}"
SIGNAL_REMOVED_ENTITIES: Final = "ha_mmi_removed_entities_{}"
SIGNAL_UPDATE: Final = "ha_mmi_update_{}"
