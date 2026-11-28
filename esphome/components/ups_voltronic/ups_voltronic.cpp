#include "ups_voltronic.h"
#include "esphome/core/log.h"
#include <cstdlib>
#include <cstring>

namespace esphome {
namespace ups_voltronic {

static const char *const TAG = "ups_voltronic";

// Cho toi da bao lau cho mot phan hoi. O 2400 baud, QGS (~60 ky tu) mat ~250ms
// truyen, cong thoi gian UPS xu ly -> 1.5s la rong rai.
static const uint32_t STEP_TIMEOUT_MS = 1500;

static const char *const STEP_CMD[] = {"QMOD", "QGS", "QBV", "QWS", "QSK1", "QFLAG"};

// Manual cua UPS khong ghi toc do baud. Thay vi nap lai firmware cho tung toc
// do, thiet bi tu doi va thu. 2400 dat truoc vi la chuan Megatec pho bien nhat.
static const uint32_t BAUD_CANDIDATES[] = {2400, 9600, 1200, 4800, 19200, 38400};
static const uint8_t  BAUD_COUNT = sizeof(BAUD_CANDIDATES) / sizeof(uint32_t);

// So vong doc that bai lien tiep truoc khi doi sang toc do ke tiep
static const uint8_t FAIL_ROUNDS_BEFORE_SWITCH = 2;

// Ten lenh de in log: STEP_WRITE khong nam trong STEP_CMD
const char *UpsVoltronic::cmd_name_(Step s) const {
  return (s == STEP_WRITE) ? this->pending_ : STEP_CMD[s];
}

const char *UpsVoltronic::mode_alias_(char mode) {
  switch (mode) {
    case 'P': return "PowerOn";
    case 'S': return "Standby";
    case 'Y': return "Bypass";
    case 'L': return "Line";
    case 'B': return "Battery";
    case 'T': return "BatteryTest";
    case 'F': return "Fault";
    case 'E': return "ECO";
    case 'C': return "Converter";
    case 'D': return "Shutdown";
    default:  return "Unknown";
  }
}

void UpsVoltronic::setup() {
  // Xoa rac con lai trong bo dem luc khoi dong
  while (this->available()) this->read();
  ESP_LOGCONFIG(TAG, "ups_voltronic da san sang");
}

void UpsVoltronic::dump_config() {
  ESP_LOGCONFIG(TAG, "UPS Voltronic (giao thuc PI01 qua RS-232):");
  ESP_LOGCONFIG(TAG, "  Cong suat dinh muc: %.0f W", this->rated_watts_);
  LOG_UPDATE_INTERVAL(this);
  ESP_LOGCONFIG(TAG, "  Tu quet baud: %s", this->auto_baud_ ? "BAT" : "TAT");
#ifdef USE_SWITCH
  // In ca hai cong tac ra ban cau hinh khoi dong, de con doi chieu tu xa
  // thay vi phai mo ma sinh ra moi biet chung co ton tai hay khong.
  if (this->eco_sw_)    LOG_SWITCH("  ", "ECO Mode", this->eco_sw_);
  if (this->buzzer_sw_) LOG_SWITCH("  ", "Buzzer", this->buzzer_sw_);
  if (this->power_sw_)  LOG_SWITCH("  ", "UPS Power", this->power_sw_);
#endif
}

void UpsVoltronic::try_next_baud_() {
  this->baud_index_ = (this->baud_index_ + 1) % BAUD_COUNT;
  uint32_t b = BAUD_CANDIDATES[this->baud_index_];
  this->parent_->set_baud_rate(b);
  this->parent_->load_settings(false);   // ap dung ngay, khong in lai cau hinh
  this->fail_rounds_ = 0;
  ESP_LOGW(TAG, "Khong co phan hoi -> doi sang %u baud", (unsigned) b);
}

void UpsVoltronic::send_(const char *cmd) {
  while (this->available()) this->read();   // bo phan hoi cu con sot
  this->write_str(cmd);
  this->write_byte('\r');
}

void UpsVoltronic::start_step_(Step s) {
  this->step_ = s;
  this->buf_len_ = 0;
  this->step_started_ = millis();
  if (s == STEP_WRITE)      this->send_(this->pending_);
  else if (s <= STEP_QFLAG) this->send_(STEP_CMD[s]);
}

void UpsVoltronic::update() {
  if (this->running_) {
    ESP_LOGW(TAG, "Vong doc truoc chua xong, bo qua nhip nay");
    return;
  }
  // Bat dau mot vong doc DAY DU
  this->running_ = true;
  this->mode_only_ = false;
  this->got_mode_ = false;
  this->last_mode_poll_ = millis();   // vua hoi QMOD roi, khoi hoi lai ngay
  this->got_qgs_ = false;
  this->got_qbv_ = false;
  this->has_warning_ = false;
  this->outlet_valid_ = false;
  this->start_step_(STEP_QMOD);
}

void UpsVoltronic::loop() {
  if (!this->running_) {
    // Lenh ghi duoc uu tien: nguoi dung vua bam nut, phan hoi phai tuc thi
    if (this->has_pending_) {
      this->running_ = true;
      this->write_round_ = true;
      this->mode_only_ = false;
      this->start_step_(STEP_WRITE);
      return;
    }
    // Giua hai vong day du, hoi rieng QMOD theo nhip nhanh de bat mat dien
    if (this->mode_interval_ == 0) return;
    if (millis() - this->last_mode_poll_ < this->mode_interval_) return;
    this->last_mode_poll_ = millis();
    this->running_ = true;
    this->mode_only_ = true;
    this->got_mode_ = false;
    this->start_step_(STEP_QMOD);
    return;
  }

  // Doc dan tung byte, khong chan vong lap
  while (this->available()) {
    uint8_t c;
    if (!this->read_byte(&c)) break;
    if (c == '\n') continue;
    if (c == '\r') {
      this->buf_[this->buf_len_] = '\0';
      this->handle_reply_(this->step_, this->buf_);
      this->advance_();
      return;
    }
    if (this->buf_len_ < sizeof(this->buf_) - 1) this->buf_[this->buf_len_++] = (char) c;
  }

  // Het gio cho phan hoi -> bo qua lenh nay, di tiep
  if (millis() - this->step_started_ > STEP_TIMEOUT_MS) {
    if (this->buf_len_ > 0) {
      // CO byte ve nhung khong ra khung hop le -> gan nhu chac chan SAI BAUD.
      // In ra hex de nhin duoc rac, thay vi chi bao "khong co phan hoi".
      char hex[3 * 24 + 1];
      int n = this->buf_len_ < 24 ? this->buf_len_ : 24;
      for (int i = 0; i < n; i++) sprintf(hex + i * 3, "%02X ", (uint8_t) this->buf_[i]);
      hex[n * 3] = 0;   // ket thuc chuoi, khong can escape
      ESP_LOGW(TAG, "'%s': nhan %u byte nhung khong thanh khung -> SAI BAUD. Hex: %s",
               cmd_name_(this->step_), (unsigned) this->buf_len_, hex);
    } else {
      // KHONG co byte nao -> van de o duong day, khong phai baud
      ESP_LOGW(TAG, "'%s': KHONG nhan duoc byte nao -> loi duong day "
                    "(dao tx_pin/rx_pin, kiem cap null-modem, VCC 3.3V)",
               cmd_name_(this->step_));
    }
    this->advance_();
  }
}

// Tach chuoi theo dau cach, bo qua cac dau cach lien tiep
static int split_fields(char *buf, char *fields[], int max_fields) {
  int count = 0;
  char *p = buf;
  while (*p && count < max_fields) {
    while (*p == ' ') p++;
    if (!*p) break;
    fields[count++] = p;
    while (*p && *p != ' ') p++;
    if (*p) *p++ = '\0';
  }
  return count;
}

void UpsVoltronic::handle_reply_(Step s, const char *reply) {
  if (reply[0] != '(') {
    ESP_LOGW(TAG, "'%s' tra ve khong hop le: '%s'", cmd_name_(s), reply);
    return;
  }
  // Nhan duoc mot khung bat dau bang '(' nghia la toc do dang dung
  if (this->auto_baud_ && !this->baud_locked_) {
    this->baud_locked_ = true;
    ESP_LOGI(TAG, "DA CHOT %u baud - UPS tra loi hop le",
             (unsigned) BAUD_CANDIDATES[this->baud_index_]);
  }

  if (strncmp(reply, "(NAK", 4) == 0) {
    ESP_LOGW(TAG, "'%s' bi tu choi (NAK)", cmd_name_(s));
    return;
  }

  char tmp[160];
  strncpy(tmp, reply + 1, sizeof(tmp) - 1);
  tmp[sizeof(tmp) - 1] = '\0';

  switch (s) {
    case STEP_QMOD:
      this->mode_ = tmp[0];
      this->got_mode_ = true;
      break;

    case STEP_QFLAG:
      this->parse_flags_(tmp);
      break;

    case STEP_WRITE:
      // '(ACK' da duoc loc o tren; toi day nghia la may chap nhan.
      ESP_LOGI(TAG, "Lenh '%s' duoc chap nhan", this->pending_);
      break;

    case STEP_QGS: {
      // InV InHz OutV OutHz OutA Load% BUS+ BUS- BattV BattCell TempC StatusBits
      char *f[16];
      int n = split_fields(tmp, f, 16);
      if (n < 12) { ESP_LOGW(TAG, "QGS chi co %d truong, can 12", n); break; }
      this->in_v_     = atof(f[0]);
      this->in_hz_    = atof(f[1]);
      this->out_v_    = atof(f[2]);
      this->out_hz_   = atof(f[3]);
      this->out_a_    = atof(f[4]);
      this->load_pct_ = atoi(f[5]);
      this->batt_v_   = atof(f[8]);
      // f[9] la dien ap tung cell, may nay tra "---.-" nen bo qua
      this->temp_c_   = atof(f[10]);
      this->got_qgs_  = true;
      break;
    }

    case STEP_QBV: {
      // BattV SoBinh SoPack DungLuong% SoPhutConLai
      char *f[8];
      int n = split_fields(tmp, f, 8);
      if (n < 5) { ESP_LOGW(TAG, "QBV chi co %d truong, can 5", n); break; }
      this->batt_pct_    = atoi(f[3]);
      this->runtime_min_ = atoi(f[4]);
      this->got_qbv_     = true;
      break;
    }

    case STEP_QWS:
      // 64 ky tu 0/1. Toan '0' = khong canh bao.
      for (const char *p = tmp; *p; p++) {
        if (*p == '1') { this->has_warning_ = true; break; }
      }
      break;

    case STEP_QSK1:
      // O cam lap trinh P1: '1' dang bat / '0' dang tat.
      // UPS TU NGAT o nay sau mot khoang chay pin (tinh nang shed tai).
      if (tmp[0] == '1') { this->outlet_on_ = true;  this->outlet_valid_ = true; }
      else if (tmp[0] == '0') { this->outlet_on_ = false; this->outlet_valid_ = true; }
      break;

    default:
      break;
  }
}

// Di buoc ke tiep. Ba kieu vong khac nhau nen gom vao day, tranh lap logic
// o ca duong thanh cong lan duong het gio - truoc day lap 2 cho va de lech.
void UpsVoltronic::advance_() {
  if (this->mode_only_) { this->finish_round_(); return; }

  Step next;
  if (this->write_round_) {
    // Ghi xong -> doc QMOD roi QFLAG de xac minh. Can ca hai vi lenh ghi co the
    // doi CO thiet bi (PEE/PDA -> QFLAG) hoac doi CHE DO may (SON/SOFF -> QMOD).
    if (this->step_ == STEP_WRITE)       next = STEP_QMOD;
    else if (this->step_ == STEP_QMOD)   next = STEP_QFLAG;
    else                                 next = STEP_DONE;
  } else {
    next = static_cast<Step>(this->step_ + 1);
    if (next > STEP_QFLAG) next = STEP_DONE;   // bo qua STEP_WRITE trong vong thuong
  }
  if (next >= STEP_DONE) this->finish_round_();
  else                   this->start_step_(next);
}

void UpsVoltronic::queue_cmd(const char *cmd) {
  strncpy(this->pending_, cmd, sizeof(this->pending_) - 1);
  this->pending_[sizeof(this->pending_) - 1] = 0;
  this->has_pending_ = true;
  ESP_LOGI(TAG, "Xep hang lenh: %s", this->pending_);
}

void UpsVoltronic::queue_flag(char flag, bool on) {
  this->pending_[0] = 'P';
  this->pending_[1] = on ? 'E' : 'D';
  // PHAI viet HOA. QFLAG TRA VE chu thuong ('...e...a...') nhung lenh ghi chi
  // duoc chap nhan khi chu HOA: 'PEE', 'PDA'. Gui chu thuong -> UPS tra (NAK.
  // Day chinh la ly do 'PEa'/'PDa' ghi trong README truoc day deu that bai.
  this->pending_[2] = (flag >= 'a' && flag <= 'z') ? (char) (flag - 32) : flag;
  this->pending_[3] = 0;
  this->has_pending_ = true;
  ESP_LOGI(TAG, "Xep hang lenh ghi co: %s", this->pending_);
}

// QFLAG tra '(E<dang bat>D<dang tat>'. Doc theo NHOM chu khong theo vi tri,
// vi thu tu chu cai thay doi giua cac lan doc.
void UpsVoltronic::parse_flags_(const char *reply) {
  const char *d = strchr(reply, 'D');
  if (reply[0] != 'E' || d == nullptr) {
    ESP_LOGW(TAG, "QFLAG khong dung dinh dang: '%s'", reply);
    return;
  }
  size_t on_len = d - reply - 1;          // cac chu giua 'E' va 'D'
  this->eco_on_    = memchr(reply + 1, 'e', on_len) != nullptr;
  this->buzzer_on_ = memchr(reply + 1, 'a', on_len) != nullptr;
  this->autooff_on_ = memchr(reply + 1, 'g', on_len) != nullptr;
  this->got_flags_ = true;
#ifdef USE_TEXT_SENSOR
  // Day ca chuoi len HA: xem duoc MOI co, khong phai doan tu hanh vi.
  if (this->flags_text_) this->flags_text_->publish_state(reply);
#endif
  this->publish_flags_();
}

void UpsVoltronic::publish_flags_() {
#ifdef USE_SWITCH
  if (this->eco_sw_)    this->eco_sw_->publish_state(this->eco_on_);
  if (this->buzzer_sw_) this->buzzer_sw_->publish_state(this->buzzer_on_);
  if (this->autooff_sw_) this->autooff_sw_->publish_state(this->autooff_on_);
#endif
}

void UpsVoltronic::finish_round_() {
  if (this->mode_only_) this->publish_mode_();
  else                  this->publish_all_();
  this->running_ = false;
  this->mode_only_ = false;
  if (this->write_round_) {
    this->write_round_ = false;
    this->has_pending_ = false;
  }
  this->step_ = STEP_DONE;
}

// Vong hoi nhanh: chi co QMOD nen chi day nhung gi QMOD biet.
// KHONG dung vao fail_rounds_/auto-baud - viec do de vong day du lo, tranh
// chuyen vong nhanh that bai lam doi baud lien tuc.
void UpsVoltronic::publish_mode_() {
  if (!this->got_mode_) return;
#ifdef USE_SWITCH
  // 'S' = Standby: may da tat, khong co dien ra. Moi che do khac deu la dang bat.
  if (this->power_sw_) this->power_sw_->publish_state(this->mode_ != 'S');
#endif
  // Hoi moi giay nhung chi DAY khi mode thuc su doi. Text sensor cua ESPHome
  // goi notify_frontend_() vo dieu kien, khong tu loc trung -> khong loc o day
  // thi moi giay lai ban mot ban tin API vo ich.
  // Vong day du (10s) van day dinh ky nen HA khong bao gio bi treo so cu.
  if (this->mode_ == this->last_pub_mode_) return;
  this->last_pub_mode_ = this->mode_;
#ifdef USE_BINARY_SENSOR
  if (this->on_battery_) this->on_battery_->publish_state(this->mode_ == 'B');
#endif
#ifdef USE_TEXT_SENSOR
  if (this->status_) this->status_->publish_state(mode_alias_(this->mode_));
#endif
}

void UpsVoltronic::publish_all_() {
  if (!this->got_qgs_ && !this->got_qbv_) {
    ESP_LOGW(TAG, "Khong doc duoc gi trong vong nay - bo qua, khong day so cu len HA");
    if (this->auto_baud_ && !this->baud_locked_) {
      if (++this->fail_rounds_ >= FAIL_ROUNDS_BEFORE_SWITCH) this->try_next_baud_();
    }
    return;
  }
  this->fail_rounds_ = 0;

#ifdef USE_SENSOR
  if (this->got_qgs_) {
    if (this->input_voltage_)     this->input_voltage_->publish_state(this->in_v_);
    if (this->input_frequency_)   this->input_frequency_->publish_state(this->in_hz_);
    if (this->output_voltage_)    this->output_voltage_->publish_state(this->out_v_);
    if (this->output_frequency_)  this->output_frequency_->publish_state(this->out_hz_);
    if (this->output_current_)    this->output_current_->publish_state(this->out_a_);
    if (this->load_)              this->load_->publish_state(this->load_pct_);
    if (this->load_power_)
      this->load_power_->publish_state(this->rated_watts_ * this->load_pct_ / 100.0f);
    if (this->battery_voltage_)   this->battery_voltage_->publish_state(this->batt_v_);
    if (this->temperature_)       this->temperature_->publish_state(this->temp_c_);
  }
  if (this->got_qbv_) {
    if (this->battery_level_) this->battery_level_->publish_state(this->batt_pct_);
    if (this->runtime_)       this->runtime_->publish_state(this->runtime_min_);
  }
#endif
#ifdef USE_SWITCH
  if (this->power_sw_) this->power_sw_->publish_state(this->mode_ != 'S');
#endif
#ifdef USE_BINARY_SENSOR
  if (this->on_battery_) this->on_battery_->publish_state(this->mode_ == 'B');
  if (this->fault_)      this->fault_->publish_state(this->has_warning_);
  if (this->outlet_p1_ && this->outlet_valid_) this->outlet_p1_->publish_state(this->outlet_on_);
#endif
#ifdef USE_TEXT_SENSOR
  if (this->status_) this->status_->publish_state(mode_alias_(this->mode_));
#endif
  this->last_pub_mode_ = this->mode_;
}

}  // namespace ups_voltronic
}  // namespace esphome
