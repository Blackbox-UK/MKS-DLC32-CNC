// Test-only replacement for FluidNC/capture/GPIOCapabilities.cpp: every pin can do everything, so the
// ESP32's pin numbers and the stand-ins for the shift register outputs (gpio.40-47) all work.
#include "Platform.h"
#include "Pins/GPIOPinDetail.h"

namespace Pins {
    PinCapabilities GPIOPinDetail::GetDefaultCapabilities(pinnum_t index) {
        return PinCapabilities::Native | PinCapabilities::Input | PinCapabilities::Output | PinCapabilities::PullUp |
               PinCapabilities::PullDown | PinCapabilities::PWM | PinCapabilities::ISR | PinCapabilities::UART;
    }
}
