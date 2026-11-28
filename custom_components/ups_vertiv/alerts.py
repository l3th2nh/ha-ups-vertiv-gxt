"""Engine cảnh báo chạy nền trong Home Assistant.

Theo dõi các entity UPS (do thiết bị ESPHome đẩy lên) và tự gửi thông báo
tới điện thoại. Cấu hình nằm trong panel, lưu vào /config/.storage — KHÔNG cần
viết YAML.

Đặt tên file là alerts.py chứ không phải notify.py: HA sẽ hiểu nhầm notify.py
là một notify platform của integration và cố nạp nó theo cách khác.
"""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .const import DOMAIN, PANEL_URL

# Entity do sensor.py tao ra - phan tram tu bo dem coulomb
PACK_SOC_ENTITY = "sensor.ups_vertiv_pack_soc"

_LOGGER = logging.getLogger(__name__)

# Khoá dùng để dò tiền tố: đủ hiếm để không đụng entity khác trong nhà
PROBE_SUFFIX = "_output_current"

# Nguồn dữ liệu là thiết bị ESPHome (ups-vertiv). HA sinh entity_id từ tên
# thiết bị + tên entity, ví dụ: sensor.ups_vertiv_battery
SUFFIX = {
    "on_battery": ("binary_sensor", "_on_battery"),
    "outlet_p1": ("binary_sensor", "_outlet_p1"),
    "battery": ("sensor", "_battery"),
    "runtime": ("sensor", "_runtime"),
    "load_power": ("sensor", "_load_power"),
    "status": ("sensor", "_status"),
    "fault": ("binary_sensor", "_fault"),
    "battery_voltage": ("sensor", "_battery_voltage"),
    "input_voltage": ("sensor", "_input_voltage"),
}

