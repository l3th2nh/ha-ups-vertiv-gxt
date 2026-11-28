// ============================================================================
//  ups_voltronic — doc UPS Vertiv/Liebert GXT (va cac UPS Voltronic/Megatec
//  cung ho) qua RS-232, cho ESPHome.
//
//  Giao thuc PI01, da do va kiem chung thuc te tren GXT-3000MTPLUS230:
//    - Lenh la ASCII thuan + CR, KHONG kem CRC (kem CRC bi tra ve NAK)
//    - Phan hoi bat dau bang '(' va ket thuc bang CR
//    - Lenh ghi tra '(ACK' khi chap nhan, '(NAK' khi tu choi
//
//  KHONG chan vong lap: moi lenh gui xong thi doc dan tung byte qua loop(),
//  het lenh nay moi sang lenh khac. O 2400 baud mot phan hoi mat ~250ms nen
//  neu cho dong bo ca 5 lenh se chan ~2 giay, du de ESPHome canh bao.
//
//  CANH BAO: KHONG gui cac lenh sau khi dang van hanh binh thuong
//    T / T<nn>          -> kich hoat kiem tra pin (chuyen tai sang pin)
//    S<nn> / S<nn>R<mm> -> HEN GIO TAT UPS, cat dien toan bo tai
// ============================================================================
#pragma once

#include "esphome/core/component.h"
#include "esphome/components/uart/uart.h"
#ifdef USE_SENSOR
#include "esphome/components/sensor/sensor.h"
#endif
#ifdef USE_BINARY_SENSOR
#include "esphome/components/binary_sensor/binary_sensor.h"
#endif
#ifdef USE_TEXT_SENSOR
#include "esphome/components/text_sensor/text_sensor.h"
#endif
#ifdef USE_SWITCH
#include "esphome/components/switch/switch.h"
#endif

namespace esphome {
namespace ups_voltronic {

class UpsVoltronic : public PollingComponent, public uart::UARTDevice {
 public:
  void setup() override;
  void loop() override;
  void update() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::DATA; }

  void set_rated_watts(float w) { this->rated_watts_ = w; }
  void set_auto_baud(bool on) { this->auto_baud_ = on; }
  // Nhip hoi RIENG cho QMOD. QMOD chi tra ve 3 byte nen hoi day duoc ma van
  // nhe hon nhieu so voi ca bo lenh -> bat mat dien nhanh hon han.
  void set_mode_interval(uint32_t ms) { this->mode_interval_ = ms; }

#ifdef USE_SENSOR
  void set_battery_level(sensor::Sensor *s) { battery_level_ = s; }
  void set_runtime(sensor::Sensor *s) { runtime_ = s; }
  void set_load(sensor::Sensor *s) { load_ = s; }
  void set_load_power(sensor::Sensor *s) { load_power_ = s; }
  void set_input_voltage(sensor::Sensor *s) { input_voltage_ = s; }
  void set_output_voltage(sensor::Sensor *s) { output_voltage_ = s; }
  void set_battery_voltage(sensor::Sensor *s) { battery_voltage_ = s; }
  void set_input_frequency(sensor::Sensor *s) { input_frequency_ = s; }
  void set_output_frequency(sensor::Sensor *s) { output_frequency_ = s; }
  void set_output_current(sensor::Sensor *s) { output_current_ = s; }
  void set_temperature(sensor::Sensor *s) { temperature_ = s; }
#endif
#ifdef USE_BINARY_SENSOR
  void set_on_battery(binary_sensor::BinarySensor *s) { on_battery_ = s; }
  void set_fault(binary_sensor::BinarySensor *s) { fault_ = s; }
  void set_outlet_p1(binary_sensor::BinarySensor *s) { outlet_p1_ = s; }
#endif
#ifdef USE_TEXT_SENSOR
  void set_status(text_sensor::TextSensor *s) { status_ = s; }
#endif
#ifdef USE_SWITCH
  void set_eco_switch(switch_::Switch *s) { eco_sw_ = s; }
  void set_buzzer_switch(switch_::Switch *s) { buzzer_sw_ = s; }
  void set_autooff_switch(switch_::Switch *s) { autooff_sw_ = s; }
  void set_flags_text(text_sensor::TextSensor *s) { flags_text_ = s; }
  void set_power_switch(switch_::Switch *s) { power_sw_ = s; }
#endif

  /// Xep hang mot lenh ghi co (PEx / PDx). Gui o khe ranh giua hai vong doc,
  /// KHONG chen ngang luc dang cho phan hoi - lam vay se lam hong khung dang doc.
  void queue_flag(char flag, bool on);
  /// Xep hang mot lenh tho bat ky (vi du "SON", "SOFF"). Cung duong di voi
  /// queue_flag: chi gui o khe ranh giua hai vong doc.
  void queue_cmd(const char *cmd);

 protected:
  // Trinh tu lenh chay tuan tu, moi vong update() bat dau lai tu dau
  enum Step : uint8_t {
    STEP_QMOD = 0, STEP_QGS, STEP_QBV, STEP_QWS, STEP_QSK1, STEP_QFLAG,
    STEP_WRITE,        // gui lenh ghi dang xep hang (noi dung o pending_)
    STEP_DONE
  };

