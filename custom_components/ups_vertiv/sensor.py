"""Cam bien phan tram pin suy ra tu DIEN AP pack.

Dat thanh mot entity that chu khong tinh rieng o tung cho: canh bao, panel va
engine uu tien chay bang pack deu doc chung mot nguon, nen khong the lech nhau.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alerts import DEFAULT_CONFIG, resolve_entities
from .const import DOMAIN
from .pack import DEFAULT_CELLS, soc_from_volts

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=20)
ENTITY_ID = "sensor.ups_vertiv_pack_soc"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([PackSocSensor(hass, entry)])


class PackSocSensor(SensorEntity):
    """Phan tram pin tinh tu dien ap, thay cho bo dem thoi gian cua UPS."""

    _attr_has_entity_name = False
    _attr_name = "Pack SoC"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-heart-variant"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entity_id = ENTITY_ID
        self._attr_unique_id = f"{entry.entry_id}_pack_soc"
        self._soc: float | None = None
        self._volts: float | None = None

    @property
    def cfg(self) -> dict:
        stored = self.hass.data.get(DOMAIN, {}).get("config") or {}
        return {**DEFAULT_CONFIG, **stored}

    @property
    def available(self) -> bool:
        return self._soc is not None

    @property
    def native_value(self) -> float | None:
        return self._soc

    @property
    def extra_state_attributes(self) -> dict:
        cells = int(self.cfg.get("pack_cells") or DEFAULT_CELLS)
        return {
            "dien_ap_pack": self._volts,
            "so_cell": cells,
            "volt_moi_cell": round(self._volts / cells, 3)
            if self._volts and cells else None,
            "ghi_chu": "Suy ra tu dien ap. Duong cong LiFePO4 rat phang nen "
                       "trong vung giua sai so co the +/- 15-20%; dang tin o "
                       "gan day va gan can.",
        }

    async def async_update(self) -> None:
        cfg = self.cfg
        if not cfg.get("pack_soc_enabled", True):
            self._soc = None
            self._volts = None
            return
        ents = resolve_entities(self.hass)
        st = self.hass.states.get(ents.get("battery_voltage", "")) if ents else None
        if st is None or st.state in ("", "unknown", "unavailable"):
            self._soc = None
            self._volts = None
            return
        try:
            self._volts = float(st.state)
        except ValueError:
            self._soc = None
            self._volts = None
            return
        self._soc = soc_from_volts(self._volts, int(cfg.get("pack_cells") or DEFAULT_CELLS))
