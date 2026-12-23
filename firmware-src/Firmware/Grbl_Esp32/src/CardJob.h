#pragma once

/*
  CardJob.h - programs the serial screen copies to the SD card and the controller runs from there,
  free of hardware so it can be tested on a PC
  Part of Grbl_ESP32

  A program sent line by line while it is being cut is at the mercy of spindle noise on the wire.
  So the sender copies all of it first, with the machine at rest, using the checked lines of
  LinkCheck.h:

    @F*hhcccc         start copying. "ok", or error:60 without a card, error:8 if not idle
    G1X10Y5*0A3F7C    a line of the program. "ok" once it is taken, error:66 if the card fails
    @R*hhcccc         the end: check the whole file, then run it. "ok", or error:61

  The lines are stored with their counter and checksum, and checked again just before they are
  run, so a damaged card or bad read stops the job instead of making a wrong move.

  While there is a card job, every status report has |Job:<lines taken>,<lines in the program>,<state>
    S      copying
    R      running (or held: see the machine state)
    D      every line has been run
    E<n>   the last line taken was rejected with error n. The machine has been put on hold
  D and E stay until the next reset or job. A reset ends the job and the field goes away.

  While a job runs the sender doubles every real-time command except ? and !, because noise that
  resumes, resets or overrides is worse than noise that pauses.
*/

#include <stdint.h>
#include <string.h>
#include "LinkCheck.h"

class CardFile {
public:
    virtual bool create()                              = 0;
    virtual bool write(const char* data, size_t len)   = 0;
    virtual bool open()                                = 0;  // for reading; also to try again after a bad read
    virtual int  read(uint32_t pos, char* to, int len) = 0;  // bytes read, 0 at the end, -1 if it fails
    virtual void close()                               = 0;
};

class CardJob {
public:
    enum State : uint8_t { None, Storing, Running, Done, Failed };
    enum Next : uint8_t { Line, End, Bad };

    explicit CardJob(CardFile& file) : _file(file) {}

    bool begin() {
        stop();
        if (!_file.create()) {
            _file.close();
            return false;
        }
        _fill = 0;
        _line = _total = 0;
        _error = 0;
        _state = Storing;
        return true;
    }

    // A line of the program, without its counter and checksum.
    bool store(const char* text) {
        if (!put(text, _total + 1)) {
            return false;
        }
        _total = _total + 1;
        return true;
    }

    // The end of the program: finish the file, then read it all back.
    bool finish() {
        if (!put(END, _total + 1) || !_file.write(_buf, _fill)) {
            return false;
        }
        _file.close();
        char     line[MAX_LINE];
        uint32_t n = 0;
        Next     next;
        rewind();
        if (!_file.open()) {
            return false;
        }
        while ((next = read(line, n + 1)) == Line) {
            n++;
        }
        rewind();
        return next == End && n == _total;
    }

    void run() { _state = Running; }

    // The next line to run, into a buffer of MAX_LINE.
    Next next(char* line) {
        Next result = read(line, _line + 1);
        if (result == Line) {
            _line = _line + 1;
        }
        return result;
    }

    void done() {
        _file.close();
        _state = Done;
    }

    void fail(uint8_t error) {
        _file.close();
        _error = error;
        _state = Failed;
    }

    void stop() {
        if (_state != None) {
            _file.close();
        }
        _state = None;
    }

    State    state() const { return _state; }
    bool     busy() const { return _state == Storing || _state == Running; }
    bool     guarded() const { return _state == Running || _state == Failed; }
    uint32_t line() const { return _line; }
    uint32_t total() const { return _total; }
    uint8_t  error() const { return _error; }

    static const int MAX_LINE = 264;  // LINE_BUFFER_SIZE and the counter and checksum

private:
    static constexpr const char* END   = "@R";
    static const int             TRIES = 4;

    bool put(const char* text, uint32_t number) {
        char   line[MAX_LINE];
        size_t len = LinkCheck::frame(line, text, uint8_t(number));
        for (size_t i = 0; i < len; i++) {
            _buf[_fill++] = line[i];
            if (_fill == sizeof(_buf)) {
                _fill = 0;
                if (!_file.write(_buf, sizeof(_buf))) {
                    return false;
                }
            }
        }
        return true;
    }

    void rewind() { _pos = _at = _fill = 0; }

    // _pos: where the line starts. _buf holds _fill bytes of the file from _at on.
    Next read(char* line, uint32_t number) {
        for (int i = 0; i < TRIES; i++) {
            if (i) {
                _fill = 0;  // don't trust what is in the buffer either
                _file.close();
                if (!_file.open()) {
                    continue;
                }
            }
            uint32_t pos = _pos;
            int      len = fetch(line, pos);
            uint8_t  seq;
            if (len < 0 || !LinkCheck::unframe(line, seq) || seq != uint8_t(number)) {
                continue;
            }
            _pos = pos;
            return strcmp(line, END) ? Line : End;
        }
        return Bad;
    }

    int fetch(char* line, uint32_t& pos) {
        for (int len = 0; len < MAX_LINE; len++) {
            if (pos < _at || pos >= _at + _fill) {
                int n = _file.read(pos, _buf, sizeof(_buf));
                _at   = pos;
                _fill = n > 0 ? n : 0;
                if (n <= 0) {
                    return -1;  // the file ends with END, so this is never the right place to stop
                }
            }
            char c = _buf[pos++ - _at];
            if (c == '\n') {
                line[len] = '\0';
                return len;
            }
            line[len] = c;
        }
        return -1;
    }

    CardFile&         _file;
    volatile State    _state = None;
    volatile uint32_t _line  = 0;
    volatile uint32_t _total = 0;
    volatile uint8_t  _error = 0;
    char              _buf[512];
    uint32_t          _fill = 0;
    uint32_t          _at   = 0;
    uint32_t          _pos  = 0;
};

// True for the second of two equal real-time commands in a row.
class DoubleCommand {
public:
    static const uint32_t WITHIN_MS = 100;

    bool command(uint8_t c, uint32_t now) {
        if (_first == c && now - _at < WITHIN_MS) {
            _first = -1;
            return true;
        }
        _first = c;
        _at    = now;
        return false;
    }

private:
    int      _first = -1;
    uint32_t _at    = 0;
};
