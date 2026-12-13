#include "node.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <limits>

namespace ecolink {
namespace {

constexpr size_t kMaxUsbLine = 512;
constexpr uint64_t kNever = std::numeric_limits<uint64_t>::max();
constexpr size_t kAckPacketLen = kHeaderLen + 17;

int64_t days_from_civil(int y, unsigned m, unsigned d) {  // Howard Hinnant's algorithm
  y -= m <= 2;
  const int era = (y >= 0 ? y : y - 399) / 400;
  const unsigned yoe = static_cast<unsigned>(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097LL + static_cast<int64_t>(doe) - 719468;
}

void put_location(JsonObject obj, const std::optional<Location>& loc) {
  if (!loc) return;
  JsonObject l = obj["location"].to<JsonObject>();
  l["lat"] = loc->lat;
  l["lon"] = loc->lon;
  if (loc->accuracy) l["accuracy"] = *loc->accuracy;
}

// ArduinoJson 7 stores short decimals such as 80.7 as 32-bit floats (about 0.5 m off for a
// longitude). Such a value is recovered as the decimal the phone wrote.
double precise(JsonVariantConst v) {
  const double d = v.as<double>();
  const float f = static_cast<float>(d);
  if (static_cast<double>(f) != d) return d;  // stored as a double: exact already
  char buf[24];
  std::snprintf(buf, sizeof buf, "%.7g", f);
  return std::strtod(buf, nullptr);
}

// Absent -> ok with nullopt; present but invalid -> false.
bool read_location(JsonVariantConst v, std::optional<Location>& out) {
  if (v.isNull()) return true;
  if (!v.is<JsonObjectConst>() || !v["lat"].is<double>() || !v["lon"].is<double>()) return false;
  Location loc;
  loc.lat = precise(v["lat"]);
  loc.lon = precise(v["lon"]);
  if (!(loc.lat >= -90 && loc.lat <= 90 && loc.lon >= -180 && loc.lon <= 180)) return false;
  if (!v["accuracy"].isNull()) {
    if (!v["accuracy"].is<double>() || v["accuracy"].as<double>() < 0) return false;
    loc.accuracy = v["accuracy"].as<double>();
  }
  out = loc;
  return true;
}

const char* type_name(PacketType t) {
  switch (t) {
    case PacketType::Text: return "TEXT";
    case PacketType::Sos: return "SOS";
    case PacketType::Ack: return "ACK";
    case PacketType::Beacon: return "BEACON";
  }
  return "?";
}

}  // namespace

std::optional<int64_t> parse_iso8601_ms(const std::string& s) {
  int y, mo, d, h, mi, sec, n = 0;
  if (std::sscanf(s.c_str(), "%4d-%2d-%2dT%2d:%2d:%2d%n", &y, &mo, &d, &h, &mi, &sec, &n) != 6 ||
      n != 19)
    return std::nullopt;
  if (mo < 1 || mo > 12 || d < 1 || d > 31 || h > 23 || mi > 59 || sec > 60) return std::nullopt;
  size_t i = 19;
  int64_t ms = 0;
  if (i < s.size() && s[i] == '.') {
    int digits = 0;
    for (++i; i < s.size() && s[i] >= '0' && s[i] <= '9'; ++i, ++digits)
      if (digits < 3) ms = ms * 10 + (s[i] - '0');
    if (digits == 0) return std::nullopt;
    for (; digits < 3; ++digits) ms *= 10;
  }
  int64_t offset_s = 0;
  if (i < s.size() && s[i] == 'Z' && i + 1 == s.size()) {
  } else if (i + 6 == s.size() && (s[i] == '+' || s[i] == '-') && s[i + 3] == ':') {
    const int oh = std::atoi(s.substr(i + 1, 2).c_str()), om = std::atoi(s.substr(i + 4, 2).c_str());
    offset_s = (s[i] == '+' ? 1 : -1) * (oh * 3600 + om * 60);
  } else {
    return std::nullopt;  // a time without an offset is ambiguous
  }
  const int64_t secs = days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + sec - offset_s;
  return secs * 1000 + ms;
}

std::string format_iso8601_ms(int64_t unix_ms) {
  if (unix_ms < 0) unix_ms = 0;  // the app cannot use a time before 1970 anyway
  int64_t secs = unix_ms / 1000;
  const int ms = static_cast<int>(unix_ms % 1000);
  int64_t days = secs / 86400;
  int rem = static_cast<int>(secs % 86400);
  // civil_from_days
  days += 719468;
  const int64_t era = days / 146097;
  const unsigned doe = static_cast<unsigned>(days - era * 146097);
  const unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  const unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
  const unsigned mp = (5 * doy + 2) / 153;
  const unsigned d = doy - (153 * mp + 2) / 5 + 1;
  const unsigned m = mp < 10 ? mp + 3 : mp - 9;
  const int64_t y = static_cast<int64_t>(yoe) + era * 400 + (m <= 2);
  char buf[48];
  std::snprintf(buf, sizeof buf, "%04d-%02u-%02uT%02d:%02d:%02d.%03dZ", static_cast<int>(y), m, d,
                rem / 3600, (rem / 60) % 60, rem % 60, ms);
  return buf;
}

Node::Node(Platform& platform, NodeConfig config)
    : platform_(platform), cfg_(std::move(config)), phone_addr_(cfg_.phone_addr) {
  budget_ms_ = 3600000.0 * cfg_.duty_cycle_permille / 1000.0;
}

void Node::begin() {
  budget_at_ms_ = now_ms();
  next_beacon_ms_ = now_ms() + 2000 + platform_.random32() % (cfg_.beacon_jitter_ms + 1);
  char line[96];
  std::snprintf(line, sizeof line, "EcoLink node %s firmware %s, RF address %s",
                format_node_id(cfg_.own_addr).c_str(), cfg_.firmware.c_str(),
                format_node_id(rf_addr()).c_str());
  platform_.usb_write_line(line);
  send_hello_and_status();
}

// ------------------------------------------------------------------ USB (phone -> node)

void Node::on_usb_line(const std::string& raw) {
  std::string line = raw;
  while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) line.pop_back();
  if (line.empty() || line[0] != '{') return;  // not a protocol message
  ++stats_.usb_in;
  JsonDocument doc;
  if (line.size() > kMaxUsbLine || deserializeJson(doc, line) || !doc.is<JsonObject>()) {
    ++stats_.usb_bad;
    platform_.usb_write_line("EVT bad USB line dropped");
    return;
  }
  const std::string type = doc["type"] | "";
  const std::string id = doc["message_id"] | "";
  const auto source = parse_node_id(doc["source_id"] | "");
  if (!source || *source == kBroadcast) {  // cannot answer without knowing who sent it
    ++stats_.usb_bad;
    platform_.usb_write_line("EVT USB message without a valid source_id dropped");
    return;
  }
  learn_phone(*source);
  const auto created = parse_iso8601_ms(doc["created_at"] | "");
  if (created) {
    wall_offset_ms_ = *created - static_cast<int64_t>(now_ms());
    wall_known_ = true;
  }