DEFAULT_CONFIG = {
    "enabled": True,
    "service": "",           # rỗng = hiện thông báo trong HA
    "outage": True,
    "restore": True,
    "batt_warn": True,
    "batt_warn_at": 50,
    "batt_crit": True,
    "batt_crit_at": 25,
    "shed": True,
    # Bao khi UPS tu bat co loi. Thieu canh bao nay thi mot su co nhu "pin xa
    # sau, UPS chot loi" co the keo dai hang ngay ma khong ai biet.
    "fault_alert": True,
    # Bao khi pin thap DU DANG CO DIEN LUOI - tuc la sac khong len. Canh bao
    # batt_crit chi chay luc dang chay pin, nen khong bat duoc truong hop nay.
    # Phai cho mot khoang: ngay sau khi co dien lai, pin thap la BINH THUONG,
    # no dang sac. Chi khi nam duoi nguong qua lau moi la hong.
    "batt_low_mains": True,
    "batt_low_mains_after": 120,   # phut
    # --- Uu tien chay bang pack khi dien luoi dat (xem solar.py) ---
    # Ban ngay he mat troi ganh nen o cam cu bat; ban dem cat o cam de UPS
    # song bang pack, den khi pack can thi noi lai luoi.
    "solar_enabled": False,
    "solar_day_start": "08:00",
    "solar_day_end": "18:00",
    # Nguong doc theo DIEN AP chu khong theo phan tram: phan tram cua UPS la
    # bo dem thoi gian theo mo hinh chi-axit, khong dung voi LiFePO4.
    # Theo bang trong pack.py, he 24S: 77,28 V = 3,22 V/cell ~ 30%.
    # (78,0 V tuong ung ~40%, khong phai 30% nhu ghi nham truoc day.)
    # Uu tien nguong theo PHAN TRAM tu bo dem coulomb; dien ap chi la duong lui
    # khi bo dem chua san sang.
    "solar_batt_soc_on": 30,
    "solar_batt_soc_off": 80,
    "solar_batt_v_on": 77.3,
    "solar_batt_v_off": 81.0,
    "solar_night_recut": False,
    "solar_notify_nogrid": True,
    # --- Phan tram pin suy ra tu DIEN AP pack (xem pack.py) ---
    # Phan tram cua UPS la bo dem thoi gian theo mo hinh chi-axit, vo nghia voi
    # pack LiFePO4. Bat cai nay thi canh bao va panel dung con so theo dien ap.
    "pack_soc_enabled": True,
    "pack_cells": 24,
    # Bo dem coulomb - xem sensor.py. Dung luong danh dinh 24 x 3,2 V x 15 Ah.
    "pack_capacity_wh": 1152,
    "pack_discharge_eff": 0.86,   # hieu suat nghich luu khi chay pin
    "pack_idle_w": 80,            # UPS tu tieu thu khi chay pin
    "pack_charge_w": 150,         # uoc luong cong suat sac (do duoc ~156 W)
    "pack_full_v_cell": 3.40,     # giu muc nay du lau thi chot 100%
    "pack_full_minutes": 10,
    # Bao khi CHINH MACH GIAM SAT chet. Day la kieu hong nguy hiem nhat:
    # he thong im lang va nguoi dung tuong minh van duoc bao ve.
    "offline": True,
    "offline_after": 3,      # phut - de tranh bao nhieu khi rot mang chop nhoang
    # Moc xoa nhat ky (ISO). Nhat ky dung tu recorder cua HA nen KHONG the
    # xoa du lieu that - chi an cac su kien truoc moc nay.
    "log_cleared_at": "",
    # --- Do tieu thu dien cua UPS qua o cam thong minh ---
    # Matter chi gui CONG SUAT tuc thoi + BO DEM tich luy. Cac moc "hom nay /
    # thang / nam" do HA tu tinh tu thong ke dai han, khong phu thuoc cloud.
    "power_entity": "",      # sensor cong suat (W)
    "energy_entity": "",     # sensor nang luong tich luy (kWh)
    "plug_entity": "",       # switch o cam, de bat/tat ngay tren panel
    "price_kwh": 3000,       # dong/kWh, de quy ra tien
    # --- Gan nut cong tac ngu canh vao lenh bat/tat ---
    # Cong tac ngu canh la thiet bi DAU VAO: trong HA no la entity `event.*`,
    # khong bat/tat duoc, chi bao "vua co nguoi bam". Nen phai nghe no roi tu
    # goi dich vu len o cam / cong tac UPS. Xem buttons.py.
    # Moi KHE co: ten hien thi, nut nao, thiet bi dich rieng (cho hanh dong
    # target_*), va HAI cap (kieu bam, hanh dong) de mot nut vua bat vua tat.
    "btn1_name": "Control UPS",
    "btn1_entity": "",       # entity event.* cua nut
    "btn1_target": "",       # thiet bi dich rieng, cho hanh dong target_*
    "btn1_press": "any",     # kieu bam: any | click | multi_press_1 | ...
    "btn1_action": "",       # xem ACTIONS trong buttons.py
    "btn1_press2": "any",    # cap thu hai tren cung nut do
    "btn1_action2": "",
    "btn2_name": "Control Power plugin",
    "btn2_entity": "",
    "btn2_target": "",
    "btn2_press": "any",
    "btn2_action": "",
    "btn2_press2": "any",
    "btn2_action2": "",
    "btn3_name": "Control PC",
    "btn3_entity": "",
    "btn3_target": "",
    "btn3_press": "any",
    "btn3_action": "",
    "btn3_press2": "any",
    "btn3_action2": "",
    # --- Bat/tat may tinh qua Wake-on-LAN ---
    # Chieu BAT tron ven (goi UDP). Chieu TAT thi WoL khong lam duoc, nen phai
    # muon mot entity khac (script/button) do nguoi dung tu dung - xem switch.py
    "pc_mac": "",            # MAC cua card mang CO DAY, khong phai WiFi
    "pc_ip": "",             # IP tinh, de do xem may con song
    "pc_port": 445,          # cong TCP de do; 445 = SMB, Windows luon mo
    "pc_off_entity": "",     # entity kich hoat de TAT may
    # --- Chuoi: tat PC roi moi cat dien ---
    # Cat dien giua luc Windows dang ghi dia thi hong file he thong, nen phai
    # doi den khi may that su khong con tra loi. Xem button.py.
    "seq_wait": 180,         # giay cho may tat, het han thi BO CUOC chu khong cat
    "seq_grace": 20,         # giay cho them sau khi may ngung tra loi
    "seq_cut": "none",       # none | ups | plug | both
}


def resolve_entities(hass: HomeAssistant) -> dict:
    """Dò entity_id thật của bộ UPS. Trả về {} nếu chưa có entity nào."""
    prefix = None
    for state in hass.states.async_all("sensor"):
        eid = state.entity_id
        if eid.endswith(PROBE_SUFFIX):
            prefix = eid[len("sensor.") : -len(PROBE_SUFFIX)]
            break
    if not prefix:
        return {}
    return {
        key: f"{domain}.{prefix}{suf}" for key, (domain, suf) in SUFFIX.items()
    }


