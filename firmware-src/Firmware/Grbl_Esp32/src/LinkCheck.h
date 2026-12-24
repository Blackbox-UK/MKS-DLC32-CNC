#pragma once

/*
  LinkCheck.h - checksums on job lines from the serial screen, free of hardware so it can be
  tested on a PC
  Part of Grbl_ESP32

  Spindle noise can change characters on the wire. A changed line is often still valid G-code,
  so the sender adds a line counter and a checksum, and only undamaged lines, in order, are run:

    G1X10Y5*0A3F7C    0A = counter (wraps at FF), 3F7C = CRC-16 of everything before it
    @S*hhcccc         start checking; the next line has counter hh + 1. Answered "ok"
    @E*hhcccc         stop checking, in its turn like any other line. Answered "ok"

  While checking is on:
    - a line that was run is answered "ok" or "error:n" as usual. After an error every later line
      gets that error too and is not run, because the moves would start from the wrong place
    - [RESEND:hh]  the line was damaged, or one before it is missing. Send again from counter hh
    - [LINE:hh]    answer to an empty line, or to one that has been run already: hh is next
  A reset ends it. Other clients, and this one before @S, are not affected.

  @F in place of @S starts a copy to the SD card instead: see CardJob.h. The lines after it are
  stored, and @R ends the copy and runs it.
*/

#include <stdint.h>
#include <string.h>

class LinkCheck {
public:
    enum Action : uint8_t {
        Plain,   // not checking: treat the line as always
        Run,     // undamaged and next in order: run it (the counter and checksum are cut off)
        Ok,      // start or stop: answer "ok"
        Refuse,  // an earlier line was rejected: answer with error()
        Line,    // answer [LINE:next()]
        Resend,  // answer [RESEND:next()]
        Copy,    // start a copy to the card
        Store,   // undamaged and next in order: store it (the counter and checksum are cut off)
        Start,   // the copy is complete: run it
    };

    Action line(char* s) {
        size_t  len = strlen(s);
        uint8_t seq;
        if (!trailer(s, len, seq)) {
            return !_active ? Plain : len ? Resend : Line;
        }
        len -= TRAILER;
        bool control = len == 2 && s[0] == '@';
        if (control && (s[1] == 'S' || s[1] == 'F') && !_locked) {
            _next    = seq + 1;
            _error   = 0;
            _copying = s[1] == 'F';
            _active  = true;
            return _copying ? Copy : Ok;
        }
        if (!_active) {
            return Plain;  // the G-code parser refuses it
        }
        if (seq != _next || _locked) {
            return int8_t(seq - _next) < 0 ? Line : Resend;
        }
        if (_error) {
            return Refuse;
        }
        _next++;
        if (control && s[1] == 'E') {
            _active = false;
            return Ok;
        }
        if (control && s[1] == 'R' && _copying) {
            return Start;
        }
        s[len] = '\0';
        return _copying ? Store : Run;
    }

    // The result of a line that was run.
    void result(uint8_t error) {
        if (_active && error) {
            _error = error;
        }
    }

    // While the copied program runs: nothing but answers about lines already taken.
    void lock() { _locked = true; }

    void    stop() { _active = _locked = _copying = false; }
    bool    active() const { return _active; }
    uint8_t next() const { return _next; }
    uint8_t error() const { return _error; }

    static uint16_t crc(const char* s, size_t len) {  // CRC-16/CCITT-FALSE
        uint16_t c = 0xFFFF;
        while (len--) {
            c ^= uint16_t(uint8_t(*s++)) << 8;
            for (int i = 0; i < 8; i++) {
                c = c & 0x8000 ? (c << 1) ^ 0x1021 : c << 1;
            }
        }
        return c;
    }

    // Writes a line with its counter, checksum and line end to `to`; returns the length.
    // Room is needed for TRAILER + 2 more characters than the text has.
    static size_t frame(char* to, const char* text, uint8_t seq) {
        static const char digits[] = "0123456789ABCDEF";
        size_t            len      = strlen(text);
        memcpy(to, text, len);
        to[len++]  = '*';
        to[len++]  = digits[seq >> 4];
        to[len++]  = digits[seq & 15];
        uint16_t c = crc(to, len);
        for (int shift = 12; shift >= 0; shift -= 4) {
            to[len++] = digits[(c >> shift) & 15];
        }
        to[len++] = '\n';
        to[len]   = '\0';
        return len;
    }

    // The reverse, for a line without its line end. False if it is damaged.
    static bool unframe(char* s, uint8_t& seq) {
        size_t len = strlen(s);
        if (!trailer(s, len, seq)) {
            return false;
        }
        s[len - TRAILER] = '\0';
        return true;
    }

private:
    static const size_t TRAILER = 7;  // *hhcccc

    static int hex(const char* s, int n) {
        int v = 0;
        while (n--) {
            char c = *s++;
            int  d = c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
            if (d < 0) {
                return -1;
            }
            v = v * 16 + d;
        }
        return v;
    }

    static bool trailer(const char* s, size_t len, uint8_t& seq) {
        if (len < TRAILER || s[len - TRAILER] != '*') {
            return false;
        }
        int n = hex(s + len - 6, 2);
        int c = hex(s + len - 4, 4);
        seq   = uint8_t(n);
        return n >= 0 && c >= 0 && crc(s, len - 4) == c;
    }

    volatile bool _active  = false;
    bool          _copying = false;
    bool          _locked  = false;
    uint8_t       _next    = 0;
    uint8_t       _error   = 0;
};

// Real-time commands are single characters that act at once, so noise can make one out of a
// letter in a line: X with one bit changed is a reset. The sender never puts one inside a line.
// One that arrives there waits a moment: if the line goes on, it was noise.
class NoiseFilter {
public:
    // The UART driver hands bytes over in blocks of up to 120, 10.4 ms apart at 115200 baud, so
    // the rest of a line can arrive that much later.
    static const uint32_t WAIT_MS = 25;

    // A character of a line, or its end.
    void text(uint8_t c) {
        _in_line = c != '\n' && c != '\r';
        _waiting = -1;
    }

    // A real-time command. True: act on it now.
    bool command(uint8_t c, uint32_t now) {
        if (!_in_line) {
            return true;
        }
        if (_waiting != RESET) {
            _waiting = c;
            _since   = now;
        }
        return false;
    }

    // Call regularly: a command that has waited long enough, or -1.
    int due(uint32_t now) {
        if (_waiting < 0 || now - _since < WAIT_MS) {
            return -1;
        }
        int c    = _waiting;
        _waiting = -1;
        return c;
    }

private:
    static const int RESET = 0x18;
    bool             _in_line = false;
    int              _waiting = -1;
    uint32_t         _since   = 0;
};
