// PC test of the DLC32's emergency stop logic:
//   g++ -Wall -o /tmp/t tools/test_estop_latch.cpp && /tmp/t
#undef NDEBUG
#include "../firmware-src/Firmware/Grbl_Esp32/src/EStopLatch.h"
#include <assert.h>
#include <stdio.h>

static bool feed(EStopLatch& e, bool open, int n) {
    bool tripped = false;
    while (n--) {
        tripped |= e.sample(open);
    }
    return tripped;
}

int main() {
    const int N = EStopLatch::SAMPLES;
    EStopLatch e;
    assert(!feed(e, false, 100) && !e.latched());  // contact closed: runs
    assert(!feed(e, true, N - 1));                 // spikes shorter than the debounce
    assert(!feed(e, false, 1));
    assert(!feed(e, true, N - 1));
    assert(!feed(e, false, 1) && !e.latched());
    assert(feed(e, true, N));                      // pressed: trips, once
    assert(!feed(e, true, 100));
    assert(e.pressed() && e.latched());
    assert(!e.reset() && e.latched());             // no reset while the button is in
    feed(e, false, N);
    assert(!e.pressed() && e.latched());           // released: still latched
    feed(e, true, N);
    assert(!e.reset());                            // pressed again before the reset
    feed(e, false, N);
    assert(e.reset() && !e.latched());
    assert(!feed(e, false, 100));
    assert(feed(e, true, N));                      // and it trips again
    puts("E-stop latch: OK");
}
