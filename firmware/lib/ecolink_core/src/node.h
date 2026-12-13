// EcoLink node logic: USB JSON link to the phone + LoRa managed flooding (docs/protocol.md).
// Hardware-independent: the Arduino layer (src/main.cpp) and the host tests implement Platform.
#pragma once

#include <deque>
#include <functional>
#include <optional>
#include <tuple>
#include <map>
#include <set>
#include <string>
#include <vector>

#include <ArduinoJson.h>

#include "rf_codec.h"

namespace ecolink {

class Platform {
 public:
  virtual ~Platform() = default;
  virtual uint64_t now_us() = 0;   // monotonic
  virtual uint32_t random32() = 0;
  virtual void usb_write_line(const std::string& line) = 0;  // without the trailing newline
  // Transmit one packet; blocking is fine. Returns false on a radio error.
  virtual bool radio_send(const Bytes& packet) = 0;
  virtual bool channel_busy() { return false; }  // channel-activity detection, if available
  // Whether a phone has the USB port open. Without one, nothing is delivered or acknowledged
  // as delivered. Boards that cannot tell (USB-UART bridge) return true.
  virtual bool usb_connected() { return true; }
  virtual void save_phone_addr(uint32_t addr) { (void)addr; }
};

struct NodeConfig {
  uint32_t own_addr = 0;  // from the chip's MAC: ECO-XXXXXX
  std::string name = "EcoLink node";
  std::string firmware = "0.1.0";
  RadioSettings radio;
  uint32_t phone_addr = 0;  // remembered from an earlier session (0 = none)

  uint32_t beacon_interval_ms = 60000;
  uint32_t beacon_jitter_ms = 10000;
  uint32_t cache_ttl_ms = 10 * 60 * 1000;
  size_t cache_size = 64;
  uint8_t text_attempts = 3;
  uint8_t sos_quick_repeats = 3;
  uint32_t sos_quick_interval_ms = 5000;
  uint32_t sos_repeat_interval_ms = 60000;
  uint8_t sos_slow_repeats = 10;
  size_t max_queue = 16;
  // Share of airtime allowed over a rolling hour, in per mille (100 = 10 %).
  // Set it from the regulator's rule for the band once known (docs/research-decisions.md OD-1).
  uint32_t duty_cycle_permille = 100;
  bool log_events = true;  // "EVT ..." lines on USB for the experiments (the app ignores them)
};

struct NodeStats {
  uint32_t tx = 0, rx = 0, rx_bad = 0, relayed = 0, relay_cancelled = 0, duplicates = 0,
           dropped_airtime = 0, usb_in = 0, usb_bad = 0;
};

class Node {
 public:
  Node(Platform& platform, NodeConfig config);

  void begin();                                // announce on USB and schedule the first beacon
  void on_usb_line(const std::string& line);   // one line from the phone, without newline
  void on_radio_packet(const Bytes& packet, int rssi_dbm, float snr_db);
  void tick();                                 // call often (every few ms)

  uint32_t rf_addr() const { return phone_addr_ ? phone_addr_ : cfg_.own_addr; }
  uint32_t phone_addr() const { return phone_addr_; }
  const NodeStats& stats() const { return stats_; }

 private:
  struct Key {
    uint32_t src;
    Uuid id;
    uint8_t attempt;
    bool operator<(const Key& o) const {
      return std::tie(src, id, attempt) < std::tie(o.src, o.id, o.attempt);
    }
    bool operator==(const Key& o) const {
      return src == o.src && id == o.id && attempt == o.attempt;
    }
  };
  struct Seen {
    Key key;
    uint64_t expires_ms;
  };
  struct Pending {
    uint64_t due_ms;
    Bytes packet;
    Key key;
    bool cancellable;  // a relay that is dropped if another node is heard relaying it first
    bool from_phone;   // airtime was already reserved when accepted
  };
  struct OutgoingText {
    Header header;
    Bytes payload;
    uint8_t attempts_sent = 0;
    uint64_t next_retry_ms = 0;
    uint64_t expires_ms = 0;
    bool delivered = false;
    uint32_t delivered_by = 0;
  };
  struct OwnSos {
    Header header;
    Bytes payload;
    uint8_t sent = 0;
    uint64_t next_ms = 0;
    uint64_t expires_ms = 0;
    std::set<uint32_t> reached;
  };

  // USB
  void handle_phone_text(const std::string& id, uint32_t dst, uint8_t hops, uint32_t seq,
                         uint32_t created, TextPayload payload);
  void handle_phone_sos(const std::string& id, uint8_t hops, uint32_t seq, uint32_t created,
                        SosPayload payload);
  void send_hello_and_status();
  using PayloadFiller = std::function<void(JsonObject)>;
  void send_usb(const char* type, uint32_t source, uint32_t destination, const std::string& id,
                uint8_t hop_limit, int64_t created_ms, const PayloadFiller& fill);
  void send_ack_to_phone(const std::string& ref, const char* stage, uint32_t source,
                         int nodes_reached = -1);
  void send_error(const std::string& ref, const char* code, const std::string& detail);
  void deliver_text(const Header& h, const TextPayload& p);
  void deliver_sos(const Header& h, const SosPayload& p);
  void report_neighbour(const Header& h, const BeaconPayload& b, int rssi);

  // RF
  void send_rf_ack(AckKind kind, const Uuid& ref, uint32_t from, uint32_t to, uint8_t hops);
  void relay(Header h, const uint8_t* payload, size_t len, bool cancellable);
  void enqueue(Bytes packet, uint64_t due_ms, bool cancellable, bool from_phone);
  void transmit(Pending& p);
  void send_beacon();
  uint64_t relay_delay_ms(size_t packet_len);
  uint32_t text_timeout_ms(const OutgoingText& t) const;

  // caches
  bool seen(std::deque<Seen>& cache, const Key& k);  // true if present; inserts otherwise
  void expire(std::deque<Seen>& cache);

  // airtime budget (token bucket, milliseconds of airtime)
  void refill_budget();
  bool take_budget(double ms);

  // helpers
  uint64_t now_ms() { return platform_.now_us() / 1000; }
  int64_t wall_now_ms();  // phone-synchronised clock; 0 (1970) if never synchronised
  Uuid random_uuid();
  void log_event(const char* what, const Header& h, size_t len, const std::string& extra = "");
  void learn_phone(uint32_t addr);

  Platform& platform_;
  NodeConfig cfg_;
  NodeStats stats_;
  uint32_t phone_addr_ = 0;
  int64_t wall_offset_ms_ = 0;  // wall = mono + offset
  bool wall_known_ = false;
  uint32_t seq_ = 0;
  uint64_t next_beacon_ms_ = 0;
  double budget_ms_ = 0;
  uint64_t budget_at_ms_ = 0;
  std::deque<Seen> forward_cache_;
  std::deque<Seen> delivery_cache_;
  std::vector<Pending> queue_;
  std::map<Uuid, OutgoingText> texts_;
  std::map<Uuid, OwnSos> sos_;
};

// "2026-12-13T07:06:40.000Z" (or with an offset) -> Unix milliseconds; nullopt if malformed.
std::optional<int64_t> parse_iso8601_ms(const std::string& s);
std::string format_iso8601_ms(int64_t unix_ms);

}  // namespace ecolink
