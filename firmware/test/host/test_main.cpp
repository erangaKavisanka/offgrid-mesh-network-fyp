// Host tests for the EcoLink node core: codec against the golden vectors, the USB protocol as
// the app speaks it, and multi-node RF behaviour on a simulated network.
//   ./run_tests.sh
#include <cmath>
#include <cstdlib>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>

#include "sim.h"

using namespace ecolink;
using namespace sim;

static int failures = 0, checks = 0;
static std::vector<std::pair<const char*, std::function<void()>>>& tests() {
  static std::vector<std::pair<const char*, std::function<void()>>> t;
  return t;
}
struct Register {
  Register(const char* n, std::function<void()> f) { tests().push_back({n, f}); }
};
#define TEST(name)                               \
  static void name();                            \
  static Register reg_##name(#name, name);       \
  static void name()
#define CHECK(cond)                                                           \
  do {                                                                        \
    ++checks;                                                                 \
    if (!(cond)) {                                                            \
      ++failures;                                                             \
      std::printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);           \
    }                                                                         \
  } while (0)

const std::string PHONE_A = "ECO-1A2B3C", PHONE_C = "ECO-4D5E6F";
const std::string MSG = "3f9c2b7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f";
const std::string SOS_ID = "9b2d7c41-5e3a-4f8b-a1c6-2d4e6f8a0b1c";
const std::string GOLDEN_PACKET =
    "1101333c2b1a6f5e4d3c2b1a3f9c2b7e1d2a4c3b9e8f0a1b2c3d4e5f80103d6980103d690048656c6c6f";

std::string hello(const std::string& phone) {
  return app_line("HELLO", "00000000-0000-4000-8000-000000000001", phone, "BROADCAST",
                  R"({"name":"Phone","role":"traveller"})");
}

std::vector<JsonDocument> of(const std::vector<JsonDocument>& docs, const std::string& key,
                             const std::string& value) {
  std::vector<JsonDocument> out;
  for (const auto& d : docs)
    if (d[key] == value || d["payload"][key] == value) out.push_back(d);
  return out;
}

size_t count_tx(const SimPlatform& p, PacketType type, const std::string& msg_id) {
  size_t n = 0;
  for (const auto& b : p.sent) {
    auto h = decode_header(b.data(), b.size());
    if (h && h->type == type && format_uuid(h->msg_id) == msg_id) ++n;
  }
  return n;
}

// Two phones at the ends of a chain of nodes 0 - 1 - ... - (n-1); relays have no phone.
Network chain(size_t n, NodeConfig cfg = {}) {
  Network net;
  for (size_t i = 0; i < n; ++i) net.add(0xA00001 + 0x100000 * i, cfg);
  for (size_t i = 0; i + 1 < n; ++i) net.link(i, i + 1);
  net.phone_says(0, hello(PHONE_A));
  net.phone_says(n - 1, hello(PHONE_C));
  return net;
}

// ------------------------------------------------------------------ codec

TEST(golden_text_packet_from_the_golden_serial_line) {
  Network net;
  net.add(0xAAAAAA);
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})", 3));
  net.run_ms(5);
  CHECK(!net.platforms[0]->sent.empty());
  if (!net.platforms[0]->sent.empty()) CHECK(to_hex(net.platforms[0]->sent[0]) == GOLDEN_PACKET);
}

