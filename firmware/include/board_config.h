// Board wiring and radio settings. EDIT THE PINS TO MATCH YOUR WIRING before flashing.
// Nothing here has been tested on hardware yet.
#pragma once

// ---- LoRa module pins (ESP32-C3 GPIO numbers) ------------------------------------------
// Default: an ESP32-C3 "SuperMini"-style board + RA-02 (SX1278). Avoids GPIO18/19 (native
// USB) and the strapping pins 2, 8, 9.
#ifndef PIN_LORA_SCK
#define PIN_LORA_SCK 4
#endif
#ifndef PIN_LORA_MISO
#define PIN_LORA_MISO 5
#endif
#ifndef PIN_LORA_MOSI
#define PIN_LORA_MOSI 6
#endif
#ifndef PIN_LORA_NSS
#define PIN_LORA_NSS 7
#endif
#ifndef PIN_LORA_RST
#define PIN_LORA_RST 10
#endif
// SX1278: DIO0 (packet done). SX1262: DIO1.
#ifndef PIN_LORA_IRQ
#define PIN_LORA_IRQ 1
#endif
// SX1262 only: BUSY. Leave -1 for SX1278.
#ifndef PIN_LORA_BUSY
#define PIN_LORA_BUSY -1
#endif

// ---- Radio settings ---------------------------------------------------------------------
// The band must be the one the regulator (TRCSL) allows and the module supports:
// RA-02 (SX1278) = 433 MHz only. See docs/hardware-integration.md.
#ifndef ECOLINK_FREQ_MHZ
#define ECOLINK_FREQ_MHZ 433.0f
#endif
#ifndef ECOLINK_SF
#define ECOLINK_SF 9
#endif
#ifndef ECOLINK_BW_HZ
#define ECOLINK_BW_HZ 125000
#endif
// Low default power: the node is powered from the phone. Raise only within the legal limit.
#ifndef ECOLINK_TX_DBM
#define ECOLINK_TX_DBM 10
#endif
// Share of airtime per hour, per mille (100 = 10 %). Set from the band's rule once known.
#ifndef ECOLINK_DUTY_PERMILLE
#define ECOLINK_DUTY_PERMILLE 100
#endif
#ifndef ECOLINK_TCXO_VOLTS
#define ECOLINK_TCXO_VOLTS 0
#endif
#ifndef ECOLINK_DIO2_RF_SWITCH
#define ECOLINK_DIO2_RF_SWITCH 0
#endif

#define ECOLINK_FIRMWARE_VERSION "0.1.0"
#define ECOLINK_SERIAL_BAUD 115200
