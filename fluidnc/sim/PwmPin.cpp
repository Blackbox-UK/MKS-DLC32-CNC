// Test-only replacement for FluidNC/capture/PwmPin.cpp: writes the spindle duty to sim_pwm.txt.
#include "Driver/PwmPin.h"
#include "Config.h"

#include <fstream>

PwmPin::PwmPin(pinnum_t gpio, bool invert, uint32_t frequency) : _gpio(gpio), _frequency(frequency) {
    _period = 1000000 / frequency;
}

// cppcheck-suppress unusedFunction
void PwmPin::setDuty(uint32_t duty) {
    std::ofstream("sim_pwm.txt") << double(duty) / _period << "\n";
}

PwmPin::~PwmPin() {}