TEST(codec_round_trips_and_rejects_malformed) {
  Header h;
  h.type = PacketType::Text;
  h.flags = kFlagAckRequested;
  h.set_attempt(2);
  h.hop_initial = 4;
  h.hop_remaining = 2;
  h.src = 0x1A2B3C;
  h.dst = 0x4D5E6F;
  h.last_hop = 0xB00002;
  h.msg_id = *parse_uuid(MSG);
  h.seq = 42;
  TextPayload t{1765609600, Location{6.9271, 79.8612, 12.0}, "ආයුබෝවන් hello"};
  Bytes b;
  CHECK(encode_header(h, b));
  CHECK(encode_text(t, b));
  auto h2 = decode_header(b.data(), b.size());
  CHECK(h2 && h2->attempt() == 2 && h2->hops_travelled() == 3 && h2->last_hop == 0xB00002);
  auto t2 = decode_text(b.data() + kHeaderLen, b.size() - kHeaderLen);
  CHECK(t2 && t2->text == t.text && t2->location && std::fabs(t2->location->lat - 6.9271) < 1e-7 &&
        *t2->location->accuracy == 12.0);

  Bytes sos;
  CHECK(encode_sos(SosPayload{7, Location{6.9, 80.8, std::nullopt}, std::string("Fell, ankle")}, sos));
  auto s2 = decode_sos(sos.data(), sos.size());
  CHECK(s2 && s2->note == std::string("Fell, ankle") && !s2->location->accuracy);
  Bytes ack;
  encode_ack(AckPayload{AckKind::SosReceived, h.msg_id}, ack);
  CHECK(ack.size() == 17 && decode_ack(ack.data(), ack.size())->ref == h.msg_id);

  Bytes too_long;
  CHECK(!encode_text(TextPayload{0, std::nullopt, std::string(161, 'x')}, too_long));
  CHECK(!encode_text(TextPayload{0, std::nullopt, std::string("\xC3\x28")}, too_long));  // bad UTF-8
  Bytes bad = b;
  bad[0] = 0x21;  // version 2
  CHECK(!decode_header(bad.data(), bad.size()));
  bad = b;
  bad[2] = 0x25;  // remaining > initial
  CHECK(!decode_header(bad.data(), bad.size()));
  CHECK(!decode_header(b.data(), 20));
}

TEST(node_ids_and_uuids) {
  CHECK(parse_node_id("ECO-1A2B3C") == 0x1A2B3Cu);
  CHECK(parse_node_id("BROADCAST") == kBroadcast);
  CHECK(!parse_node_id("ECO-1a2b3c"));
  CHECK(!parse_node_id("ECO-000000"));
  CHECK(!parse_node_id("ECO-FFFFFF"));
  CHECK(!parse_node_id("SIM-RELAY-B"));
  CHECK(format_node_id(0x00ABCD) == "ECO-00ABCD");
  CHECK(format_uuid(*parse_uuid(MSG)) == MSG);
  CHECK(!parse_uuid("3f9c2b7e1d2a4c3b9e8f0a1b2c3d4e5f"));
}

TEST(airtime_matches_the_reference_table) {
  auto at = [](size_t n, uint8_t sf) {
    RadioSettings r;
    r.sf = sf;
    return std::lround(airtime_ms(n, r));
  };
  CHECK(at(49, 7) == 98);
  CHECK(at(49, 9) == 329);
  CHECK(at(47, 10) == 575);
  CHECK(at(57, 12) == 2630);
  CHECK(at(207, 9) == 1046);
  CHECK(at(207, 12) == 7545);
}

TEST(iso8601_times) {
  CHECK(parse_iso8601_ms("2025-12-13T07:06:40.000Z") == 1765609600000LL);
  CHECK(parse_iso8601_ms("2025-12-13T07:06:40.123456Z") == 1765609600123LL);
  CHECK(parse_iso8601_ms("2025-12-13T12:36:40+05:30") == 1765609600000LL);
  CHECK(!parse_iso8601_ms("2025-12-13T07:06:40"));
  CHECK(!parse_iso8601_ms("yesterday"));
  CHECK(format_iso8601_ms(1765609600000LL) == "2025-12-13T07:06:40.000Z");
  CHECK(format_iso8601_ms(0) == "1970-01-01T00:00:00.000Z");
}

// ------------------------------------------------------------------ USB link

