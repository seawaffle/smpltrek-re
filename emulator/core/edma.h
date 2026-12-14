#ifndef SMPLTREK_EMULATOR_EDMA_H
#define SMPLTREK_EMULATOR_EDMA_H
#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <functional>

// C6748 CC0 configuration and A/AB-synchronized increment-address transfers.
class Edma {
    // By offset, below the shadow regions and PaRAM: an array, as every audio sample's events look at several.
    struct Registers {
        std::array<uint32_t, 0x1098 / 4> words{};
        uint32_t &operator[](uint32_t offset) { return words.at(offset / 4); }
    } registers;
    std::array<std::array<uint32_t, 8>, 128> params{};
    uint32_t manual = 0;
    uint32_t chained = 0;   // CER: channels triggered by another channel's completion code (no EER needed)
    bool irq_high = false;
    bool work_pending = false;
    uint32_t stalled = 0;   // channels whose transfer waits for a transfer controller that is not enabled
    std::array<uint32_t, 2> requests{};   // transfer requests sent to each controller
    // Event queues (SPRUH79C 16.2.11): an event leaves ER for its queue, 16 entries deep, and the queue's controller
    // takes them in order, one at a time. A transfer with a duration holds the controller until `end`, and its
    // completion (IPR, chaining, `completed`) happens then. The data is copied when the transfer starts.
    std::array<std::deque<uint8_t>, 2> queues;
    std::array<uint32_t, 2> watermark{};   // the most entries each queue has held (QSTATn WM)
    struct Active { bool on = false; uint64_t end = 0; uint32_t interrupts = 0, chains = 0; int completed = -1; };
    std::array<Active, 2> active;
    void finish(Active &done);
    void transfer(unsigned channel, unsigned controller, uint64_t now);
    uint32_t access_mask(uint32_t offset, uint32_t &global);
    void refresh_interrupt(bool force = false);
public:
    Edma() { registers[0x620] = 0x1010; } // QWMTHRA resets to 0x1010 (SPRUH79C 16.4)
    std::function<void(uint32_t, uint32_t, uint32_t)> copy;
    std::function<void()> interrupt;
    std::function<void(unsigned)> completed; // a channel's PaRAM set ran out (CCNT reached 0)
    // Queue n's transfer requests go to transfer controller n (SPRUH79C 16.2.11: Q0 to TC0, Q1 to TC1), and a
    // channel's queue is its DMAQNUM field. `controller_ready(n)` says whether TCn can take one; while it cannot, the
    // event stays pending, and `waiting(channel, n)` is called once when the wait begins.
    std::function<bool(unsigned)> controller_ready;
    std::function<void(unsigned, unsigned)> waiting;
    // The cycles a transfer of `bytes` from `source` to `destination` holds its controller; unset or 0, none.
    std::function<uint64_t(uint32_t, uint32_t, uint32_t)> duration;
    bool busy(unsigned controller) const { return active.at(controller).on; }
    uint64_t next_event() const { return std::min(active[0].on ? active[0].end : UINT64_MAX, active[1].on ? active[1].end : UINT64_MAX); }
    uint32_t read(uint32_t offset);
    void write(uint32_t offset, uint32_t value);
    uint32_t transfer_requests(unsigned controller) const { return requests.at(controller); }
    void event(unsigned channel);
    void service(uint64_t now = 0);
};
#endif
