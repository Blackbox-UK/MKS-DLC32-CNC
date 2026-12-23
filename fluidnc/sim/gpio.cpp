// Test-only replacement for FluidNC/capture/gpio.cpp: a simulated 3018.
//
// The stock host build has no inputs at all. This one counts the step pulses the real stepper code
// sends, works out where the machine physically is, and closes the limit switches there, so homing,
// hard limits, the probe and the E-stop can all be tested on a PC. It never goes on the board.
//
// Control file sim_pins.txt in the working directory, words separated by spaces or newlines:
//   estop       E-stop button pressed (contact open)
//   probe       tool touching the plate
//   x y z       that axis's limit switch held closed by hand
//   x5 y5 z5    a pulse of 5 ms (any number) on that switch's wire, once, when the word appears
//   plate=-20   the probe plate's height: probe closes when Z is at or below this
// Output file sim_out.txt: physical X Y Z in mm (0 = at the MAX switch).

#include "Platform.h"
#include "Pin.h"
#include "Protocol.h"
#include "Driver/fluidnc_gpio.h"

#include <atomic>
#include <chrono>
#include <cmath>
#include <fstream>
#include <string>

struct SimAxis {
    int                  step, dir, limit;
    bool                 negLevel;  // direction pin level that moves the real machine negative
    double               travel;    // switch to switch
    std::atomic<int64_t> steps;
};
static const double STEPS_PER_MM = 800;
// I2SO.n is gpio.(40+n) in the host config. Y and Z are wired reversed, as on the machine ($3=6).
static SimAxis axes[3] = {
    { 41, 42, 36, true, 270, { int64_t(-50 * STEPS_PER_MM) } },
    { 45, 46, 35, false, 312, { int64_t(-60 * STEPS_PER_MM) } },
    { 43, 44, 34, false, 44, { int64_t(-20 * STEPS_PER_MM) } },
};
static std::atomic<bool> out_level[64];
static bool              held[3], estop, probe;
static std::string       pulse[3];
static std::chrono::steady_clock::time_point pulse_end[3];
static double            plate = -1e9;

static double mm(int a) {
    return axes[a].steps / STEPS_PER_MM;
}

static void read_control() {
    static auto next = std::chrono::steady_clock::now();
    auto        now  = std::chrono::steady_clock::now();
    if (now < next) {
        return;
    }
    next = now + std::chrono::milliseconds(5);
    std::ifstream f("sim_pins.txt");
    bool          h[3] = { false, false, false }, e = false, p = false;
    double        pl = -1e9;
    std::string   w, pulses[3];
    while (f >> w) {
        if (w == "estop") {
            e = true;
        } else if (w == "probe") {
            p = true;
        } else if (w.rfind("plate=", 0) == 0) {
            pl = atof(w.c_str() + 6);
        } else if (w.size() == 1 && w[0] >= 'x' && w[0] <= 'z') {
            h[w[0] - 'x'] = true;
        } else if (w[0] >= 'x' && w[0] <= 'z' && isdigit(w[1])) {
            pulses[w[0] - 'x'] = w;
        }
    }
    for (int i = 0; i < 3; i++) {
        held[i] = h[i];
        if (pulses[i] != pulse[i]) {
            pulse[i] = pulses[i];
            if (!pulse[i].empty()) {
                pulse_end[i] = now + std::chrono::milliseconds(atoi(pulse[i].c_str() + 1));
            }
        }
    }
    estop = e;
    probe = p;
    plate = pl;
    std::ofstream o("sim_out.txt");
    o << mm(0) << " " << mm(1) << " " << mm(2) << "\n";
}

static bool pin_level(int pin) {
    for (int a = 0; a < 3; a++) {
        if (pin == axes[a].limit) {  // NO contact to ground with a pull-up
            double p = mm(a);
            return !(held[a] || std::chrono::steady_clock::now() < pulse_end[a] || p >= 0 || p <= -axes[a].travel);
        }
    }
    if (pin == 22) {
        return !(probe || mm(2) <= plate);
    }
    if (pin == 4) {
        return estop;  // NC contact to ground: open reads high
    }
    return true;
}

void gpio_write(pinnum_t pin, bool value) {
    bool was = out_level[pin].exchange(value);
    if (value && !was) {
        for (auto& a : axes) {
            if (pin == a.step) {
                a.steps += (out_level[a.dir] == a.negLevel) ? -1 : 1;
            }
        }
    }
}
bool gpio_read(pinnum_t pin) {
    read_control();
    return pin_level(pin);
}
void gpio_mode(pinnum_t pin, bool input, bool output, bool pullup, bool pulldown, bool opendrain) {}
void gpio_drive_strength(pinnum_t pin, uint8_t strength) {}
void gpio_route(pinnum_t pin, uint32_t signal) {}

static void* args[64];
static bool  inverted[64], current[64];

void gpio_set_event(int32_t n, void* arg, bool invert) {
    args[n]     = arg;
    inverted[n] = invert;
    current[n]  = !(pin_level(n) ^ invert);  // the first poll reports the current state
}
void gpio_clear_event(int32_t n) {
    args[n] = nullptr;
}
void gpio_disarm(int32_t n) {}
void gpio_rearm(int32_t n) {}

void poll_gpios() {
    read_control();
    for (int n = 0; n < 64; n++) {
        if (args[n]) {
            bool active = pin_level(n) ^ inverted[n];
            if (active != current[n]) {
                current[n] = active;
                protocol_send_event(active ? &pinActiveEvent : &pinInactiveEvent, args[n]);
            }
        }
    }
}