def _num(hass: HomeAssistant, entity_id: str | None):
    if not entity_id:
        return None
    st = hass.states.get(entity_id)
    if not st or st.state in ("unknown", "unavailable", "", None):
        return None
    try:
        return float(st.state)
    except (ValueError, TypeError):
        return None


async def _persistent(hass: HomeAssistant, title: str, message: str) -> None:
    await hass.services.async_call(
        "persistent_notification",
        "create",
        {"title": title, "message": message, "notification_id": f"{DOMAIN}_alert"},
        blocking=False,
    )


async def send_notification(
    hass: HomeAssistant, service: str, title: str, message: str, tag: str, color: str
) -> tuple[bool, str]:
    """Gửi thông báo, chịu được nhiều kiểu dịch vụ, luôn có đường lui.

    - Rỗng hoặc persistent_notification.* -> hiện trong HA
    - notify.<x> kiểu cũ (mobile_app_x)   -> nhận {title, message, data}
    - notify entity (HA mới)              -> notify.send_message + target
    - Lỗi bất kỳ                          -> rơi về persistent để không mất báo
    """
    deeplink = {"url": f"/{PANEL_URL}", "clickAction": f"/{PANEL_URL}"}
    extra = {
        "tag": tag,
        "channel": "UPS",
        "importance": "high",
        "color": color,
        **deeplink,
    }

    if not service or service.startswith("persistent_notification"):
        await _persistent(hass, title, message)
        return True, "Đã hiện thông báo trong HA"

    domain, _, name = service.partition(".")
    try:
        # notify.<x> kiểu cũ
        if (
            domain == "notify"
            and name
            and name != "send_message"
            and hass.services.has_service("notify", name)
        ):
            await hass.services.async_call(
                "notify",
                name,
                {"title": title, "message": message, "data": extra},
                blocking=True,
            )
            return True, f"Đã gửi qua {service}"

        # notify entity trên HA mới
        if (
            service.startswith("notify.")
            and hass.states.get(service) is not None
            and hass.services.has_service("notify", "send_message")
        ):
            await hass.services.async_call(
                "notify",
                "send_message",
                {"title": title, "message": message},
                blocking=True,
                target={"entity_id": service},
            )
            return True, f"Đã gửi tới {service}"

        raise ValueError(f"dịch vụ '{service}' không dùng được")
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("UPS: gửi thông báo qua '%s' lỗi (%s) -> dùng persistent", service, err)
        await _persistent(
            hass,
            title,
            f"{message}\n\n(Không gửi được qua '{service}'. Chọn dịch vụ khác trong tab Cài đặt.)",
        )
        return False, f"Lỗi '{service}': {err}"


