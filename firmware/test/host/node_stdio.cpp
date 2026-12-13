// One node core on stdin/stdout (no radio): lets laptop tools be tested without hardware.
//   printf '%s\n' "$line" | ./node_stdio
#include <iostream>
#include <string>

#include "sim.h"

int main() {
  sim::Network net;
  net.add(0xA00001);
  std::string line;
  while (std::getline(std::cin, line)) {
    net.phone_says(0, line);
    net.run_ms(50);
  }
  for (const auto& l : net.platforms[0]->usb_out) std::cout << l << "\n";
}
