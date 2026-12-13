// Type-checks src/radio_lora.cpp against RadioLib 8.0.0 on the host (no hardware, not run).
#include "../../src/radio_lora.h"
struct StubHal : RadioLibHal {
  StubHal() : RadioLibHal(0, 1, 0, 1, 1, 2) {}
  void pinMode(uint32_t, uint32_t) override {}
  void digitalWrite(uint32_t, uint32_t) override {}
  uint32_t digitalRead(uint32_t) override { return 0; }
  void attachInterrupt(uint32_t, void (*)(void), uint32_t) override {}
  void detachInterrupt(uint32_t) override {}
  void delay(RadioLibTime_t) override {}
  void delayMicroseconds(RadioLibTime_t) override {}
  RadioLibTime_t millis() override { return 0; }
  RadioLibTime_t micros() override { return 0; }
  long pulseIn(uint32_t, uint32_t, RadioLibTime_t) override { return 0; }
  int16_t spiBegin() override { return 0; }
  void spiBeginTransaction() override {}
  int16_t spiTransfer(uint8_t*, size_t, uint8_t*) override { return 0; }
  void spiEndTransaction() override {}
  int16_t spiEnd() override { return 0; }
};
int main() {
  StubHal hal;
  LoraRadio radio(new Module(&hal, 7, 1, 10, RADIOLIB_NC));
  (void)radio;
}
