/*
  EStop.cpp - emergency stop button (normally closed contact between ESTOP_PIN and GND)
  Part of Grbl_ESP32
*/

#include "Grbl.h"
#include "EStop.h"
#include "EStopLatch.h"

#ifdef ESTOP_PIN

static EStopLatch   estop;
static portMUX_TYPE estop_mux = portMUX_INITIALIZER_UNLOCKED;  // sample() and reset() run in different tasks

static bool estop_sample() {
    bool open = digitalRead(ESTOP_PIN);  // pulled up: high = contact open
    portENTER_CRITICAL(&estop_mux);
    bool tripped = estop.sample(open);
    portEXIT_CRITICAL(&estop_mux);
    return tripped;
}

static bool in_motion() {
    switch (sys.state) {
        case State::Cycle:
        case State::Hold:
        case State::Homing:
        case State::Jog:
        case State::SafetyDoor:
            return true;
        default:
            return false;
    }
}

// Polled in its own task, above the main loop's priority, so it works whatever that is doing.
static void estopTask(void* pvParameters) {
    while (true) {
        bool tripped = estop_sample();
        // The second case should not happen (everything is blocked while latched): stop again.
        if (tripped || (estop.latched() && in_motion() && !sys_rt_exec_state.bit.reset)) {
            mc_reset();  // steppers and spindle off, SD job closed
            sys_rt_exec_alarm = ExecAlarm::EStop;
        }
        vTaskDelay(1 / portTICK_RATE_MS);
    }
}

void estop_init() {
    pinMode(ESTOP_PIN, INPUT_PULLUP);
    // Button already in (or not wired) at power-up: start stopped.
    for (int i = 0; i < 2 * EStopLatch::SAMPLES; i++) {
        delay(1);
        estop_sample();
    }
    if (estop.latched()) {
        sys.state = State::Alarm;
    }
    grbl_msg_sendf(CLIENT_SERIAL, MsgLevel::Info, "E-stop (NC) on pin %s", pinName(ESTOP_PIN).c_str());
    xTaskCreate(estopTask,
                "estopTask",
                4096,
                NULL,
                6,  // priority: above limitCheckTask and clientCheckTask
                NULL);
}

bool estop_pressed() {
    return estop.pressed();
}

bool estop_latched() {
    return estop.latched();
}

bool estop_reset() {
    portENTER_CRITICAL(&estop_mux);
    bool ok = estop.reset();
    portEXIT_CRITICAL(&estop_mux);
    return ok;
}

#else

void estop_init() {}
bool estop_pressed() {
    return false;
}
bool estop_latched() {
    return false;
}
bool estop_reset() {
    return true;
}

#endif