TEST(hello_handshake) {
  Network net;
  net.add(0xA00001);
  auto boot = net.platforms[0]->messages("HELLO");
  CHECK(boot.size() == 1 && boot[0]["destination_id"] == "BROADCAST");
  net.phone_says(0, hello(PHONE_A));
  auto hellos = net.platforms[0]->messages("HELLO");
  auto statuses = net.platforms[0]->messages("STATUS");
  CHECK(hellos.size() == 2);
  CHECK(hellos.back()["source_id"] == "ECO-A00001");
  CHECK(hellos.back()["destination_id"] == PHONE_A);
  CHECK(hellos.back()["payload"]["role"] == "gateway");
  CHECK(statuses.back()["payload"]["role"] == "gateway");
  CHECK(std::string(hellos.back()["created_at"].as<const char*>()).rfind("2025-12-13T07:06:40", 0) == 0);
  CHECK(net.nodes[0]->rf_addr() == 0x1A2B3C);
  CHECK(net.platforms[0]->saved_phone == 0x1A2B3C);
}

TEST(invalid_input_from_the_phone) {
  Network net;
  net.add(0xA00001);
  net.phone_says(0, hello(PHONE_A));
  net.phone_says(0, "ESP-ROM:esp32c3-api1-20210207");  // boot text: ignored
  net.phone_says(0, "{not json");
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":")" + std::string(161, 'x') + "\"}"));
  net.phone_says(0, app_line("TEXT", SOS_ID, PHONE_A, "bob", R"({"text":"hi"})"));
  net.phone_says(0, app_line("TEXT", "00000000-0000-4000-8000-0000000000aa", PHONE_A, PHONE_C,
                             R"({"text":"hi","location":{"lat":95,"lon":80}})"));
  net.phone_says(0, app_line("SOS", SOS_ID, PHONE_A, "BROADCAST",
                             R"({"sos_id":"00000000-0000-4000-8000-000000000000"})"));
  auto errors = net.platforms[0]->messages("ERROR");
  CHECK(errors.size() == 4);
  if (errors.size() == 4) {
    CHECK(errors[0]["payload"]["code"] == "TOO_LONG" && errors[0]["payload"]["ref"] == MSG);
    CHECK(errors[1]["payload"]["code"] == "INVALID_FIELD");
    CHECK(errors[2]["payload"]["code"] == "INVALID_FIELD");
    CHECK(errors[3]["payload"]["code"] == "INVALID_FIELD");
    CHECK(errors[0]["destination_id"] == PHONE_A && errors[0]["source_id"] == "ECO-A00001");
  }
  CHECK(net.nodes[0]->stats().usb_bad == 1);
  net.run_ms(100);
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 0);
}

TEST(coordinates_survive_usb_and_rf_unchanged) {
  Network net = chain(2);
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C,
                             R"({"text":"x","location":{"lat":6.9,"lon":80.7,"accuracy":5}})"));
  net.phone_says(0, app_line("TEXT", SOS_ID, PHONE_A, PHONE_C,
                             R"({"text":"y","location":{"lat":6.92712345,"lon":79.86123456}})"));
  net.run_ms(5000);
  auto t = net.platforms[1]->messages("TEXT");
  CHECK(t.size() == 2);
  if (t.size() == 2) {
    std::string loc;
    serializeJson(t[0]["payload"]["location"], loc);  // compare the text the phone reads
    CHECK(loc == R"({"lat":6.9,"lon":80.7,"accuracy":5})");
    CHECK(std::fabs(t[1]["payload"]["location"]["lon"].as<double>() - 79.86123456) < 1e-7);
  }
  bool exact = false;
  for (const auto& l : net.platforms[1]->usb_out) exact |= l.find("\"lon\":80.7}") != std::string::npos ||
                                                          l.find("\"lon\":80.7,") != std::string::npos;
  CHECK(exact);
}

TEST(app_resend_is_not_transmitted_twice) {
  Network net = chain(2);
  const auto line = app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})");
  net.phone_says(0, line);
  net.phone_says(0, line);
  net.run_ms(10000);
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 1);
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "gateway").size() == 2);
  net.phone_says(0, line);  // after delivery, the re-send is answered with both ACKs
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").size() == 2);
}

