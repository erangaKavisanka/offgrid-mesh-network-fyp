#include "radio_lora.h"

#include <cmath>

volatile bool LoraRadio::irq_ = false;

LoraRadio::LoraRadio(Module* module) : chip_(module) {}

void LoraRadio::on_irq() { irq_ = true; }

int16_t LoraRadio::begin(const LoraSettings& s) {
  ConfigLoRa_t c;
  c.frequency = static_cast<uint32_t>(std::lround(s.frequency_mhz * 1e6));
  c.bandwidth = s.bandwidth_hz;
  c.spreadingFactor = s.spreading_factor;
  c.codingRate = s.coding_rate;
  c.syncWord = s.sync_word;
  c.power = s.power_dbm;
  c.preambleLength = s.preamble;
#if defined(ECOLINK_RADIO_SX1262)
  // Read by begin(); RadioLib falls back to the crystal if the TCXO does not start.
  const float v = s.tcxo_volts;
  chip_.tcxoVoltage = v <= 0      ? VoltageNone
                      : v < 1.65f ? Voltage1V6
                      : v < 1.75f ? Voltage1V7
                      : v < 2.0f  ? Voltage1V8
                      : v < 2.3f  ? Voltage2V2
                      : v < 2.55f ? Voltage2V4
                      : v < 2.85f ? Voltage2V7
                                  : Voltage3V0;
#endif
  last_error_ = chip_.begin(c);
  if (last_error_ != RADIOLIB_ERR_NONE) return last_error_;
#if defined(ECOLINK_RADIO_SX1262)
  if (s.dio2_rf_switch) chip_.setDio2AsRfSwitch(true);
  chip_.setCRC(2);
#else
  chip_.setCRC(true);
#endif
  chip_.setIrqAction(on_irq);
  last_error_ = chip_.startReceive();
  return last_error_;
}

bool LoraRadio::send(const uint8_t* data, size_t len) {
  last_error_ = chip_.transmit(data, len);
  irq_ = false;  // the TX-done interrupt is not a received packet
  chip_.startReceive();
  return last_error_ == RADIOLIB_ERR_NONE;
}

bool LoraRadio::channel_busy() {
  const int16_t r = chip_.scanChannel();
  irq_ = false;
  chip_.startReceive();
  return r == RADIOLIB_LORA_DETECTED;
}

bool LoraRadio::poll(std::vector<uint8_t>& out, int& rssi, float& snr) {
  if (!irq_) return false;
  irq_ = false;
  const size_t len = chip_.getPacketLength();
  out.resize(len);
  last_error_ = chip_.readData(out.data(), len);
  rssi = static_cast<int>(std::lround(chip_.getRSSI()));
  snr = chip_.getSNR();
  chip_.startReceive();
  return last_error_ == RADIOLIB_ERR_NONE && len > 0;
}
