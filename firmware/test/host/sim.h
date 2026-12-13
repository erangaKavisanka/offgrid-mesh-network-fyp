// A simulated LoRa network for host tests: nodes, phones on USB, and links between nodes.
// Delivery takes the packet's airtime; collisions and fading are not modelled.
#pragma once

#include <ArduinoJson.h>

#include <memory>
#include <random>
#include <set>
#include <string>
#include <vector>

#include "node.h"

namespace sim {

using namespace ecolink;

struct Network;

struct SimPlatform : Platform {
  Network* net = nullptr;
  size_t index = 0;
  std::mt19937 rng;
  std::vector<std::string> usb_out;  // every line the node wrote
  std::vector<Bytes> sent;
  bool connected = true;
  uint32_t saved_phone = 0;

  explicit SimPlatform(uint32_t seed) : rng(seed) {}
  uint64_t now_us() override;
  uint32_t random32() override { return rng(); }
  void usb_write_line(const std::string& line) override { usb_out.push_back(line); }
  bool radio_send(const Bytes& packet) override;
  bool usb_connected() override { return connected; }
  void save_phone_addr(uint32_t addr) override { saved_phone = addr; }

  // Protocol messages (lines starting with '{') the node sent to the phone, parsed.
  std::vector<JsonDocument> messages(const std::string& type = "") const {
    std::vector<JsonDocument> out;
    for (const auto& l : usb_out) {
      if (l.empty() || l[0] != '{') continue;
      JsonDocument d;
      if (deserializeJson(d, l)) continue;
      if (type.empty() || d["type"] == type) out.push_back(std::move(d));
    }
    return out;
  }
};

struct InFlight {
  uint64_t arrive_us;
  size_t to;
  Bytes packet;
};

struct Network {
  uint64_t now_us = 1'000'000;
  RadioSettings radio;
  std::vector<std::unique_ptr<SimPlatform>> platforms;
  std::vector<std::unique_ptr<Node>> nodes;
  std::set<std::pair<size_t, size_t>> links;  // undirected
  std::set<std::pair<size_t, size_t>> drop;   // directed links that currently lose packets
  std::vector<InFlight> air;
  size_t transmissions = 0;
  double loss = 0;  // probability that any one reception is lost
  std::mt19937 loss_rng{12345};

  size_t add(uint32_t own_addr, NodeConfig cfg = {}) {
    auto p = std::make_unique<SimPlatform>(static_cast<uint32_t>(own_addr * 7919 + 17));
    p->net = this;
    p->index = platforms.size();
    cfg.own_addr = own_addr;
    cfg.radio = radio;
    nodes.push_back(std::make_unique<Node>(*p, cfg));
    platforms.push_back(std::move(p));
    nodes.back()->begin();
    return nodes.size() - 1;
  }

  void link(size_t a, size_t b) { links.insert({std::min(a, b), std::max(a, b)}); }
  bool linked(size_t a, size_t b) const { return links.count({std::min(a, b), std::max(a, b)}) > 0; }

  void send(size_t from, const Bytes& packet) {
    ++transmissions;
    const auto toa_us = static_cast<uint64_t>(airtime_ms(packet.size(), radio) * 1000);
    for (size_t i = 0; i < nodes.size(); ++i)
      if (i != from && linked(from, i) && !drop.count({from, i}) &&
          std::uniform_real_distribution<>(0, 1)(loss_rng) >= loss)
        air.push_back({now_us + toa_us, i, packet});
  }

  // Advance simulated time in 5 ms steps.
  void run_ms(uint64_t ms) {
    const uint64_t end = now_us + ms * 1000;
    while (now_us < end) {
      now_us += 5000;
      std::vector<InFlight> arrived;
      for (auto it = air.begin(); it != air.end();) {
        if (it->arrive_us <= now_us) {
          arrived.push_back(*it);
          it = air.erase(it);
        } else {
          ++it;
        }
      }
      for (auto& f : arrived) nodes[f.to]->on_radio_packet(f.packet, -90, 7.5f);
      for (auto& n : nodes) n->tick();
    }
  }

  void phone_says(size_t node, const std::string& line) { nodes[node]->on_usb_line(line); }
};

inline uint64_t SimPlatform::now_us() { return net->now_us; }
inline bool SimPlatform::radio_send(const Bytes& packet) {
  sent.push_back(packet);
  net->send(index, packet);
  return true;
}

// A phone line exactly as the app builds it (lib/core/protocol/protocol_factory.dart).
inline std::string app_line(const std::string& type, const std::string& id, const std::string& src,
                            const std::string& dst, const std::string& payload_json,
                            int hop_limit = 4, uint32_t seq = 1765609600,
                            const std::string& created = "2025-12-13T07:06:40.000Z") {
  return R"({"protocol_version":1,"type":")" + type + R"(","message_id":")" + id +
         R"(","source_id":")" + src + R"(","destination_id":")" + dst +
         R"(","sequence_number":)" + std::to_string(seq) + R"(,"hop_limit":)" +
         std::to_string(hop_limit) + R"(,"created_at":")" + created + R"(","payload":)" +
         payload_json + "}";
}

}  // namespace sim
