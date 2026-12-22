#pragma once

/*
  EStopLatch.h - emergency stop decision logic, free of hardware so it can be tested on a PC
  Part of Grbl_ESP32

  The button's normally closed contact holds the input at GND. Contact open = pressed, or a
  broken wire. Once tripped it stays latched until reset() with the contact closed again.
*/

#include <stdint.h>

class EStopLatch {
public:
    static const uint8_t SAMPLES = 5;  // equal readings needed, one per ms

    // One reading of the contact. Returns true when this reading trips the stop.
    bool sample(bool open) {
        if (open == _pressed) {
            _count = 0;
        } else if (++_count >= SAMPLES) {
            _count   = 0;
            _pressed = open;
        }
        if (_pressed && !_latched) {
            _latched = true;
            return true;
        }
        return false;
    }

    // Clears the stop. Refused while the button is in.
    bool reset() {
        if (_pressed) {
            return false;
        }
        _latched = false;
        return true;
    }

    bool pressed() const { return _pressed; }
    bool latched() const { return _latched; }

private:
    volatile bool    _pressed = false;
    volatile bool    _latched = false;
    volatile uint8_t _count   = 0;
};
