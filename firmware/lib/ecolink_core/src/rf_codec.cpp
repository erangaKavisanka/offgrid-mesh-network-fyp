#include "rf_codec.h"

#include <cmath>
#include <cstdio>

namespace ecolink {
namespace {

void put_u24(Bytes& out, uint32_t v) {
  out.push_back(v & 0xFF);
  out.push_back((v >> 8) & 0xFF);
  out.push_back((v >> 16) & 0xFF);
}

void put_u32(Bytes& out, uint32_t v) {
  for (int i = 0; i < 4; ++i) out.push_back((v >> (8 * i)) & 0xFF);
}

uint32_t get_u24(const uint8_t* p) { return p[0] | (p[1] << 8) | (uint32_t(p[2]) << 16); }

uint32_t get_u32(const uint8_t* p) {
  return p[0] | (p[1] << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

bool put_location(Bytes& out, const Location& loc) {
  if (!(loc.lat >= -90 && loc.lat <= 90 && loc.lon >= -180 && loc.lon <= 180)) return false;
  const auto lat = static_cast<int32_t>(std::lround(loc.lat * 1e7));
  const auto lon = static_cast<int32_t>(std::lround(loc.lon * 1e7));
  uint16_t acc = kNoAccuracy;
  if (loc.accuracy) {
    if (*loc.accuracy < 0) return false;
    acc = static_cast<uint16_t>(std::min<long>(std::lround(*loc.accuracy), kNoAccuracy - 1));
  }
  put_u32(out, static_cast<uint32_t>(lat));
  put_u32(out, static_cast<uint32_t>(lon));
  out.push_back(acc & 0xFF);
  out.push_back(acc >> 8);
  return true;
}

Location get_location(const uint8_t* p) {
  Location loc;
  loc.lat = static_cast<int32_t>(get_u32(p)) / 1e7;
  loc.lon = static_cast<int32_t>(get_u32(p + 4)) / 1e7;
  const uint16_t acc = p[8] | (p[9] << 8);
  if (acc != kNoAccuracy) loc.accuracy = acc;
  return loc;
}

bool known_type(uint8_t t) { return t >= 1 && t <= 4; }

int hex_value(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

}  // namespace

bool encode_header(const Header& h, Bytes& out) {
  if (!known_type(static_cast<uint8_t>(h.type))) return false;
  if (h.hop_initial > 15 || h.hop_remaining > h.hop_initial) return false;
  out.push_back((kProtocolVersion << 4) | static_cast<uint8_t>(h.type));
  out.push_back(h.flags);
  out.push_back((h.hop_initial << 4) | h.hop_remaining);
  put_u24(out, h.src);
  put_u24(out, h.dst);
  put_u24(out, h.last_hop);
  out.insert(out.end(), h.msg_id.begin(), h.msg_id.end());
  put_u32(out, h.seq);
  return true;
}

bool encode_text(const TextPayload& p, Bytes& out) {
  if (p.text.empty() || p.text.size() > kMaxTextBytes || !valid_utf8(p.text)) return false;
  put_u32(out, p.created_at);
  out.push_back(p.location ? 1 : 0);
  if (p.location && !put_location(out, *p.location)) return false;
  out.insert(out.end(), p.text.begin(), p.text.end());
  return true;
}

bool encode_sos(const SosPayload& p, Bytes& out) {
  const bool has_note = p.note && !p.note->empty();
  if (has_note && (p.note->size() > kMaxNoteBytes || !valid_utf8(*p.note))) return false;
  put_u32(out, p.created_at);
  out.push_back((p.location ? 1 : 0) | (has_note ? 2 : 0));
  if (p.location && !put_location(out, *p.location)) return false;
  if (has_note) out.insert(out.end(), p.note->begin(), p.note->end());
  return true;
}

void encode_ack(const AckPayload& p, Bytes& out) {
  out.push_back(static_cast<uint8_t>(p.kind));
  out.insert(out.end(), p.ref.begin(), p.ref.end());
}

void encode_beacon(const BeaconPayload& p, Bytes& out) {
  out.push_back(static_cast<uint8_t>(p.role));
  out.push_back(p.battery);
}

std::optional<Header> decode_header(const uint8_t* d, size_t len) {
  if (len < kHeaderLen || len > kMaxPacket) return std::nullopt;
  if ((d[0] >> 4) != kProtocolVersion || !known_type(d[0] & 0x0F)) return std::nullopt;
  Header h;
  h.type = static_cast<PacketType>(d[0] & 0x0F);
  h.flags = d[1];
  h.hop_initial = d[2] >> 4;
  h.hop_remaining = d[2] & 0x0F;
  if (h.hop_remaining > h.hop_initial) return std::nullopt;
  h.src = get_u24(d + 3);
  h.dst = get_u24(d + 6);
  h.last_hop = get_u24(d + 9);
  if (h.src == 0 || h.src == kBroadcast || h.dst == 0) return std::nullopt;
  std::copy(d + 12, d + 28, h.msg_id.begin());
  h.seq = get_u32(d + 28);
  return h;
}

std::optional<TextPayload> decode_text(const uint8_t* d, size_t len) {
  if (len < 6) return std::nullopt;
  TextPayload p;
  p.created_at = get_u32(d);
  size_t at = 5;
  if (d[4] & 1) {
    if (len < at + 10 + 1) return std::nullopt;
    p.location = get_location(d + at);
    at += 10;
  }
  p.text.assign(reinterpret_cast<const char*>(d + at), len - at);
  if (p.text.empty() || p.text.size() > kMaxTextBytes || !valid_utf8(p.text)) return std::nullopt;
  return p;
}

std::optional<SosPayload> decode_sos(const uint8_t* d, size_t len) {
  if (len < 5) return std::nullopt;
  SosPayload p;
  p.created_at = get_u32(d);
  size_t at = 5;
  if (d[4] & 1) {
    if (len < at + 10) return std::nullopt;
    p.location = get_location(d + at);
    at += 10;
  }
  if (d[4] & 2) {
    std::string note(reinterpret_cast<const char*>(d + at), len - at);
    if (note.size() > kMaxNoteBytes || !valid_utf8(note)) return std::nullopt;
    p.note = note;
  } else if (at != len) {
    return std::nullopt;
  }
  return p;
}

std::optional<AckPayload> decode_ack(const uint8_t* d, size_t len) {
  if (len != 17 || (d[0] != 1 && d[0] != 2)) return std::nullopt;
  AckPayload p;
  p.kind = static_cast<AckKind>(d[0]);
  std::copy(d + 1, d + 17, p.ref.begin());
  return p;
}

std::optional<BeaconPayload> decode_beacon(const uint8_t* d, size_t len) {
  if (len < 2 || (d[0] != 1 && d[0] != 2)) return std::nullopt;
  return BeaconPayload{static_cast<BeaconRole>(d[0]), d[1]};
}

std::optional<uint32_t> parse_node_id(const std::string& id) {
  if (id == "BROADCAST") return kBroadcast;
  if (id.size() != 10 || id.compare(0, 4, "ECO-") != 0) return std::nullopt;
  uint32_t v = 0;
  for (size_t i = 4; i < 10; ++i) {
    const char c = id[i];
    const int x = hex_value(c);
    if (x < 0 || (c >= 'a' && c <= 'f')) return std::nullopt;  // upper-case only
    v = (v << 4) | x;
  }
  if (v == 0 || v == kBroadcast) return std::nullopt;
  return v;
}

std::string format_node_id(uint32_t addr) {
  if (addr == kBroadcast) return "BROADCAST";
  char buf[11];
  std::snprintf(buf, sizeof buf, "ECO-%06X", static_cast<unsigned>(addr & 0xFFFFFF));
  return buf;
}

std::optional<Uuid> parse_uuid(const std::string& s) {
  if (s.size() != 36) return std::nullopt;
  Uuid u{};
  size_t n = 0;
  for (size_t i = 0; i < 36; ++i) {
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (s[i] != '-') return std::nullopt;
      continue;
    }
    const int hi = hex_value(s[i]), lo = hex_value(s[i + 1]);
    if (hi < 0 || lo < 0) return std::nullopt;
    u[n++] = (hi << 4) | lo;
    ++i;
  }
  return u;
}

std::string format_uuid(const Uuid& u) {
  static const char* hex = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < 16; ++i) {
    if (i == 4 || i == 6 || i == 8 || i == 10) s += '-';
    s += hex[u[i] >> 4];
    s += hex[u[i] & 0x0F];
  }
  return s;
}

bool valid_utf8(const std::string& s) {
  size_t i = 0;
  while (i < s.size()) {
    const auto c = static_cast<uint8_t>(s[i]);
    size_t n;  // continuation bytes that must follow
    if (c < 0x80) n = 0;
    else if ((c >> 5) == 0x6) n = 1;
    else if ((c >> 4) == 0xE) n = 2;
    else if ((c >> 3) == 0x1E) n = 3;
    else return false;
    if (i + n >= s.size() && n > 0) return false;
    for (size_t k = 1; k <= n; ++k)
      if ((static_cast<uint8_t>(s[i + k]) >> 6) != 0x2) return false;
    i += n + 1;
  }
  return true;
}

std::string to_hex(const Bytes& b) {
  static const char* hex = "0123456789abcdef";
  std::string s;
  for (uint8_t x : b) {
    s += hex[x >> 4];
    s += hex[x & 0x0F];
  }
  return s;
}

double airtime_ms(size_t payload_len, const RadioSettings& r) {
  const double t_sym = std::pow(2.0, r.sf) / r.bw_hz * 1000.0;
  const int de = t_sym > 16.0 ? 1 : 0;
  const double num = 8.0 * payload_len - 4.0 * r.sf + 28 + 16;
  const double n_payload =
      8 + std::max(std::ceil(num / (4.0 * (r.sf - 2 * de))) * (r.cr + 4), 0.0);
  return (r.preamble + 4.25 + n_payload) * t_sym;
}

}  // namespace ecolink
