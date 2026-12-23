/*
  CardJob.cpp - the SD card and the machine side of CardJob.h
  Part of Grbl_ESP32
*/

#include "Grbl.h"

#if defined(MKS_SERIAL_SCREEN) && defined(ENABLE_SD_CARD)

#    include <SD.h>

// Not a G-code name, so that $SD/List doesn't offer it: the lines in it have checksums.
static const char* const CARD_JOB_PATH = "/PIJOB.TMP";

class SdJobFile : public CardFile {
public:
    bool create() override {
        _file = SD.open(CARD_JOB_PATH, FILE_WRITE);
        return bool(_file);
    }
    bool write(const char* data, size_t len) override { return len == 0 || _file.write((const uint8_t*)data, len) == len; }
    bool open() override {
        _file = SD.open(CARD_JOB_PATH, FILE_READ);
        _pos  = 0;
        _size = _file ? _file.size() : 0;
        return bool(_file);
    }
    int read(uint32_t pos, char* to, int len) override {
        if (!_file) {
            return -1;
        }
        if (pos >= _size) {
            return 0;
        }
        if (pos != _pos && !_file.seek(pos)) {
            return -1;
        }
        size_t want = min(uint32_t(len), _size - pos);
        if (_file.read((uint8_t*)to, want) != want) {
            _pos = UINT32_MAX;
            return -1;
        }
        _pos = pos + want;
        return want;
    }
    void close() override {
        if (_file) {
            _file.close();
        }
    }

private:
    File     _file;
    uint32_t _pos  = 0;
    uint32_t _size = 0;
};

static SdJobFile job_file;
CardJob          card_job(job_file);

static volatile uint32_t screen_heard = 0;  // when the screen last asked for the status

void card_job_heard() {
    screen_heard = millis();
}

// The Stop and Pause buttons are on the screen, so don't carry on without it.
void card_job_watch() {
    if (card_job.state() == CardJob::Running && sys.state == State::Cycle && !sys_rt_exec_state.bit.feedHold &&
        millis() - screen_heard > CARD_JOB_SCREEN_LOST_MS) {
        sys_rt_exec_state.bit.feedHold = true;
        grbl_msg_sendf(CLIENT_ALL, MsgLevel::Info, "No contact with the screen: job on hold");
    }
}

Error card_job_begin() {
    if (estop_latched()) {
        return Error::EStop;
    }
    if (sys.state != State::Idle) {
        return Error::IdleError;
    }
    card_job.stop();
    SDState card = get_sd_state(true);  // mounts it
    if (card != SDState::Idle) {
        return card == SDState::NotPresent ? Error::FsFailedMount : Error::FsFailedBusy;
    }
    return card_job.begin() ? Error::Ok : Error::FsFailedOpenFile;
}

Error card_job_start() {
    if (estop_latched()) {
        return Error::EStop;
    }
    if (sys.state != State::Idle) {
        return Error::IdleError;
    }
    if (!card_job.finish()) {
        return Error::FsFailedRead;
    }
    card_job_heard();
    card_job.run();
    return Error::Ok;
}

static void rejected(Error error) {
    card_job.fail(static_cast<uint8_t>(error));
    screen_check.stop();
    if (!sys.abort && !sys_rt_exec_state.bit.reset) {
        sys_rt_exec_state.bit.feedHold = true;  // don't finish the moves before it, and wait for a decision
        grbl_msg_sendf(CLIENT_ALL, MsgLevel::Info, "Error %d in line %d of the job", static_cast<int>(error), card_job.line());
    }
}

// Runs the next line of the job. Called from the main loop, which ends the job itself after a reset.
void card_job_run_line() {
    if (card_job.state() != CardJob::Running) {
        return;
    }
    protocol_execute_realtime();
    if (sys.abort) {
        return;
    }
    char line[CardJob::MAX_LINE];
    switch (card_job.next(line)) {
        case CardJob::Line: {
            Error result = execute_line(line, CLIENT_SCREEN, WebUI::AuthenticationLevel::LEVEL_GUEST);
            if (result != Error::Ok) {
                rejected(result);
            }
            break;
        }
        case CardJob::End:
            protocol_buffer_synchronize();
            if (!sys.abort) {
                card_job.done();
                screen_check.stop();
            }
            break;
        case CardJob::Bad:
            rejected(Error::FsFailedRead);
            break;
    }
}

void card_job_status(char* to, size_t size) {
    unsigned line = card_job.line(), total = card_job.total();
    switch (card_job.state()) {
        case CardJob::None: *to = '\0'; break;
        case CardJob::Storing: snprintf(to, size, "|Job:%u,%u,S", line, total); break;
        case CardJob::Running: snprintf(to, size, "|Job:%u,%u,R", line, total); break;
        case CardJob::Done: snprintf(to, size, "|Job:%u,%u,D", line, total); break;
        case CardJob::Failed: snprintf(to, size, "|Job:%u,%u,E%u", line, total, card_job.error()); break;
    }
}

#endif
