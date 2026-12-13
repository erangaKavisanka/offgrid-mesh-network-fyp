// EcoLink RF packet codec (docs/protocol.md section 3). No Arduino dependencies.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace ecolink {

constexpr uint8_t kProtocolVersion = 1;
constexpr size_t kHeaderLen = 32;
constexpr size_t kMaxPacket = 255;
constexpr size_t kMaxTextBytes = 160;
constexpr size_t kMaxNoteBytes = 60;
constexpr uint32_t kBroadcast = 0xFFFFFF;
constexpr uint16_t kNoAccuracy = 0xFFFF;

enum class PacketType : uint8_t { Text = 1, Sos = 2, Ack = 3, Beacon = 4 };
enum class AckKind : uint8_t { Delivered = 1, SosReceived = 2 };
enum class BeaconRole : uint8_t { Relay = 1, Traveller = 2 };

constexpr uint8_t kFlagAckRequested = 0x01;
constexpr uint8_t kFlagPriority = 0x02;

using Uuid = std::array<uint8_t, 16>;
using Bytes = std::vector<uint8_t>;

struct Location {
  double lat = 0;
  double lon = 0;
  std::optional<double> accuracy;  // metres
};

struct Header {
  PacketType type = PacketType::Text;
  uint8_t flags = 0;
  uint8_t hop_initial = 0;    // 0..15
  uint8_t hop_remaining = 0;  // 0..hop_initial
  uint32_t src = 0;           // 24-bit origin address
  uint32_t dst = 0;           // 24-bit destination or kBroadcast
  uint32_t last_hop = 0;      // node that made this transmission
  Uuid msg_id{};
  uint32_t seq = 0;

  uint8_t attempt() const { return (flags >> 2) & 0x03; }
  void set_attempt(uint8_t a) { flags = (flags & ~0x0C) | ((a & 0x03) << 2); }
  uint8_t hops_travelled() const { return hop_initial - hop_remaining + 1; }
};

struct TextPayload {
  uint32_t created_at = 0;  // Unix seconds
  std::optional<Location> location;
  std::string text;         // 1..160 UTF-8 bytes
};

struct SosPayload {
  uint32_t created_at = 0;
  std::optional<Location> location;
  std::optional<std::string> note;  // <= 60 UTF-8 bytes
};

struct AckPayload {
  AckKind kind = AckKind::Delivered;
  Uuid ref{};
};

struct BeaconPayload {
  BeaconRole role = BeaconRole::Relay;
  uint8_t battery = 0xFF;  // 0..100, 0xFF unknown
};

// Each encoder returns false (and leaves `out` unspecified) when a field is out of range.
bool encode_header(const Header& h, Bytes& out);  // appends 32 bytes
bool encode_text(const TextPayload& p, Bytes& out);
bool encode_sos(const SosPayload& p, Bytes& out);
void encode_ack(const AckPayload& p, Bytes& out);
void encode_beacon(const BeaconPayload& p, Bytes& out);

// Decoders return std::nullopt for anything malformed.
std::optional<Header> decode_header(const uint8_t* data, size_t len);
std::optional<TextPayload> decode_text(const uint8_t* data, size_t len);
std::optional<SosPayload> decode_sos(const uint8_t* data, size_t len);
std::optional<AckPayload> decode_ack(const uint8_t* data, size_t len);
std::optional<BeaconPayload> decode_beacon(const uint8_t* data, size_t len);

// "ECO-1A2B3C" -> 0x1A2B3C, "BROADCAST" -> kBroadcast; nullopt otherwise (or reserved).
std::optional<uint32_t> parse_node_id(const std::string& id);
std::string format_node_id(uint32_t addr);
std::optional<Uuid> parse_uuid(const std::string& s);
std::string format_uuid(const Uuid& u);
bool valid_utf8(const std::string& s);
std::string to_hex(const Bytes& b);

struct RadioSettings {
  uint8_t sf = 9;
  uint32_t bw_hz = 125000;
  uint8_t cr = 1;  // 1 = 4/5 ... 4 = 4/8
  uint16_t preamble = 8;
};

// LoRa time on air in milliseconds (Semtech SX127x datasheet formula, explicit header, CRC on).
double airtime_ms(size_t payload_len, const RadioSettings& r);

}  // namespace ecolink