TEST(airtime_budget_is_enforced) {
  NodeConfig cfg;
  cfg.duty_cycle_permille = 1;  // 3.6 s of airtime per hour
  Network net;
  net.add(0xA00001, cfg);
  net.phone_says(0, hello(PHONE_A));
  const std::string text = std::string(150, 'x');
  for (int i = 0; i < 6; ++i) {
    char id[37];
    std::snprintf(id, sizeof id, "00000000-0000-4000-8000-%012d", i);
    net.phone_says(0, app_line("TEXT", id, PHONE_A, PHONE_C, R"({"text":")" + text + "\"}"));
  }
  CHECK(of(net.platforms[0]->messages("ERROR"), "code", "AIRTIME_LIMIT").size() >= 1);
}

// ------------------------------------------------------------------ multi-node

TEST(text_over_a_relay_is_delivered_and_acknowledged) {
  Network net = chain(3);  // phone A - node0 - relay node1 - node2 - phone C
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C,
                             R"({"text":"Reached the camp","location":{"lat":6.9,"lon":80.8,"accuracy":12.0}})"));
  net.run_ms(30000);
  auto a = net.platforms[0]->messages();
  auto c_texts = net.platforms[2]->messages("TEXT");
  CHECK(of(a, "stage", "gateway").size() == 1);
  CHECK(c_texts.size() == 1);
  if (c_texts.size() == 1) {
    CHECK(c_texts[0]["message_id"] == MSG);
    CHECK(c_texts[0]["source_id"] == PHONE_A);
    CHECK(c_texts[0]["destination_id"] == PHONE_C);
    CHECK(c_texts[0]["payload"]["text"] == "Reached the camp");
    CHECK(c_texts[0]["payload"]["location"]["accuracy"] == 12.0);
    CHECK(c_texts[0]["created_at"] == "2025-12-13T07:06:40.000Z");
    CHECK(c_texts[0]["hop_limit"] == 3);  // one relay used
  }
  auto delivered = of(net.platforms[0]->messages("ACK"), "stage", "delivered");
  CHECK(delivered.size() == 1);
  if (delivered.size() == 1) {
    CHECK(delivered[0]["source_id"] == PHONE_C);  // the app requires the recipient here
    CHECK(delivered[0]["destination_id"] == PHONE_A);
    CHECK(delivered[0]["payload"]["ack_for"] == MSG);
  }
  CHECK(net.platforms[1]->messages("TEXT").empty());  // the relay has no phone
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 1);  // no retry needed
}

TEST(full_mesh_delivers_exactly_once) {
  Network net = chain(3);
  net.link(0, 2);
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})"));
  net.run_ms(30000);
  CHECK(net.platforms[2]->messages("TEXT").size() == 1);
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").size() == 1);
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 1);
}

TEST(hop_limit_bounds_the_number_of_relays) {
  for (int hops : {1, 2}) {
    Network net = chain(4);  // two relays between the phones
    net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})", hops));
    net.run_ms(120000);
    const bool delivered = net.platforms[3]->messages("TEXT").size() == 1;
    CHECK(delivered == (hops == 2));
    CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").size() == (hops == 2 ? 1u : 0u));
    if (hops == 1) {
      CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 3);  // all attempts used
    }
  }
}

TEST(lost_text_is_retried) {
  Network net = chain(3);
  net.drop.insert({1, 2});  // the relay cannot reach C at first
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})"));
  net.run_ms(3000);
  CHECK(net.platforms[2]->messages("TEXT").empty());
  net.drop.clear();
  net.run_ms(60000);
  CHECK(net.platforms[2]->messages("TEXT").size() == 1);
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").size() == 1);
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) == 2);
}

TEST(lost_ack_is_resent_but_message_delivered_once) {
  Network net = chain(3);
  net.drop.insert({1, 0});  // ACKs cannot get back to A at first
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})"));
  net.run_ms(4000);
  net.drop.clear();
  net.run_ms(60000);
  CHECK(net.platforms[2]->messages("TEXT").size() == 1);
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").size() == 1);
  CHECK(count_tx(*net.platforms[0], PacketType::Text, MSG) >= 2);
}