class UpsAlertEngine:
    """Bám theo thay đổi trạng thái và bắn thông báo đúng lúc."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._unsub = None
        self._ents: dict = {}
        # Cờ theo TỪNG lần mất điện, reset khi có điện lại
        self._warned = False
        self._crited = False
        # Tự nhớ trạng thái nguồn thay vì tin vào old_state của HA.
        # Lý do: khi thiết bị rớt mạng/khởi động lại, entity đi qua
        # 'unavailable'. Nếu so old_state == "off" thì lần quay lại sẽ bị bỏ
        # qua trong im lặng, đúng lỗi đã gặp. None = chưa biết.
        self._last_on_batt: bool | None = None
        # Theo doi chinh mach giam sat con song khong
        self._offline_unsub = None
        self._offline_notified = False
        # Co loi cua UPS: chi bao mot lan moi lan bat co
        self._fault_notified = False
        # Pin thap trong luc dang co dien luoi
        self._lowmains_unsub = None
        self._lowmains_notified = False

    @property
    def cfg(self) -> dict:
        stored = self.hass.data.get(DOMAIN, {}).get("config") or {}
        return {**DEFAULT_CONFIG, **stored}

    def start(self) -> None:
        self.refresh_tracking()

    def refresh_tracking(self) -> None:
        """(Dò lại entity và) đăng ký theo dõi. Gọi được nhiều lần."""
        ents = resolve_entities(self.hass)
        if not ents:
            _LOGGER.debug("UPS: chưa thấy entity nào, sẽ thử lại sau")
            return
        if ents == self._ents and self._unsub:
            return

        if self._unsub:
            self._unsub()
            self._unsub = None

        self._ents = ents
        if self._last_on_batt is None:
            st = self.hass.states.get(ents["on_battery"])
            if st and st.state in ("on", "off"):
                self._last_on_batt = st.state == "on"
        # Theo doi ca dien ap: phan tram dung cho canh bao duoc suy ra tu no,
        # nen chi bam vao entity "battery" thi se bo lo nhip cap nhat.
        watch = [ents["on_battery"], ents["battery"], ents["outlet_p1"],
                 ents["fault"], ents["battery_voltage"]]
        self._unsub = async_track_state_change_event(self.hass, watch, self._on_change)
        _LOGGER.info("UPS: đang theo dõi cảnh báo trên %s", ", ".join(watch))

    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        self._cancel_offline_timer()
        self._cancel_lowmains_timer()

    def _cancel_lowmains_timer(self) -> None:
        if self._lowmains_unsub:
            self._lowmains_unsub()
            self._lowmains_unsub = None

    async def _lowmains_timeout(self, _now) -> None:
        """Pin van thap sau thoi gian an han, du dang co dien luoi -> bao."""
        self._lowmains_unsub = None
        self._lowmains_notified = True
        cfg = self.cfg
        pin, pin_tu_dien_ap, pack_volts = self._batt_pct()
        vsuffix = f" ({pack_volts:.1f} V)" if (pin_tu_dien_ap and pack_volts) else ""
        mins = int(cfg.get("batt_low_mains_after", 120))
        _LOGGER.warning("UPS: pin %s%% suot %s phut du dang co dien luoi", pin, mins)
        if not cfg.get("batt_low_mains"):
            return
        await send_notification(
            self.hass, cfg.get("service", ""),
            f"🔌 Pin UPS vẫn {pin:.0f}%{vsuffix} dù đang có điện lưới"
            if pin is not None else "🔌 Pin UPS thấp dù đang có điện lưới",
            f"Đã {mins} phút mà pin không lên. Sạc có thể không hoạt động, hoặc "
            "UPS đang chốt lỗi ắc quy. Lúc này UPS KHÔNG dự phòng được gì.",
            "ups_sac", "#ff9800",
        )

    def _cancel_offline_timer(self) -> None:
        if self._offline_unsub:
            self._offline_unsub()
            self._offline_unsub = None

    async def _offline_timeout(self, _now) -> None:
        """Mach van mat tin hieu sau thoi gian an han -> bao dong."""
        self._offline_unsub = None
        self._offline_notified = True
        cfg = self.cfg
        _LOGGER.warning("UPS: MACH GIAM SAT MAT KET NOI qua %s phut",
                        cfg.get("offline_after", 3))
        if not cfg.get("offline"):
            return
        await send_notification(
            self.hass, cfg.get("service", ""),
            "⚠️ Mất kết nối với mạch giám sát UPS",
            "Home Assistant không còn đọc được dữ liệu từ UPS, nên "
            "SẼ KHÔNG báo được nếu mất điện. Kiểm tra mạch ESP32: còn điện "
            "không, và nguồn có đang lấy từ dãy OUTPUT (không phải ổ P1) không.",
            "ups_mach", "#ff9800",
        )

    def _batt_pct(self):
        """(phan tram, co phai tu pack khong, dien ap pack).

        Uu tien con so cua BO DEM COULOMB. Phan tram cua UPS la bo dem thoi gian
        theo mo hinh chi-axit - do duoc la no di len 1% moi 143 giay bat ke dien
        ap that - nen voi pack LiFePO4 no chi la mot cai dong ho, khong phai so do.
        """
        volts = _num(self.hass, self._ents.get("battery_voltage"))
        st = self.hass.states.get(PACK_SOC_ENTITY)
        if st is not None and st.state not in ("", "unknown", "unavailable"):
            try:
                return float(st.state), True, volts
            except ValueError:
                pass
        return _num(self.hass, self._ents.get("battery")), False, volts

    def _pack_runtime(self):
        """So phut du phong tu bo dem coulomb. None neu chua tinh duoc."""
        st = self.hass.states.get(PACK_SOC_ENTITY)
        if st is None:
            return None
        try:
            val = float(st.attributes.get("runtime_phut"))
        except (TypeError, ValueError):
            return None
        return val if val > 0 else None

    @callback
    def _on_change(self, event) -> None:
        self.hass.async_create_task(self._handle(event))

    async def _handle(self, event) -> None:
        cfg = self.cfg
        if not cfg.get("enabled"):
            return

        eid = event.data.get("entity_id")
        old = event.data.get("old_state")
        new = event.data.get("new_state")

        # --- mach giam sat song hay chet ---
        # Chi theo doi tren MOT entity (on_battery) de khong bao trung.
        if eid == self._ents.get("on_battery"):
            gone = new is None or new.state in ("unknown", "unavailable")
            if gone:
                # Cho het thoi gian an han roi moi bao - rot mang chop nhoang
                # thi khong dang danh thuc nguoi dung luc nua dem.
                if self._offline_unsub is None and not self._offline_notified:
                    delay = max(1, int(cfg.get("offline_after", 3))) * 60
                    self._offline_unsub = async_call_later(
                        self.hass, delay, self._offline_timeout
                    )
                    _LOGGER.debug("UPS: mach mat tin hieu, cho %ss truoc khi bao", delay)
            else:
                self._cancel_offline_timer()
                if self._offline_notified:
                    self._offline_notified = False
                    _LOGGER.info("UPS: mach giam sat da ket noi lai")
                    if cfg.get("offline"):
                        await send_notification(
                            self.hass, cfg.get("service", ""),
                            "✅ Mạch giám sát UPS đã kết nối lại",
                            "Đã đọc lại được dữ liệu từ UPS. Cảnh báo mất điện "
                            "hoạt động bình thường trở lại.",
                            "ups_mach", "#4caf50",
                        )

        if new is None or new.state in ("unknown", "unavailable"):
            return
        old_s = old.state if old else None
        if old_s == new.state:
            return
        _LOGGER.debug("UPS: %s %s -> %s", eid, old_s, new.state)

        e = self._ents
        svc = cfg.get("service", "")

        pin, pin_tu_dien_ap, pack_volts = self._batt_pct()
        vsuffix = f" ({pack_volts:.1f} V)" if (pin_tu_dien_ap and pack_volts) else ""
        # So phut du phong cua UPS cung tinh tu mo hinh chi-axit nen sai cung
        # mot cho; dung con so cua bo dem khi co, de thong bao khong lech panel.
        runtime = self._pack_runtime()
        if runtime is None:
            runtime = _num(self.hass, e.get("runtime"))
        watt = _num(self.hass, e.get("load_power"))

        def fmt(v, unit, digits=0):
            return "–" if v is None else f"{v:.{digits}f} {unit}"

        # ------------------------------------------------------ mất điện ---
        if eid == e.get("on_battery"):
            now_on = new.state == "on"
            if self._last_on_batt is None:
                # Lần đầu biết trạng thái: ghi nhận, không báo. Tránh bắn
                # "đã có điện" ngay khi HA vừa khởi động lại.
                self._last_on_batt = now_on
                return
            if now_on == self._last_on_batt:
                return
            self._last_on_batt = now_on
            _LOGGER.info("UPS: nguồn đổi -> %s", "CHẠY PIN" if now_on else "ĐIỆN LƯỚI")

            if now_on:
                self._warned = False
                self._crited = False
                if cfg.get("outage"):
                    await send_notification(
                        self.hass, svc,
                        "⚡ Mất điện lưới",
                        f"UPS đang chạy pin. Pin {fmt(pin, '%')}, "
                        f"dự phòng khoảng {fmt(runtime, 'phút')}, tải {fmt(watt, 'W')}.",
                        "ups_nguon", "#f44336",
                    )
            else:
                self._warned = False
                self._crited = False
                if cfg.get("restore"):
                    outlet = self.hass.states.get(e.get("outlet_p1", ""))
                    them = ", ổ cắm P1 vẫn đang ngắt" if outlet and outlet.state == "off" else ""
                    await send_notification(
                        self.hass, svc,
                        "✅ Đã có điện lưới",
                        f"UPS trở lại chạy điện lưới. Pin còn {fmt(pin, '%')}{them}.",
                        "ups_nguon", "#4caf50",
                    )
            return

        # ------------------------------------------------------- pin yếu ---
        # ------------------------------------------- UPS tu bat co loi ---
        if eid == e.get("fault"):
            if new.state == "on" and not self._fault_notified:
                self._fault_notified = True
                _LOGGER.warning("UPS: bat co LOI")
                if cfg.get("fault_alert"):
                    await send_notification(
                        self.hass, svc,
                        "⚠️ UPS đang báo lỗi",
                        f"UPS vừa bật cờ lỗi. Pin {fmt(pin, '%')}, dự phòng "
                        f"{fmt(runtime, 'phút')}. Kiểm tra màn hình trên máy — "
                        "lúc này nó có thể KHÔNG dự phòng được gì.",
                        "ups_loi", "#f44336",
                    )
            elif new.state == "off" and self._fault_notified:
                self._fault_notified = False
                _LOGGER.info("UPS: da het loi")
                if cfg.get("fault_alert"):
                    await send_notification(
                        self.hass, svc,
                        "✅ UPS hết báo lỗi",
                        f"Cờ lỗi đã tắt. Pin {fmt(pin, '%')}, dự phòng "
                        f"{fmt(runtime, 'phút')}.",
                        "ups_loi", "#4caf50",
                    )
            return

        if eid in (e.get("battery"), e.get("battery_voltage")):
            on_batt = self.hass.states.get(e.get("on_battery", ""))
            on_mains = bool(on_batt) and on_batt.state == "off"
            crit_now = float(cfg.get("batt_crit_at", 25))

            # --- pin thap DU DANG CO dien luoi = sac khong len ---
            # Khong bao ngay: vua co dien lai thi pin thap la binh thuong, no
            # dang sac. Chi khi nam duoi nguong qua lau moi la co van de.
            if on_mains and pin is not None:
                if pin <= crit_now:
                    if self._lowmains_unsub is None and not self._lowmains_notified:
                        delay = max(1, int(cfg.get("batt_low_mains_after", 120))) * 60
                        self._lowmains_unsub = async_call_later(
                            self.hass, delay, self._lowmains_timeout
                        )
                        _LOGGER.debug("UPS: pin %s%% tren dien luoi, cho %ss", pin, delay)
                else:
                    self._cancel_lowmains_timer()
                    if self._lowmains_notified:
                        self._lowmains_notified = False
                        _LOGGER.info("UPS: pin da sac len tren %s%%", crit_now)
                        if cfg.get("batt_low_mains"):
                            await send_notification(
                                self.hass, svc,
                                f"✅ Pin UPS đã sạc lên {pin:.0f}%{vsuffix}",
                                f"Dự phòng khoảng {fmt(runtime, 'phút')}.",
                                "ups_sac", "#4caf50",
                            )

            if not on_batt or on_batt.state != "on" or pin is None:
                return
            # Dang chay pin thi bo dem "sac khong len" khong con y nghia
            self._cancel_lowmains_timer()

            crit_at = float(cfg.get("batt_crit_at", 25))
            warn_at = float(cfg.get("batt_warn_at", 50))

            if cfg.get("batt_crit") and pin <= crit_at and not self._crited:
                self._crited = True
                self._warned = True   # đã tới mức nguy cấp thì bỏ qua mức cảnh báo
                await send_notification(
                    self.hass, svc,
                    f"🚨 Pin UPS còn {pin:.0f}%{vsuffix} — máy tính sắp tự tắt",
                    f"Máy tính sẽ tự tắt an toàn khi chạm ngưỡng đã đặt. "
                    f"Dự phòng khoảng {fmt(runtime, 'phút')}.",
                    "ups_pin", "#f44336",
                )
            elif cfg.get("batt_warn") and pin <= warn_at and not self._warned:
                self._warned = True
                await send_notification(
                    self.hass, svc,
                    f"🔋 Pin UPS còn {pin:.0f}%{vsuffix}",
                    f"Vẫn đang mất điện. Dự phòng khoảng {fmt(runtime, 'phút')} nữa.",
                    "ups_pin", "#ff9800",
                )
            return

        # -------------------------------------------------- UPS ngắt ổ P1 ---
        if eid == e.get("outlet_p1"):
            if new.state == "off" and old_s == "on" and cfg.get("shed"):
                await send_notification(
                    self.hass, svc,
                    "🔌 UPS đã ngắt ổ cắm P1",
                    "Các thiết bị cắm ở dãy P1 vừa mất điện. UPS làm vậy để dành pin "
                    "cho tải quan trọng.",
                    "ups_o_p1", "#ff9800",
                )
