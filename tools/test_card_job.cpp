// PC test of programs run from the DLC32's SD card:
//   g++ -Wall -o /tmp/t tools/test_card_job.cpp && /tmp/t
#undef NDEBUG
#include "../firmware-src/Firmware/Grbl_Esp32/src/CardJob.h"
#include <assert.h>
#include <stdio.h>
#include <string>

struct FakeCard : CardFile {
    std::string data;
    bool        fitted = true;
    size_t      room   = 1 << 30;
    int         bad_reads = 0;   // this many reads return damaged data
    int         no_reads  = 0;   // this many reads fail
    int         opens     = 0;
    bool        is_open   = false;

    bool create() override {
        data.clear();
        return is_open = fitted;
    }
    bool write(const char* d, size_t len) override {
        if (data.size() + len > room) {
            return false;
        }
        data.append(d, len);
        return true;
    }
    bool open() override {
        opens++;
        return is_open = fitted;
    }
    int read(uint32_t pos, char* to, int len) override {
        assert(is_open);
        if (no_reads) {
            no_reads--;
            return -1;
        }
        if (pos >= data.size()) {
            return 0;
        }
        int n = data.copy(to, len, pos);
        if (bad_reads) {
            bad_reads--;
            to[n / 2] ^= 4;
        }
        return n;
    }
    void close() override { is_open = false; }
};

static char line[CardJob::MAX_LINE];

static std::string text(int i) {
    return "G1X" + std::to_string(i) + "Y" + std::string(i % 40, '1');
}

static void copy(CardJob& job, int n) {
    assert(job.begin());
    for (int i = 0; i < n; i++) {
        assert(job.store(text(i).c_str()));
    }
}

static void runs(CardJob& job, int from, int n) {
    for (int i = from; i < n; i++) {
        assert(job.next(line) == CardJob::Line && line == text(i) && job.line() == unsigned(i + 1));
    }
}

int main() {
    FakeCard card;
    CardJob  job(card);

    // 3000 lines: many buffers, and the counter wraps
    copy(job, 3000);
    assert(job.state() == CardJob::Storing && job.busy() && job.finish() && job.total() == 3000);
    job.run();
    assert(job.guarded() && job.line() == 0);
    runs(job, 0, 1000);
    card.bad_reads = 2;  // read again
    runs(job, 1000, 2000);
    card.no_reads = 3;
    runs(job, 2000, 3000);
    assert(!card.bad_reads && !card.no_reads);
    assert(job.next(line) == CardJob::End);
    job.done();
    assert(job.state() == CardJob::Done && !job.busy() && !card.is_open);

    // nothing, and the longest line the controller takes
    copy(job, 0);
    assert(job.finish());
    job.run();
    assert(job.next(line) == CardJob::End);
    std::string longest(248, 'X');
    assert(job.begin() && job.store(longest.c_str()) && job.finish());
    assert(job.next(line) == CardJob::Line && line == longest && job.next(line) == CardJob::End);

    // a damaged file never starts, wherever the damage is
    copy(job, 60);
    assert(job.finish());
    std::string good = card.data;
    for (size_t i = 0; i < good.size(); i++) {
        for (int bit = 0; bit < 8; bit++) {
            copy(job, 60);
            assert(job.finish());
            card.data[i] ^= 1 << bit;
            job.run();
            int  n = 0;
            CardJob::Next next;
            while ((next = job.next(line)) == CardJob::Line) {
                assert(line == text(n));  // no wrong line gets through
                n++;
            }
            // the buffer read before the damage may still be good: then all of it ran
            assert(next == CardJob::Bad || (next == CardJob::End && n == 60));
        }
    }
    // cut short, or a block of another job
    for (size_t len = 0; len < good.size(); len += 7) {
        copy(job, 60);
        assert(job.finish());
        card.data.resize(len);
        job.run();
        while (job.next(line) == CardJob::Line) {}
        assert(job.next(line) == CardJob::Bad);
    }

    // the card fails or is full
    card.fitted = false;
    assert(!job.begin() && job.state() == CardJob::None);
    card.fitted = true;
    card.room   = 2000;
    assert(job.begin());
    int i = 0;
    while (job.store(text(i).c_str())) {
        i++;
        assert(i < 200);
    }
    card.room = 1 << 30;
    copy(job, 10);
    card.no_reads = 100;
    assert(!job.finish());
    card.no_reads = 0;

    // rejected line, then a stop
    copy(job, 10);
    assert(job.finish());
    job.run();
    runs(job, 0, 4);
    job.fail(33);
    assert(job.state() == CardJob::Failed && job.guarded() && !job.busy() && job.error() == 33 && job.line() == 4);
    job.stop();
    assert(job.state() == CardJob::None && !job.guarded());

    // the wire: a copy with LinkCheck.h
    typedef LinkCheck L;
    L    k;
    char w[300];
    auto send = [&](const char* s, int seq) {
        w[L::frame(w, s, seq) - 1] = '\0';
        return k.line(w);
    };
    assert(send("@F", 0) == L::Copy && k.active());
    assert(send("G1X1", 1) == L::Store && !strcmp(w, "G1X1"));
    assert(send("G1X1", 1) == L::Line && send("G1X2", 3) == L::Resend);
    assert(send("@F", 0) == L::Copy && send("G1X1", 1) == L::Store);  // starts again
    assert(send("@E", 2) == L::Ok && !k.active());                    // given up
    assert(send("@F", 0) == L::Copy && send("G1X1", 1) == L::Store);
    k.result(66);
    assert(send("@R", 2) == L::Refuse && k.error() == 66);
    assert(send("@F", 0) == L::Copy && send("G1X1", 1) == L::Store && send("@R", 2) == L::Start);
    k.lock();
    assert(send("@R", 2) == L::Line && k.next() == 3);  // the "ok" was lost
    assert(send("G0X9", 3) == L::Resend && send("@F", 0) == L::Line && send("@S", 200) != L::Ok);
    assert(k.line(strcpy(w, "G0X9")) == L::Resend && k.line(strcpy(w, "$H")) == L::Resend);
    k.stop();
    assert(k.line(strcpy(w, "$H")) == L::Plain);
    assert(send("@S", 0) == L::Ok && send("@R", 1) == L::Run);  // @R only after @F

    DoubleCommand d;
    assert(!d.command(0x18, 0) && d.command(0x18, 1) && !d.command(0x18, 2));
    assert(!d.command('~', 3) && !d.command(0x18, 4) && !d.command(0x18, 500) && d.command(0x18, 501));
    puts("Card job: OK");
}
