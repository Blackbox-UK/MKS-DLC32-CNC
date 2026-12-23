// PC test of the DLC32's job line checksums:
//   g++ -Wall -o /tmp/t tools/test_link_check.cpp && /tmp/t
#undef NDEBUG
#include "../firmware-src/Firmware/Grbl_Esp32/src/LinkCheck.h"
#include <assert.h>
#include <stdio.h>

static char buf[256];

static LinkCheck::Action send(LinkCheck& k, const char* text, int seq, int flip = -1) {
    int n = sprintf(buf, "%s*%02X", text, seq & 0xFF);
    sprintf(buf + n, "%04X", LinkCheck::crc(buf, n));
    if (flip >= 0) {
        buf[flip / 8] ^= 1 << (flip % 8);
    }
    return k.line(buf);
}

static LinkCheck::Action plain(LinkCheck& k, const char* text) {
    return k.line(strcpy(buf, text));
}

int main() {
    typedef LinkCheck L;
    assert(L::crc("123456789", 9) == 0x29B1);  // the standard check value
    L k;
    assert(plain(k, "G1 X1") == L::Plain && plain(k, "") == L::Plain && !k.active());
    assert(send(k, "G1X1", 1) == L::Plain);  // not started
    assert(send(k, "@S", 0) == L::Ok && k.active());
    assert(send(k, "G1X10", 1) == L::Run && !strcmp(buf, "G1X10"));
    assert(send(k, "G1X10", 1) == L::Line && k.next() == 2);   // sent twice: not run twice
    assert(send(k, "G1X12", 3) == L::Resend && k.next() == 2);  // one is missing
    assert(plain(k, "G1X12") == L::Resend && plain(k, "") == L::Line);
    for (int i = 0; i < 12 * 8; i++) {  // any one changed bit is caught
        assert(send(k, "G1X12", 2, i) == L::Resend && k.next() == 2);
    }
    for (int i = 2; i < 700; i++) {  // the counter wraps
        assert(send(k, "G1X12", i) == L::Run);
    }
    k.result(0);
    assert(send(k, "G1X1", 700) == L::Run);
    k.result(33);
    assert(send(k, "G1X1", 701) == L::Refuse && k.error() == 33);  // nothing runs after an error
    assert(send(k, "@E", 701) == L::Refuse);
    assert(send(k, "@S", 9) == L::Ok && send(k, "@E", 11) == L::Resend && k.active());
    assert(send(k, "@E", 10) == L::Ok && !k.active() && plain(k, "G1 X1") == L::Plain);

    NoiseFilter f;
    assert(f.command('!', 0));  // between lines
    f.text('G');
    assert(!f.command(0x18, 100) && f.due(112) == -1);
    f.text('1');
    assert(f.due(200) == -1);  // the line went on: noise
    assert(!f.command('!', 300) && !f.command(0x18, 301) && !f.command('~', 302));
    assert(f.due(311) == -1 && f.due(326) == 0x18 && f.due(400) == -1);  // a real stop after a lost line end still works
    f.text('\n');
    assert(f.command(0x18, 500));
    puts("Link check: OK");
}