  if (type == "HELLO") {
    send_hello_and_status();
    return;
  }
  if (type != "TEXT" && type != "SOS") return;  // nothing else is meant for the node

  const auto msg_uuid = parse_uuid(id);
  const auto destination = parse_node_id(doc["destination_id"] | "");
  JsonVariantConst payload = doc["payload"];
  if (doc["protocol_version"] != kProtocolVersion || !msg_uuid || !destination || !created ||
      !doc["sequence_number"].is<uint32_t>() || !doc["hop_limit"].is<int>() ||
      doc["hop_limit"].as<int>() < 0 || !payload.is<JsonObjectConst>()) {
    send_error(id.empty() ? "unknown" : id, "INVALID_FIELD", "missing or invalid envelope field");
    return;
  }
  const uint8_t hops = static_cast<uint8_t>(std::min(doc["hop_limit"].as<int>(), 15));
  const uint32_t seq = doc["sequence_number"].as<uint32_t>();
  const auto created_s = static_cast<uint32_t>(*created / 1000);
  std::optional<Location> loc;
  if (!read_location(payload["location"], loc)) {
    send_error(id, "INVALID_FIELD", "invalid location");
    return;
  }

  if (type == "TEXT") {
    TextPayload p;
    p.created_at = created_s;
    p.location = loc;
    p.text = payload["text"] | "";
    if (p.text.empty()) return send_error(id, "INVALID_FIELD", "text is empty");
    if (p.text.size() > kMaxTextBytes)
      return send_error(id, "TOO_LONG", "text is over 160 bytes");
    if (*destination == phone_addr_)
      return send_error(id, "INVALID_FIELD", "destination is this phone");
    handle_phone_text(id, *destination, hops, seq, created_s, std::move(p));
  } else {
    if (std::string(payload["sos_id"] | "") != id)
      return send_error(id, "INVALID_FIELD", "sos_id must equal message_id");
    SosPayload p;
    p.created_at = created_s;
    p.location = loc;
    if (payload["note"].is<const char*>()) {
      std::string note = payload["note"].as<const char*>();
      if (note.size() > kMaxNoteBytes)
        return send_error(id, "TOO_LONG", "note is over 60 bytes");
      if (!note.empty()) p.note = note;
    }
    handle_phone_sos(id, hops, seq, created_s, std::move(p));
  }
}

void Node::handle_phone_text(const std::string& id, uint32_t dst, uint8_t hops, uint32_t seq,
                             uint32_t created, TextPayload payload) {
  (void)created;
  const Uuid uuid = *parse_uuid(id);
  if (auto it = texts_.find(uuid); it != texts_.end()) {  // the app re-sent it: answer again
    send_ack_to_phone(id, "gateway", cfg_.own_addr);
    if (it->second.delivered) send_ack_to_phone(id, "delivered", it->second.delivered_by);
    return;
  }
  OutgoingText t;
  t.header.type = PacketType::Text;
  t.header.flags = dst == kBroadcast ? 0 : kFlagAckRequested;
  t.header.hop_initial = t.header.hop_remaining = hops;
  t.header.src = phone_addr_;
  t.header.dst = dst;
  t.header.last_hop = rf_addr();
  t.header.msg_id = uuid;
  t.header.seq = seq;
  if (!encode_text(payload, t.payload)) return send_error(id, "INVALID_FIELD", "text not encodable");
  Bytes packet;
  encode_header(t.header, packet);
  packet.insert(packet.end(), t.payload.begin(), t.payload.end());
  if (queue_.size() >= cfg_.max_queue) return send_error(id, "QUEUE_FULL", "radio queue is full");
  if (!take_budget(airtime_ms(packet.size(), cfg_.radio)))
    return send_error(id, "AIRTIME_LIMIT", "airtime budget for this hour is used up");

  const uint64_t now = now_ms();
  enqueue(std::move(packet), now, false, true);
  t.attempts_sent = 1;
  t.next_retry_ms = dst == kBroadcast ? kNever : now + text_timeout_ms(t);
  t.expires_ms = now + cfg_.cache_ttl_ms;
  texts_[uuid] = std::move(t);
  send_ack_to_phone(id, "gateway", cfg_.own_addr);
}

void Node::handle_phone_sos(const std::string& id, uint8_t hops, uint32_t seq, uint32_t created,
                            SosPayload payload) {
  (void)created;
  const Uuid uuid = *parse_uuid(id);
  if (auto it = sos_.find(uuid); it != sos_.end()) {
    send_ack_to_phone(id, "gateway", cfg_.own_addr);
    if (!it->second.reached.empty())
      send_ack_to_phone(id, "propagated", cfg_.own_addr, it->second.reached.size());
    return;
  }
  OwnSos s;
  s.header.type = PacketType::Sos;
  s.header.flags = kFlagAckRequested | kFlagPriority;
  s.header.hop_initial = s.header.hop_remaining = hops;
  s.header.src = phone_addr_;
  s.header.dst = kBroadcast;
  s.header.last_hop = rf_addr();
  s.header.msg_id = uuid;
  s.header.seq = seq;
  if (!encode_sos(payload, s.payload)) return send_error(id, "INVALID_FIELD", "SOS not encodable");
  Bytes packet;
  encode_header(s.header, packet);
  packet.insert(packet.end(), s.payload.begin(), s.payload.end());
  // An SOS is accepted even when the queue or the airtime budget is exhausted.
  take_budget(airtime_ms(packet.size(), cfg_.radio));
  const uint64_t now = now_ms();
  enqueue(std::move(packet), now, false, true);
  s.sent = 1;
  s.next_ms = now + cfg_.sos_quick_interval_ms;
  s.expires_ms = now + cfg_.cache_ttl_ms + cfg_.sos_slow_repeats * cfg_.sos_repeat_interval_ms;
  sos_[uuid] = std::move(s);
  send_ack_to_phone(id, "gateway", cfg_.own_addr);
}

// ------------------------------------------------------------------ USB (node -> phone)

void Node::send_usb(const char* type, uint32_t source, uint32_t destination,
                    const std::string& id, uint8_t hop_limit, int64_t created_ms,
                    const PayloadFiller& fill) {
  JsonDocument doc;
  doc["protocol_version"] = kProtocolVersion;
  doc["type"] = type;
  doc["message_id"] = id;
  doc["source_id"] = format_node_id(source);
  doc["destination_id"] = format_node_id(destination);
  doc["sequence_number"] = ++seq_;
  doc["hop_limit"] = hop_limit;
  doc["created_at"] = format_iso8601_ms(created_ms);
  fill(doc["payload"].to<JsonObject>());
  std::string line;
  serializeJson(doc, line);
  if (line.size() > kMaxUsbLine) {
    platform_.usb_write_line("EVT USB message over 512 bytes not sent");
    return;
  }
  platform_.usb_write_line(line);
}

void Node::send_hello_and_status() {
  const uint32_t to = phone_addr_ ? phone_addr_ : kBroadcast;
  send_usb("HELLO", cfg_.own_addr, to, format_uuid(random_uuid()), 0, wall_now_ms(),
           [&](JsonObject p) {
             p["name"] = cfg_.name;
             p["role"] = "gateway";
             p["firmware"] = cfg_.firmware;
           });
  send_usb("STATUS", cfg_.own_addr, to, format_uuid(random_uuid()), 0, wall_now_ms(),
           [&](JsonObject p) {
             p["name"] = cfg_.name;
             p["role"] = "gateway";
             p["online"] = true;
           });
}

void Node::send_ack_to_phone(const std::string& ref, const char* stage, uint32_t source,
                             int nodes_reached) {
  if (!phone_addr_) return;
  send_usb("ACK", source, phone_addr_, format_uuid(random_uuid()), 0, wall_now_ms(),
           [&](JsonObject p) {
             p["ack_for"] = ref;
             p["stage"] = stage;
             if (nodes_reached >= 0) p["nodes_reached"] = nodes_reached;
           });
}

void Node::send_error(const std::string& ref, const char* code, const std::string& detail) {
  if (!phone_addr_) return;
  send_usb("ERROR", cfg_.own_addr, phone_addr_, format_uuid(random_uuid()), 0, wall_now_ms(),
           [&](JsonObject p) {
             p["ref"] = ref;
             p["code"] = code;
             p["detail"] = detail;
           });
}

void Node::deliver_text(const Header& h, const TextPayload& p) {
  send_usb("TEXT", h.src, h.dst, format_uuid(h.msg_id), h.hop_remaining,
           int64_t(p.created_at) * 1000, [&](JsonObject o) {
             o["text"] = p.text;
             put_location(o, p.location);
           });
}

void Node::deliver_sos(const Header& h, const SosPayload& p) {
  const std::string id = format_uuid(h.msg_id);
  send_usb("SOS", h.src, kBroadcast, id, h.hop_remaining, int64_t(p.created_at) * 1000,
           [&](JsonObject o) {
             o["sos_id"] = id;
             put_location(o, p.location);
             if (p.note) o["note"] = *p.note;
           });
}

void Node::report_neighbour(const Header& h, const BeaconPayload& b, int rssi) {
  send_usb("STATUS", h.src, phone_addr_ ? phone_addr_ : kBroadcast, format_uuid(random_uuid()),
           0, wall_now_ms(), [&](JsonObject p) {
             p["role"] = b.role == BeaconRole::Traveller ? "traveller" : "relay";
             p["online"] = true;
             p["rssi"] = std::clamp(rssi, -150, 0);
             if (b.battery <= 100) p["battery"] = b.battery;
           });
}

// ------------------------------------------------------------------ RF receive

void Node::on_radio_packet(const Bytes& packet, int rssi, float snr) {
  const auto h = decode_header(packet.data(), packet.size());
  if (!h) {
    ++stats_.rx_bad;
    if (cfg_.log_events) platform_.usb_write_line("EVT RX bad header len=" + std::to_string(packet.size()));
    return;
  }
  ++stats_.rx;
  char extra[48];
  std::snprintf(extra, sizeof extra, " rssi=%d snr=%.1f hops=%u", rssi, snr, h->hops_travelled());
  log_event("RX", *h, packet.size(), extra);
  if (h->src == rf_addr() || h->src == cfg_.own_addr) return;  // our own packet, relayed back

  const Key key{h->src, h->msg_id, h->attempt()};
  // Another node relayed this copy first: our relay of it is no longer needed.
  for (auto it = queue_.begin(); it != queue_.end();) {
    if (it->cancellable && it->key == key) {
      it = queue_.erase(it);
      ++stats_.relay_cancelled;
    } else {
      ++it;
    }
  }
  const bool dup = seen(forward_cache_, key);
  if (dup) ++stats_.duplicates;
  const bool for_me = h->dst == rf_addr() || h->dst == cfg_.own_addr;
  const bool broadcast = h->dst == kBroadcast;
  const uint8_t* body = packet.data() + kHeaderLen;
  const size_t body_len = packet.size() - kHeaderLen;

  switch (h->type) {
    case PacketType::Beacon: {
      if (auto b = decode_beacon(body, body_len)) report_neighbour(*h, *b, rssi);
      return;  // beacons reach direct neighbours only
    }
    case PacketType::Text: {
      const auto p = decode_text(body, body_len);
      if (!p) { ++stats_.rx_bad; return; }
      if ((for_me || broadcast) && platform_.usb_connected()) {
        if (!seen(delivery_cache_, Key{h->src, h->msg_id, 0})) deliver_text(*h, *p);
        // Acknowledge every new attempt, even if delivered before: the earlier ACK may be lost.
        if (for_me && (h->flags & kFlagAckRequested) && !dup)
          send_rf_ack(AckKind::Delivered, h->msg_id, h->dst, h->src, h->hop_initial);
      }
      if (!for_me && !dup && h->hop_remaining > 0) relay(*h, body, body_len, true);
      return;
    }
    case PacketType::Sos: {
      const auto p = decode_sos(body, body_len);
      if (!p) { ++stats_.rx_bad; return; }
      if (!seen(delivery_cache_, Key{h->src, h->msg_id, 0})) {
        deliver_sos(*h, *p);
        send_rf_ack(AckKind::SosReceived, h->msg_id, rf_addr(), h->src, h->hop_initial);
      }
      if (!dup && h->hop_remaining > 0) relay(*h, body, body_len, false);  // every node, once
      return;
    }
    case PacketType::Ack: {
      const auto a = decode_ack(body, body_len);
      if (!a) { ++stats_.rx_bad; return; }
      if (h->dst != rf_addr()) {
        if (!dup && h->hop_remaining > 0) relay(*h, body, body_len, true);
        return;
      }
      const std::string ref = format_uuid(a->ref);
      if (a->kind == AckKind::Delivered) {
        auto it = texts_.find(a->ref);
        if (it == texts_.end() || it->second.delivered) return;
        it->second.delivered = true;
        it->second.delivered_by = h->src;
        // Copies of this message still waiting to be (re)transmitted are no longer needed.
        queue_.erase(std::remove_if(queue_.begin(), queue_.end(),
                                    [&](const Pending& q) {
                                      return q.from_phone && q.key.id == a->ref;
                                    }),
                     queue_.end());
        send_ack_to_phone(ref, "delivered", h->src);
      } else {
        auto it = sos_.find(a->ref);
        if (it != sos_.end() && it->second.reached.insert(h->src).second)
          send_ack_to_phone(ref, "propagated", cfg_.own_addr, it->second.reached.size());
      }
      return;
    }
  }
}

void Node::relay(Header h, const uint8_t* payload, size_t len, bool cancellable) {
  h.hop_remaining -= 1;
  h.last_hop = rf_addr();
  Bytes packet;
  encode_header(h, packet);
  packet.insert(packet.end(), payload, payload + len);
  const uint64_t delay = relay_delay_ms(packet.size());
  enqueue(std::move(packet), now_ms() + delay, cancellable, false);
  ++stats_.relayed;
}

void Node::send_rf_ack(AckKind kind, const Uuid& ref, uint32_t from, uint32_t to, uint8_t hops) {
  Header h;
  h.type = PacketType::Ack;
  h.hop_initial = h.hop_remaining = hops;
  h.src = from;
  h.dst = to;
  h.last_hop = rf_addr();
  h.msg_id = random_uuid();
  h.seq = ++seq_;
  Bytes packet;
  encode_header(h, packet);
  encode_ack(AckPayload{kind, ref}, packet);
  enqueue(std::move(packet), now_ms() + relay_delay_ms(kAckPacketLen), false, false);
}

// ------------------------------------------------------------------ RF transmit

void Node::enqueue(Bytes packet, uint64_t due_ms, bool cancellable, bool from_phone) {
  const auto h = decode_header(packet.data(), packet.size());
  queue_.push_back(Pending{due_ms, std::move(packet), Key{h->src, h->msg_id, h->attempt()},
                           cancellable, from_phone});
}

void Node::transmit(Pending& p) {
  const auto h = decode_header(p.packet.data(), p.packet.size());
  const double toa = airtime_ms(p.packet.size(), cfg_.radio);
  if (!p.from_phone && !take_budget(toa)) {
    ++stats_.dropped_airtime;
    log_event("DROP_AIRTIME", *h, p.packet.size());
    return;
  }
  // Remember our own transmissions so that copies relayed back are not relayed again.
  seen(forward_cache_, p.key);
  if (!platform_.radio_send(p.packet)) {
    log_event("TX_FAIL", *h, p.packet.size());
    return;
  }
  ++stats_.tx;
  char extra[24];
  std::snprintf(extra, sizeof extra, " toa=%.0f", toa);
  log_event("TX", *h, p.packet.size(), extra);
}

void Node::send_beacon() {
  Header h;
  h.type = PacketType::Beacon;
  h.src = h.last_hop = rf_addr();
  h.dst = kBroadcast;
  h.msg_id = random_uuid();
  h.seq = ++seq_;
  Bytes packet;
  encode_header(h, packet);
  encode_beacon(BeaconPayload{phone_addr_ ? BeaconRole::Traveller : BeaconRole::Relay, 0xFF},
                packet);
  enqueue(std::move(packet), now_ms(), false, false);
}

void Node::tick() {
  const uint64_t now = now_ms();
  refill_budget();
  expire(forward_cache_);
  expire(delivery_cache_);

  // One transmission per tick (the radio is busy while it sends); SOS first, then oldest.
  auto next = queue_.end();
  for (auto it = queue_.begin(); it != queue_.end(); ++it) {
    if (it->due_ms > now) continue;
    const bool prio = it->packet[1] & kFlagPriority;
    if (next == queue_.end() || (prio && !(next->packet[1] & kFlagPriority)) ||
        ((prio == bool(next->packet[1] & kFlagPriority)) && it->due_ms < next->due_ms))
      next = it;
  }
  if (next != queue_.end()) {
    if (platform_.channel_busy()) {
      next->due_ms = now + 50 + platform_.random32() % 200;  // back off, try again
    } else {
      Pending p = std::move(*next);
      queue_.erase(next);
      transmit(p);
    }
  }

  for (auto it = texts_.begin(); it != texts_.end();) {
    OutgoingText& t = it->second;
    if (!t.delivered && now >= t.next_retry_ms) {
      if (t.attempts_sent < cfg_.text_attempts) {
        Header h = t.header;
        h.set_attempt(t.attempts_sent);
        Bytes packet;
        encode_header(h, packet);
        packet.insert(packet.end(), t.payload.begin(), t.payload.end());
        if (take_budget(airtime_ms(packet.size(), cfg_.radio))) {
          enqueue(std::move(packet), now, false, true);
          log_event("RETRY", h, kHeaderLen + t.payload.size());
        }
        ++t.attempts_sent;
        t.next_retry_ms = now + text_timeout_ms(t);
      } else {
        log_event("GAVE_UP", t.header, kHeaderLen + t.payload.size());
        t.next_retry_ms = kNever;
      }
    }
    it = now >= t.expires_ms ? texts_.erase(it) : std::next(it);
  }

  const uint8_t sos_total = 1 + cfg_.sos_quick_repeats + cfg_.sos_slow_repeats;
  for (auto it = sos_.begin(); it != sos_.end();) {
    OwnSos& s = it->second;
    if (s.sent < sos_total && now >= s.next_ms) {
      Header h = s.header;
      h.set_attempt(std::min<uint8_t>(s.sent, 3));
      Bytes packet;
      encode_header(h, packet);
      packet.insert(packet.end(), s.payload.begin(), s.payload.end());
      take_budget(airtime_ms(packet.size(), cfg_.radio));
      enqueue(std::move(packet), now, false, true);
      ++s.sent;
      s.next_ms = now + (s.sent <= cfg_.sos_quick_repeats ? cfg_.sos_quick_interval_ms
                                                          : cfg_.sos_repeat_interval_ms);
    }
    it = now >= s.expires_ms ? sos_.erase(it) : std::next(it);
  }

  if (now >= next_beacon_ms_) {
    send_beacon();
    next_beacon_ms_ = now + cfg_.beacon_interval_ms + platform_.random32() % (cfg_.beacon_jitter_ms + 1);
  }
}

uint64_t Node::relay_delay_ms(size_t packet_len) {
  const double a = airtime_ms(packet_len, cfg_.radio);
  return static_cast<uint64_t>(a * 0.5 + (platform_.random32() % 1000) / 1000.0 * a * 1.5);
}

uint32_t Node::text_timeout_ms(const OutgoingText& t) const {
  // Worst case per hop: up to 2 x airtime of relay delay plus the transmission itself.
  const double text = airtime_ms(kHeaderLen + t.payload.size(), cfg_.radio);
  const double ack = airtime_ms(kAckPacketLen, cfg_.radio);
  const unsigned transmissions = t.header.hop_initial + 1u;
  return static_cast<uint32_t>(transmissions * 3 * (text + ack) + 2 * ack + 1000);
}

// ------------------------------------------------------------------ helpers

bool Node::seen(std::deque<Seen>& cache, const Key& k) {
  for (const Seen& s : cache)
    if (s.key == k) return true;
  if (cache.size() >= cfg_.cache_size) cache.pop_front();
  cache.push_back(Seen{k, now_ms() + cfg_.cache_ttl_ms});
  return false;
}

void Node::expire(std::deque<Seen>& cache) {
  const uint64_t now = now_ms();
  while (!cache.empty() && cache.front().expires_ms <= now) cache.pop_front();
}

void Node::refill_budget() {
  const uint64_t now = now_ms();
  const double cap = 3600000.0 * cfg_.duty_cycle_permille / 1000.0;
  budget_ms_ = std::min(cap, budget_ms_ + (now - budget_at_ms_) * cfg_.duty_cycle_permille / 1000.0);
  budget_at_ms_ = now;
}

bool Node::take_budget(double ms) {
  refill_budget();
  if (budget_ms_ < ms) return false;
  budget_ms_ -= ms;
  return true;
}

int64_t Node::wall_now_ms() {
  return wall_known_ ? static_cast<int64_t>(now_ms()) + wall_offset_ms_ : 0;
}

Uuid Node::random_uuid() {
  Uuid u;
  for (size_t i = 0; i < 16; i += 4) {
    const uint32_t r = platform_.random32();
    for (size_t k = 0; k < 4; ++k) u[i + k] = (r >> (8 * k)) & 0xFF;
  }
  u[6] = (u[6] & 0x0F) | 0x40;  // version 4
  u[8] = (u[8] & 0x3F) | 0x80;  // RFC 4122 variant
  return u;
}

void Node::log_event(const char* what, const Header& h, size_t len, const std::string& extra) {
  if (!cfg_.log_events) return;
  char line[200];
  std::snprintf(line, sizeof line, "EVT %llu %s %s src=%s dst=%s last=%s id=%s att=%u hop=%u/%u len=%u",
                static_cast<unsigned long long>(platform_.now_us()), what, type_name(h.type),
                format_node_id(h.src).c_str(), format_node_id(h.dst).c_str(),
                format_node_id(h.last_hop).c_str(), format_uuid(h.msg_id).c_str(), h.attempt(),
                h.hop_remaining, h.hop_initial, static_cast<unsigned>(len));
  platform_.usb_write_line(line + extra);
}

void Node::learn_phone(uint32_t addr) {
  if (addr == phone_addr_ || addr == cfg_.own_addr) return;
  phone_addr_ = addr;
  platform_.save_phone_addr(addr);
  platform_.usb_write_line("EVT phone " + format_node_id(addr) + " attached; RF address is now " +
                           format_node_id(rf_addr()));
}

}  // namespace ecolink
