"""Bo dem coulomb cho pack: uoc luong nang luong con lai thay vi doan tu dien ap.

Vi sao can: dien ap LiFePO4 qua phang de suy ra phan tram. Do duoc tren chinh
pack nay - khi vua chuyen sang pin o tai 149 W, dien ap tut 1,0 V so voi luc
nghi. Trong vung phang 0,24 V pack = 10% dung luong, nen 1,0 V sut do tai bien
thanh ~40% sai so bieu kien. Dien ap chi dung duoc luc NGHI, ma do gan nhu
khong bao gio la luc can doc.

Bo dem nay tru dan nang luong theo cong suat tai luc dang chay pin - huong do
la huong quan trong, va la huong do duoc chinh xac vi UPS bao cong suat tai.

Doi chieu voi lan xa that dem 28/11: 101 phut o tai trung binh 149 W, pack cap
khoang 0,39-0,47 kWh tren tong 1,15 kWh. Bo dem cho ~64% con lai; UPS bao 26%,
bang dien ap bao 44%.

Hai cho con yeu, noi ro de khong ai tuong day la phep do:

1. Chieu SAC phai uoc luong. "Cong suat o cam tru tai" lan ca ton hao nghich
   luu nen khong tach duoc phan that su vao pack. Dung mot con so cau hinh, va
   quan trong hon la CHOT VE 100% khi dien ap giu muc float du lau.

2. Sai so tich luy. Duoc xoa moi lan sac day. Va khi dien ap xuong gan can -
   vung duy nhat dien ap dang tin - thi dien ap duoc dung lam TRAN CHAN TREN,
   de bo dem khong bao con nhieu trong khi pack da kiet.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .alerts import DEFAULT_CONFIG, resolve_entities
from .const import DOMAIN
from .pack import DEFAULT_CELLS, soc_from_volts

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=20)
ENTITY_ID = "sensor.ups_vertiv_pack_soc"

# Nhip dai hon muc nay thi khong cong don: HA vua khoi dong lai, hoac mach vua
# mat ket noi - khong biet trong khoang do pack da xa bao nhieu.
MAX_GAP = timedelta(minutes=5)

# Duoi muc nay thi dien ap moi dang tin, va duoc dung lam tran chan tren
LOW_V_CELL = 3.10


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([PackSocSensor(hass, entry)])


class PackSocSensor(RestoreSensor):
    """Phan tram pack tinh bang bo dem coulomb, dien ap lam moc hieu chinh."""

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
        self._remaining: float | None = None     # Wh
        self._last = None
        self._full_since = None
        self._volts: float | None = None
        self._drain: float | None = None         # W dang rut tu pack
        self._method = "chưa có số liệu"

    # ---------------------------------------------------------------- setup --
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        prev = await self.async_get_last_state()
        if prev and prev.attributes.get("con_lai_wh") is not None:
            try:
                self._remaining = float(prev.attributes["con_lai_wh"])
                _LOGGER.info("Pack: khoi phuc %.0f Wh sau khi khoi dong lai",
                             self._remaining)
            except (TypeError, ValueError):
                self._remaining = None
        if last is not None and self._remaining is None and last.native_value is not None:
            try:
                self._remaining = float(last.native_value) / 100.0 * self._capacity
            except (TypeError, ValueError):
                pass

    # ------------------------------------------------------------- cau hinh --
    @property
    def cfg(self) -> dict:
        stored = self.hass.data.get(DOMAIN, {}).get("config") or {}
        return {**DEFAULT_CONFIG, **stored}

    @property
    def _capacity(self) -> float:
        try:
            return max(1.0, float(self.cfg.get("pack_capacity_wh") or 1152))
        except (TypeError, ValueError):
            return 1152.0

    # --------------------------------------------------------------- doc so --
    def _num(self, entity_id: str | None):
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        if st is None or st.state in ("", "unknown", "unavailable"):
            return None
        try:
            return float(st.state)
        except ValueError:
            return None

    # ------------------------------------------------------------- bao cao ---
    @property
    def available(self) -> bool:
        return self._remaining is not None and self.cfg.get("pack_soc_enabled", True)

    @property
    def native_value(self) -> float | None:
        if self._remaining is None:
            return None
        return round(100.0 * self._remaining / self._capacity, 1)

    @property
    def extra_state_attributes(self) -> dict:
        cells = int(self.cfg.get("pack_cells") or DEFAULT_CELLS)
        runtime = None
        if self._remaining is not None and self._drain and self._drain > 1:
            runtime = round(self._remaining / self._drain * 60)
        return {
            "con_lai_wh": None if self._remaining is None else round(self._remaining, 1),
            "dung_luong_wh": round(self._capacity),
            "dang_rut_w": None if self._drain is None else round(self._drain),
            "runtime_phut": runtime,
            "cach_tinh": self._method,
            "dien_ap_pack": self._volts,
            "volt_moi_cell": round(self._volts / cells, 3) if self._volts and cells else None,
            "ghi_chu": "Bộ đếm coulomb: trừ theo công suất tải lúc chạy pin, "
                       "chốt về 100% khi điện áp giữ mức float. Chiều sạc là "
                       "ước lượng, không phải phép đo.",
        }

    # ------------------------------------------------------------- cap nhat --
    async def async_update(self) -> None:
        cfg = self.cfg
        if not cfg.get("pack_soc_enabled", True):
            self._remaining = None
            self._method = "đã tắt"
            return

        cells = int(cfg.get("pack_cells") or DEFAULT_CELLS)
        cap = self._capacity
        ents = resolve_entities(self.hass) or {}
        self._volts = self._num(ents.get("battery_voltage"))
        load = self._num(ents.get("load_power")) or 0.0
        on_batt_st = self.hass.states.get(ents.get("on_battery", ""))
        on_batt = on_batt_st is not None and on_batt_st.state == "on"

        now = dt_util.utcnow()
        gap = None if self._last is None else (now - self._last)
        self._last = now

        # Chua co so nao: gieo tu dien ap. Khong chinh xac nhung con hon khong.
        if self._remaining is None:
            est = soc_from_volts(self._volts, cells)
            if est is None:
                self._method = "chưa đọc được điện áp"
                return
            self._remaining = est / 100.0 * cap
            self._method = "gieo từ điện áp"

        # Nhip qua dai thi bo, khong doan khoang trong
        if gap is None or gap > MAX_GAP:
            self._drain = None
            return
        hours = gap.total_seconds() / 3600.0

        if on_batt:
            eff = float(cfg.get("pack_discharge_eff") or 0.86)
            idle = float(cfg.get("pack_idle_w") or 80)
            self._drain = load / max(0.1, eff) + idle
            self._remaining -= self._drain * hours
            self._method = "đếm coulomb (đang xả)"
            self._full_since = None
        else:
            self._drain = None
            full_v = float(cfg.get("pack_full_v_cell") or 3.40) * cells
            if self._volts is not None and self._volts >= full_v:
                if self._full_since is None:
                    self._full_since = now
                mins = float(cfg.get("pack_full_minutes") or 10)
                if (now - self._full_since).total_seconds() >= mins * 60:
                    if self._remaining < cap:
                        _LOGGER.info("Pack: dien ap giu muc float %s phut -> chot 100%%", mins)
                    self._remaining = cap
                    self._method = "đã sạc đầy (chốt từ điện áp float)"
                else:
                    self._method = "đang chờ xác nhận đầy"
            else:
                self._full_since = None
                self._remaining += float(cfg.get("pack_charge_w") or 150) * hours
                self._method = "đang sạc (ước lượng)"

        # Gan can thi dien ap moi dang tin -> dung lam tran chan tren, de bo dem
        # khong bao con nhieu trong khi pack da kiet.
        if self._volts is not None and cells and self._volts / cells <= LOW_V_CELL:
            est = soc_from_volts(self._volts, cells)
            if est is not None:
                ceiling = est / 100.0 * cap
                if self._remaining > ceiling:
                    self._remaining = ceiling
                    self._method = "điện áp chặn trên (gần cạn)"

        self._remaining = max(0.0, min(cap, self._remaining))
