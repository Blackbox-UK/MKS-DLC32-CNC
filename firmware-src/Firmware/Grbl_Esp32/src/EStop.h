#pragma once

/*
  EStop.h - emergency stop button (normally closed contact between ESTOP_PIN and GND)
  Part of Grbl_ESP32

  Pressing the button stops the steppers and the spindle at once and latches. Until the button
  is released AND $EStop/Reset is sent, no G-code, jog, homing or unlock is accepted.
  Status reports carry |ES:1 (button in) or |ES:0 (released, waiting for the reset).
  Builds without ESTOP_PIN have no emergency stop: these functions then do nothing.
*/

void estop_init();     // call once, at the end of grbl_init()
bool estop_pressed();  // contact open (debounced)
bool estop_latched();  // stopped, not reset yet
bool estop_reset();    // false while the button is still in
