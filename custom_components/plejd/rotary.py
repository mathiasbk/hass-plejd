"""Self-contained rotary-dial (WRT-01) support for hass-plejd.

Adds decoding of Plejd rotary dials (buttonType "RotateMesh") to the installed
pyplejd without needing a new pyplejd release. Call install_rotary_support()
once before the site is loaded; it registers a PlejdRotary input class and
routes RotateMesh inputs to it.

A dial broadcasts its accumulated level onto the mesh as
CMD_GROUP_OUTPUT_STATE_AND_LEVEL (0x0098) from its own address, and a push as
CMD_GROUP_OUTPUT_STATE (0x0097) / CMD_EVENT_FIRED (0x0016). The 16-bit level is
reported raw (0-65535) and as a percentage so an automation can mirror it.
"""

import logging

import pyplejd
from pyplejd.ble.lastdata import LastData
from pyplejd.interface.plejd_device import PlejdInput

_LOGGER = logging.getLogger(__name__)

# A plain string type tag (the stock PlejdDeviceType enum has no ROTARY member).
ROTARY_TYPE = "ROTARY"
FULL_SCALE = 0xFFFF

# Limit which dials become rotary entities, by Plejd device id (the BLE MAC
# without colons, e.g. "E5DB5E920F60"). Empty set = every RotateMesh dial.
# Scoped to one device by default so a trial does not touch other working dials.
ONLY_DEVICE_IDS = {"E5DB5E920F60", "D4C0F89CE485"}


class PlejdRotary(PlejdInput):
    """A rotary dimmer input (e.g. WRT-01) in RotateMesh mode."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outputType = ROTARY_TYPE
        # Ensure mesh dispatch (which keys on .address) reaches us for the
        # dial's own address, regardless of the configured input address.
        self.address = self.deviceAddress
        self._level = None

    @property
    def button_id(self):
        return self.settings.input

    def match_state(self, state):
        if "button" in state or "rotation" in state:
            return state.get("address") == self.deviceAddress
        return super().match_state(state)

    async def parse_lastdata(self, data: LastData):
        cmd = data.command
        if cmd == LastData.CMD_GROUP_OUTPUT_STATE_AND_LEVEL:
            if data.address != self.deviceAddress or len(data.payload) < 3:
                return
            level = int(data.payload[1]) | (int(data.payload[2]) << 8)
            direction = 0
            if self._level is not None:
                direction = (level > self._level) - (level < self._level)
            self._level = level
            brightness = round(255 * level / FULL_SCALE)
            brightness_pct = round(100 * level / FULL_SCALE)
            for listener in list(self._listeners):
                listener(
                    {
                        **self._state,
                        "rotation": level,
                        "brightness": brightness,
                        "brightness_pct": brightness_pct,
                        "direction": direction,
                    }
                )
        elif cmd == LastData.CMD_EVENT_FIRED:
            # The real button push. A physical press also emits a 0x0097 state
            # broadcast just before this; that one is NOT a press (handling it
            # as such double-toggles the light), so only EVENT_FIRED counts.
            addr = int(data.payload[0]) if data.payload else None
            if addr != self.deviceAddress:
                return
            for listener in list(self._listeners):
                listener({**self._state, "action": "press"})


_installed = False


def install_rotary_support():
    """Monkeypatch pyplejd so RotateMesh inputs become PlejdRotary. Idempotent."""
    global _installed
    if _installed:
        return
    original = pyplejd.inputDeviceClass

    def patched(device):
        try:
            settings = device.get("settings")
            button_type = getattr(settings, "buttonType", "") or ""
            device_id = getattr(settings, "deviceId", "") or ""
            scoped = (not ONLY_DEVICE_IDS) or (device_id in ONLY_DEVICE_IDS)
            if not device.get("motion") and "Rotate" in button_type and scoped:
                return PlejdRotary
        except Exception:  # pragma: no cover - never block normal inputs
            _LOGGER.exception("rotary routing failed; falling back")
        return original(device)

    pyplejd.inputDeviceClass = patched
    _installed = True
    _LOGGER.info("Plejd rotary (WRT-01) support installed")
