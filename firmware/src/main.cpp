// EcoLink node: Arduino-ESP32 glue around the hardware-independent core in lib/ecolink_core.
// USB serial (to the phone or a laptop) + LoRa radio + flash storage for the attached phone ID.
#include <Arduino.h>
#include <Preferences.h>
#include <SPI.h>
#include <esp_random.h>
#include <esp_timer.h>

#include "board_config.h"
#include "node.h"
#include "radio_lora.h"

using ecolink::Node;
using ecolink::NodeConfig;

namespace {

Preferences prefs;
LoraRadio radio(new Module(PIN_LORA_NSS, PIN_LORA_IRQ, PIN_LORA_RST,
                           PIN_LORA_BUSY < 0 ? RADIOLIB_NC : PIN_LORA_BUSY));
bool radio_ok = false;

class EspPlatform : public ecolink::Platform {
 public:
  uint64_t now_us() override { return static_cast<uint64_t>(esp_timer_get_time()); }
  uint32_t random32() override { return esp_random(); }
  void usb_write_line(const std::string& line) override {
    Serial.write(reinterpret_cast<const uint8_t*>(line.data()), line.size());
    Serial.write('\n');
  }
  bool radio_send(const ecolink::Bytes& p) override {
    return radio_ok && radio.send(p.data(), p.size());
  }
  bool channel_busy() override { return radio_ok && radio.channel_busy(); }
  bool usb_connected() override {
#if ARDUINO_USB_CDC_ON_BOOT
    return static_cast<bool>(Serial);  // native USB: true while a host has the port open
#else
    return true;  // USB-UART bridge: cannot tell
#endif
  }
  void save_phone_addr(uint32_t addr) override { prefs.putUInt("phone", addr); }
};

EspPlatform platform;
Node* node = nullptr;
std::string line;
bool overflow = false;

uint32_t address_from_mac() {
  const uint64_t mac = ESP.getEfuseMac();
  uint32_t a = static_cast<uint32_t>(mac >> 24) & 0xFFFFFF;  // last three bytes of the MAC
  if (a == 0 || a == ecolink::kBroadcast) a = 0x00EC01;
  return a;
}

// Lines starting with '!' are commands for a person at a serial monitor; the app never sends them.
void command(const std::string& c) {
  char out[200];
  if (c == "!stats") {
    const auto& s = node->stats();
    std::snprintf(out, sizeof out,
                  "STATS tx=%lu rx=%lu rx_bad=%lu relayed=%lu relay_cancelled=%lu dup=%lu "
                  "dropped_airtime=%lu usb_in=%lu usb_bad=%lu radio=%s",
                  (unsigned long)s.tx, (unsigned long)s.rx, (unsigned long)s.rx_bad,
                  (unsigned long)s.relayed, (unsigned long)s.relay_cancelled,
                  (unsigned long)s.duplicates, (unsigned long)s.dropped_airtime,
                  (unsigned long)s.usb_in, (unsigned long)s.usb_bad, radio_ok ? "ok" : "FAULT");
    platform.usb_write_line(out);
  } else if (c == "!id") {
    platform.usb_write_line("ID own=" + ecolink::format_node_id(address_from_mac()) +
                            " rf=" + ecolink::format_node_id(node->rf_addr()));
  } else if (c == "!forget-phone") {
    prefs.remove("phone");
    platform.usb_write_line("Phone forgotten; restarting");
    delay(100);
    ESP.restart();
  } else if (c == "!reboot") {
    ESP.restart();
  } else {
    platform.usb_write_line("Commands: !stats !id !forget-phone !reboot");
  }
}

}  // namespace

void setup() {
  Serial.begin(ECOLINK_SERIAL_BAUD);
#if ARDUINO_USB_CDC_ON_BOOT
  Serial.setTxTimeoutMs(0);  // never block when no phone is attached
#endif
  delay(300);
  prefs.begin("ecolink", false);

  SPI.begin(PIN_LORA_SCK, PIN_LORA_MISO, PIN_LORA_MOSI, PIN_LORA_NSS);
  LoraSettings rs;
  rs.frequency_mhz = ECOLINK_FREQ_MHZ;
  rs.spreading_factor = ECOLINK_SF;
  rs.bandwidth_hz = ECOLINK_BW_HZ;
  rs.power_dbm = ECOLINK_TX_DBM;
  rs.tcxo_volts = ECOLINK_TCXO_VOLTS;
  rs.dio2_rf_switch = ECOLINK_DIO2_RF_SWITCH;
  const int16_t err = radio.begin(rs);
  radio_ok = err == RADIOLIB_ERR_NONE;
  if (!radio_ok) Serial.printf("RADIO FAULT: RadioLib error %d - check wiring and pins\n", err);

  NodeConfig cfg;
  cfg.own_addr = address_from_mac();
  cfg.name = "EcoLink " + ecolink::format_node_id(cfg.own_addr).substr(4);
  cfg.firmware = ECOLINK_FIRMWARE_VERSION;
  cfg.radio.sf = ECOLINK_SF;
  cfg.radio.bw_hz = ECOLINK_BW_HZ;
  cfg.duty_cycle_permille = ECOLINK_DUTY_PERMILLE;
  cfg.phone_addr = prefs.getUInt("phone", 0);
  node = new Node(platform, cfg);
  Serial.printf("LoRa %.1f MHz SF%d BW%lu %d dBm, radio %s\n", ECOLINK_FREQ_MHZ, ECOLINK_SF,
                (unsigned long)ECOLINK_BW_HZ, ECOLINK_TX_DBM, radio_ok ? "ok" : "FAULT");
  node->begin();
}

void loop() {
  while (Serial.available()) {
    const char ch = static_cast<char>(Serial.read());
    if (ch == '\n') {
      if (!overflow) {
        if (!line.empty() && line[0] == '!') {
          while (!line.empty() && line.back() == '\r') line.pop_back();
          command(line);
        } else {
          node->on_usb_line(line);
        }
      }
      line.clear();
      overflow = false;
    } else if (line.size() < 600) {
      line += ch;
    } else {
      overflow = true;  // over-long line: dropped when its newline arrives
    }
  }

  std::vector<uint8_t> packet;
  int rssi;
  float snr;
  if (radio_ok && radio.poll(packet, rssi, snr)) node->on_radio_packet(packet, rssi, snr);

  node->tick();
  delay(1);
}
