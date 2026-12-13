// LoRa radio wrapper over RadioLib 8 (SX1278 or SX1262, chosen in board_config.h).
#pragma once

#include <RadioLib.h>

#include <cstdint>
#include <vector>

struct LoraSettings {
  float frequency_mhz = 433.0f;
  uint8_t spreading_factor = 9;
  uint32_t bandwidth_hz = 125000;
  uint8_t coding_rate = 5;  // 4/5 (RadioLib counts the denominator)
  int8_t power_dbm = 10;
  uint8_t sync_word = 0x12;  // private networks
  uint16_t preamble = 8;
  float tcxo_volts = 0;      // SX1262 modules with a TCXO (e.g. 1.8); 0 = none
  bool dio2_rf_switch = false;  // SX1262 modules whose RF switch is driven by DIO2
};

class LoraRadio {
 public:
  explicit LoraRadio(Module* module);

  // Returns RadioLib's status code (RADIOLIB_ERR_NONE on success).
  int16_t begin(const LoraSettings& s);
  // Transmit one packet (blocks for its airtime), then listen again.
  bool send(const uint8_t* data, size_t len);
  // Channel-activity detection: true if a LoRa preamble is on the air right now.
  bool channel_busy();
  // A received packet, if one arrived since the last call. Bad-CRC packets are dropped.
  bool poll(std::vector<uint8_t>& out, int& rssi, float& snr);

  int16_t last_error() const { return last_error_; }

 private:
  static void on_irq();
  static volatile bool irq_;
#if defined(ECOLINK_RADIO_SX1262)
  SX1262 chip_;
#else
  SX1278 chip_;
#endif
  int16_t last_error_ = RADIOLIB_ERR_NONE;
};