  void start_step_(Step s);
  void try_next_baud_();
  void send_(const char *cmd);
  void handle_reply_(Step s, const char *reply);
  void publish_all_();
  void publish_mode_();     // chi day status + on_battery (vong hoi nhanh)
  void advance_();
  const char *cmd_name_(Step s) const;
  void parse_flags_(const char *reply);
  void publish_flags_();
  void finish_round_();
  static const char *mode_alias_(char mode);

  float rated_watts_{2400.0f};

  // Tu quet toc do baud: manual cua UPS khong ghi toc do, nen thay vi nap lai
  // firmware cho tung toc do, de thiet bi tu doi va thu. Chot lai khi nhan duoc
  // mot khung hop le (bat dau bang '(').
  bool     auto_baud_{true};
  bool     baud_locked_{false};
  uint8_t  baud_index_{0};
  uint8_t  fail_rounds_{0};

  uint32_t mode_interval_{1000};
  uint32_t last_mode_poll_{0};
  bool     mode_only_{false};
  bool     got_mode_{false};
  char     last_pub_mode_{0};   // loc trung: vong nhanh chi day khi mode DOI

  // --- co thiet bi, doc tu QFLAG: '(E<dang bat>D<dang tat>' ---
  bool     got_flags_{false};
  bool     eco_on_{false};
  bool     buzzer_on_{false};
  // Co `g`: UPS TU TAT khi dang chay pin ma tai qua nho. Chinh no lam UPS
  // tat sau vai giay moi lan mat dien, du ac quy con day.
  bool     autooff_on_{false};

  // --- hang doi lenh ghi (chi can mot cho: nguoi dung bam rat thua) ---
  char     pending_[8]{0};
  bool     has_pending_{false};
  bool     write_round_{false};

  bool     running_{false};
  Step     step_{STEP_DONE};
  uint32_t step_started_{0};
  char     buf_[160];
  uint8_t  buf_len_{0};

  // Gia tri doc duoc trong mot vong
  char  mode_{'?'};
  float in_v_{NAN}, in_hz_{NAN}, out_v_{NAN}, out_hz_{NAN}, out_a_{NAN};
  int   load_pct_{0};
  float batt_v_{NAN}, temp_c_{NAN};
  int   batt_pct_{0}, runtime_min_{0};
  bool  has_warning_{false};
  bool  outlet_on_{false}, outlet_valid_{false};
  bool  got_qgs_{false}, got_qbv_{false};

#ifdef USE_SENSOR
  sensor::Sensor *battery_level_{nullptr};
  sensor::Sensor *runtime_{nullptr};
  sensor::Sensor *load_{nullptr};
  sensor::Sensor *load_power_{nullptr};
  sensor::Sensor *input_voltage_{nullptr};
  sensor::Sensor *output_voltage_{nullptr};
  sensor::Sensor *battery_voltage_{nullptr};
  sensor::Sensor *input_frequency_{nullptr};
  sensor::Sensor *output_frequency_{nullptr};
  sensor::Sensor *output_current_{nullptr};
  sensor::Sensor *temperature_{nullptr};
#endif
#ifdef USE_BINARY_SENSOR
  binary_sensor::BinarySensor *on_battery_{nullptr};
  binary_sensor::BinarySensor *fault_{nullptr};
  binary_sensor::BinarySensor *outlet_p1_{nullptr};
#endif
#ifdef USE_TEXT_SENSOR
  text_sensor::TextSensor *status_{nullptr};
  // Nguyen chuoi QFLAG. Truoc day ca 64 bit bi vut di, chi giu 2 co -
  // nen moi lan may hanh xu la thi khong co gi de lan.
  text_sensor::TextSensor *flags_text_{nullptr};
#endif
#ifdef USE_SWITCH
  switch_::Switch *eco_sw_{nullptr};
  switch_::Switch *buzzer_sw_{nullptr};
  switch_::Switch *autooff_sw_{nullptr};
  switch_::Switch *power_sw_{nullptr};
#endif
};

#ifdef USE_SWITCH
/// Cong tac co thiet bi. Bam -> xep hang lenh, KHONG doi trang thai ngay:
/// trang thai that chi duoc cong bo sau khi QFLAG xac nhan may da nhan.
class UpsFlagSwitch : public switch_::Switch, public Parented<UpsVoltronic> {
 public:
  void set_flag(char f) { this->flag_ = f; }

 protected:
  void write_state(bool state) override { this->parent_->queue_flag(this->flag_, state); }
  char flag_{0};
};

/// Cong tac BAT/TAT ca may. Trang thai doc tu QMOD: 'S' (Standby) = dang tat.
/// CANH BAO: tat may cat dien TOAN BO tai. Neu chinh mach ESP32 lay dien tu UPS
/// thi no chet theo va khong con duong nao gui 'SON' de bat lai.
class UpsPowerSwitch : public switch_::Switch, public Parented<UpsVoltronic> {
 protected:
  void write_state(bool state) override { this->parent_->queue_cmd(state ? "SON" : "SOFF"); }
};
#endif

}  // namespace ups_voltronic
}  // namespace esphome