TEST(no_phone_on_the_usb_port_means_no_delivery_ack) {
  Network net = chain(2);
  net.platforms[1]->connected = false;
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})"));
  net.run_ms(60000);
  CHECK(net.platforms[1]->messages("TEXT").empty());
  CHECK(of(net.platforms[0]->messages("ACK"), "stage", "delivered").empty());
}

TEST(sos_reaches_all_nodes_and_reports_reach) {
  Network net = chain(3);
  net.phone_says(0, app_line("SOS", SOS_ID, PHONE_A, "BROADCAST",
                             R"({"sos_id":")" + SOS_ID +
                                 R"(","location":{"lat":6.9,"lon":80.8},"note":"Fell, ankle"})"));
  net.run_ms(30000);
  auto c = net.platforms[2]->messages("SOS");
  CHECK(c.size() == 1);
  if (c.size() == 1) {
    CHECK(c[0]["message_id"] == SOS_ID && c[0]["payload"]["sos_id"] == SOS_ID);
    CHECK(c[0]["source_id"] == PHONE_A && c[0]["destination_id"] == "BROADCAST");
    CHECK(c[0]["payload"]["note"] == "Fell, ankle");
  }
  auto acks = net.platforms[0]->messages("ACK");
  CHECK(of(acks, "stage", "gateway").size() == 1);
  auto propagated = of(acks, "stage", "propagated");
  CHECK(propagated.size() == 2);  // relay node1 and node2 (phone C) each confirmed once
  if (!propagated.empty()) {
    CHECK(propagated.back()["payload"]["nodes_reached"] == 2);
    CHECK(propagated.back()["source_id"] == "ECO-A00001");
  }
  CHECK(count_tx(*net.platforms[0], PacketType::Sos, SOS_ID) == 4);  // first + 3 quick repeats
  net.run_ms(70000);
  CHECK(count_tx(*net.platforms[0], PacketType::Sos, SOS_ID) == 5);  // then every minute
  CHECK(net.platforms[2]->messages("SOS").size() == 1);  // repeats are not shown again
}

TEST(beacons_show_neighbours_to_the_phone) {
  Network net = chain(3);
  net.run_ms(75000);
  auto status = of(net.platforms[0]->messages("STATUS"), "source_id", "ECO-B00001");
  CHECK(!status.empty());
  if (!status.empty()) {
    CHECK(status.back()["payload"]["role"] == "relay");
    CHECK(status.back()["payload"]["rssi"] == -90);
    CHECK(status.back()["destination_id"] == PHONE_A);
  }
  // A node with a phone beacons with the phone's ID, so other phones see the person.
  CHECK(!of(net.platforms[1]->messages("STATUS"), "source_id", PHONE_A).empty());
  CHECK(of(net.platforms[2]->messages("STATUS"), "source_id", PHONE_A).empty());  // 1 hop only
}

TEST(every_line_to_the_phone_passes_the_apps_checks) {
  Network net = chain(3);
  net.link(0, 2);
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Hello"})"));
  net.phone_says(2, app_line("SOS", SOS_ID, PHONE_C, "BROADCAST", R"({"sos_id":")" + SOS_ID + "\"}"));
  net.phone_says(0, app_line("TEXT", "00000000-0000-4000-8000-0000000000bb", PHONE_A, PHONE_C,
                             R"({"text":")" + std::string(200, 'y') + "\"}"));
  net.run_ms(90000);
  const char* required[] = {"protocol_version", "type", "message_id", "source_id",
                            "destination_id", "sequence_number", "hop_limit", "created_at",
                            "payload"};
  const std::string phones[] = {PHONE_A, "", PHONE_C};
  size_t checked = 0;
  for (size_t i = 0; i < 3; ++i) {
    for (const auto& l : net.platforms[i]->usb_out) {
      if (l[0] != '{') continue;
      ++checked;
      CHECK(l.size() <= 512);
      JsonDocument d;
      CHECK(!deserializeJson(d, l));
      for (const char* k : required) CHECK(!d[k].isNull());
      CHECK(d["protocol_version"] == 1);
      CHECK(parse_iso8601_ms(d["created_at"] | ""));
      CHECK(d["payload"].as<JsonObjectConst>().size() > 0);
      if (!phones[i].empty()) {
        CHECK(d["source_id"] != phones[i]);  // the app drops lines claiming to be from itself
        if (d["type"] == "ACK" || d["type"] == "ERROR") CHECK(d["destination_id"] == phones[i]);
      }
    }
  }
  CHECK(checked > 10);
}

TEST(lossy_network_never_reports_a_false_delivery) {
  Network net = chain(3);
  net.link(0, 2);
  net.loss = 0.3;
  std::vector<std::string> ids;
  for (int i = 0; i < 20; ++i) {
    char id[37];
    std::snprintf(id, sizeof id, "00000000-0000-4000-8000-%012d", i);
    ids.push_back(id);
    const bool from_a = i % 2 == 0;
    net.phone_says(from_a ? 0 : 2, app_line("TEXT", id, from_a ? PHONE_A : PHONE_C,
                                            from_a ? PHONE_C : PHONE_A, R"({"text":"msg"})"));
    net.run_ms(3000);
  }
  net.run_ms(120000);
  size_t delivered = 0, acked = 0;
  for (size_t i = 0; i < ids.size(); ++i) {
    const size_t sender = i % 2 == 0 ? 0 : 2, receiver = 2 - sender;
    const size_t got = of(net.platforms[receiver]->messages("TEXT"), "message_id", ids[i]).size();
    const size_t ack = of(of(net.platforms[sender]->messages("ACK"), "stage", "delivered"),
                          "ack_for", ids[i]).size();
    CHECK(got <= 1);           // never shown twice
    CHECK(ack <= 1);
    CHECK(!(ack == 1 && got == 0));  // a delivered ACK always means it really arrived
    delivered += got;
    acked += ack;
  }
  std::printf("  30%% loss: %zu/20 delivered, %zu delivery ACKs, %zu transmissions\n", delivered,
              acked, net.transmissions);
  CHECK(delivered >= 18);
}

// Writes what each phone would read from its node in a 3-node exchange (TEXT + delivery ACK, SOS
// + reach), for the app's transport tests: fixtures/node_to_phone_*.txt
TEST(write_transcript_for_the_app_tests) {
  const char* dir = std::getenv("ECOLINK_TRANSCRIPT_DIR");
  if (!dir) return;
  Network net = chain(3);
  net.phone_says(0, app_line("TEXT", MSG, PHONE_A, PHONE_C, R"({"text":"Reached the camp"})"));
  net.run_ms(20000);
  net.phone_says(2, app_line("SOS", SOS_ID, PHONE_C, "BROADCAST",
                             R"({"sos_id":")" + SOS_ID + R"(","location":{"lat":7.0,"lon":80.7}})",
                             4, 1765609700, "2025-12-13T07:08:20.000Z"));
  net.run_ms(70000);
  for (size_t i : {size_t(0), size_t(2)}) {
    const std::string path = std::string(dir) + (i == 0 ? "/node_to_phone_A.txt" : "/node_to_phone_C.txt");
    FILE* f = std::fopen(path.c_str(), "w");
    CHECK(f != nullptr);
    if (!f) continue;
    for (const auto& l : net.platforms[i]->usb_out) std::fprintf(f, "%s\n", l.c_str());
    std::fclose(f);
  }
}

int main() {
  for (auto& [name, fn] : tests()) {
    const int before = failures;
    fn();
    std::printf("%s %s\n", failures == before ? "ok  " : "FAIL", name);
  }
  std::printf("\n%zu tests, %d checks, %d failed\n", tests().size(), checks, failures);
  return failures ? 1 : 0;
}
