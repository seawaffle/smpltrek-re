#include "mcasp.h"
#include <stdexcept>
#include <utility>

namespace {
bool control(uint32_t offset) {
    return offset == 0x10 || offset == 0x14 || offset == 0x44 || offset == 0x48 || offset == 0x4c || offset == 0x50 ||
        (offset >= 0x60 && offset <= 0x8c && !(offset & 3)) ||
        (offset >= 0xa0 && offset <= 0xcc && !(offset & 3)) ||
        (offset >= 0x180 && offset < 0x1c0 && !(offset & 3));
}
}
// The module's own reset (its PSC module in SwRstDisable or SyncReset): the registers and the serialisers. The
// audio captured so far and the input stream are the harness's and stay.
void Mcasp::module_reset() {
    regs = {}; tx.reset(); rx.reset(); tx_due = rx_due = UINT64_MAX;
    wfifoctl = rfifoctl = 0x1004; write_owed = read_owed = 0; wfifo.clear(); rfifo.clear();
    // SPRUH79C reset values: ACLKRCTL 0x20, AHCLKRCTL 0x8000, ACLKXCTL 0x60, AHCLKXCTL 0x8000.
    regs[0x70 / 4] = 0x20; regs[0x74 / 4] = 0x8000; regs[0xb0 / 4] = 0x60; regs[0xb4 / 4] = 0x8000;
    tx_slot = rx_slot = 0; tx_notified = rx_notified = irq = tx_failed = false;
}
void Mcasp::reset() {
    module_reset();
    transmitted = received = underruns = overruns = 0; output.clear();
    input.clear(); input_position = 0; input_loop = false;
    input_words = padding_words = nonzero_input_words = 0;
}
void Mcasp::load_input(const uint8_t *data, uint32_t size, bool loop) {
    if (received) throw std::runtime_error("audio input must be configured before the first received slot");
    if (!data || !size || size % 8 || size > 64 * 1024 * 1024)
        throw std::runtime_error("audio input requires complete 32-bit slot pairs, up to 64 MiB");
    std::vector<uint32_t> words(size / 4);
    for (uint32_t i = 0; i < words.size(); i++)
        for (unsigned byte = 0; byte < 4; byte++) words[i] |= uint32_t(data[i * 4 + byte]) << (byte * 8);
    input = std::move(words); input_position = 0; input_loop = loop;
    input_words = padding_words = nonzero_input_words = 0;
}
void Mcasp::input_stats(uint64_t *fields) const {
    fields[0] = input.size(); fields[1] = input_position; fields[2] = input_loop;
    fields[3] = input_words; fields[4] = padding_words; fields[5] = nonzero_input_words;
}
uint32_t Mcasp::status(bool receive) const {
    uint32_t value = regs[(receive ? 0x80 : 0xc0) / 4] & ~0x108u;
    if (value & 0x87) value |= 0x100;
    return value | (regs[(receive ? 0x84 : 0xc4) / 4] & 1) * 8;
}
// The audio FIFO's two jobs. Towards the McASP it answers each of the McASP's own requests with one word (WNUMDMA,
// RNUMDMA = 1: this profile has one serialiser each way) as soon as it can. Towards the host it asks for WNUMEVT
// words when it has room for them, or offers RNUMEVT when it holds them, and asks again only once those have been
// written or read (the event pacer).
void Mcasp::pump() {
    if (wfifoctl & 0x10000) {
        if (!tx && (regs[0x44 / 4] & 0x400) && !wfifo.empty()) { tx = wfifo.front(); wfifo.pop_front(); regs[0xc0 / 4] &= ~32u; }
        uint32_t words = wfifoctl >> 8 & 255;
        if (!write_owed && words && AFIFO_WORDS - wfifo.size() >= words) { write_owed = words; dma_request(false); }
    }
    if (rfifoctl & 0x10000) {
        if (rx && rfifo.size() < AFIFO_WORDS) { rfifo.push_back(*rx); rx.reset(); regs[0x80 / 4] &= ~32u; }
        uint32_t words = rfifoctl >> 8 & 255;
        if (!read_owed && words && rfifo.size() >= words) { read_owed = words; dma_request(true); }
    }
}
void Mcasp::notify() {
    pump();
    bool transmit_ready = regs[0xc0 / 4] & 32, receive_ready = regs[0x80 / 4] & 32;
    // With a FIFO enabled the McASP's request goes to the FIFO (pump), not to the host.
    if (transmit_ready && !tx_notified) { tx_notified = true; if (!(wfifoctl & 0x10000)) dma_request(false); }
    if (receive_ready && !rx_notified) { rx_notified = true; if (!(rfifoctl & 0x10000)) dma_request(true); }
    // DMA error and start-of-frame use different bit positions in STAT and INTCTL.
    auto pending = [](uint32_t flags) { return (flags & 0x37) | ((flags & 0x80) >> 4) | ((flags & 0x40) << 1); };
    bool active_irq = (pending(status(false)) & regs[0xbc / 4]) || (pending(status(true)) & regs[0x7c / 4]);
    if (active_irq && !irq) interrupt();
    irq = active_irq;
}
// CPU cycles a frame: 372 MHz against 48 kHz, or for Liven against AHCLKX / CLKXDIV / 64 bit clocks. Whole for the
// two divisors in use (8: 7750, 12: 11625); an odd frame's first slot is the shorter by a cycle.
uint64_t Mcasp::frame_cycles() const { return liven ? uint64_t((regs[0xb0 / 4] & 31) + 1) * 7750 / 8 : 7750; }
void Mcasp::validate(bool receive) const {
    if (liven) {
        uint32_t side = receive ? 0x60 : 0xa0, divisor = regs[0xb0 / 4] & 31;
        if (regs[(side + 4) / 4] != 0xffffffff || regs[(side + 8) / 4] != 0x180f0 || regs[(side + 24) / 4] != 3 ||
            regs[0xac / 4] != 0x112 || regs[0x6c / 4] != 0x110 || (regs[0xb0 / 4] & ~31u) != 0xa0 ||
            (divisor != 7 && divisor != 11) || regs[0xb4 / 4])
            throw std::runtime_error("McASP Liven profile supports only internally clocked two-slot 32-bit I2S at 48 or 32 kHz");
        for (unsigned serializer = 0; serializer < 16; serializer++)
            if ((regs[0x180 / 4 + serializer] & 3) != (serializer < 2 ? serializer + 1 : 0))
                throw std::runtime_error("McASP Liven profile requires AXR0 transmit and AXR1 receive");
        return;
    }
    uint32_t side = receive ? 0x60 : 0xa0;
    if (regs[(side + 4) / 4] != 0xffffffff || regs[(side + 8) / 4] != 0x180f0 ||
        regs[(side + 12) / 4] != 0x110 || regs[(side + 24) / 4] != 3 ||
        regs[0xb0 / 4] != 0x80 || regs[0xb4 / 4] || regs[0x70 / 4] || regs[0x74 / 4])
        throw std::runtime_error("McASP supports only synchronous external-clock two-slot 32-bit I2S format");
    if (regs[0x10 / 4] & 0x14006000 || (regs[0x14 / 4] & 0x14006000) != 0x2000)
        throw std::runtime_error("McASP I2S pin function/direction is not configured");
    for (unsigned serializer = 0; serializer < 16; serializer++) {
        uint32_t expected = serializer == 13 ? 1 : serializer == 14 ? 2 : 0;
        if ((regs[0x180 / 4 + serializer] & 3) != expected)
            throw std::runtime_error("McASP profile requires AXR13 transmit and AXR14 receive");
    }
}
void Mcasp::advance(uint64_t cycle) {
    uint32_t global = regs[0x44 / 4];
    if (!(global & 0x1e1e)) { tx_due = rx_due = UINT64_MAX; return; }
    bool clock = clocks_ready();
    uint64_t frame = frame_cycles(), slots[2] = {frame - frame / 2, frame / 2}; // after slot 0, after slot 1
    bool tx_run = (global & 0x1e00) == 0x1e00 && clock && pins_ready(false);
    bool rx_run = (global & 0x1e) == 0x1e && clock && pins_ready(true);
    if (!tx_run) tx_due = UINT64_MAX;
    else if (tx_due == UINT64_MAX) { validate(false); tx_slot = 0; tx_due = (cycle / frame + 1) * frame + frame / 2; }
    if (!rx_run) rx_due = UINT64_MAX;
    else if (rx_due == UINT64_MAX) { validate(true); rx_slot = 0; rx_due = (cycle / frame + 1) * frame + frame / 2; }
    while (tx_due <= cycle) {
        // 23.0.21.6.2 and a unit (Enaga's sessions 28 and 29): after one underrun the transmitter sends zeros and
        // takes nothing more from XBUF, so XDATA is not set again and it asks for no more data, until its reset.
        // The slot counter goes on. `underruns` counts every slot sent so; XUNDRN is set once.
        if (!tx_failed && !tx) { regs[0xc0 / 4] |= 1; tx_failed = true; }
        if (tx_failed) underruns++;
        uint32_t value = tx_failed ? 0 : *tx;
        output.push_back({tx_due, tx_slot, value});
        if (output.size() > 65536) output.pop_front();
        transmitted++;
        if (!tx_failed) { tx.reset(); tx_notified = false; regs[0xc0 / 4] |= 32; }
        regs[0xc4 / 4] = tx_slot;
        regs[0xc0 / 4] |= tx_slot ? 16 : 64;
        tx_due += slots[tx_slot]; tx_slot ^= 1;
    }
    while (rx_due <= cycle) {
        if (rx) { overruns++; regs[0x80 / 4] |= 1; }
        uint32_t value = 0;
        if (input_position < input.size()) {
            value = input[input_position++]; input_words++;
            if (input_loop && input_position == input.size()) input_position = 0;
        } else padding_words++;
        if (value) nonzero_input_words++;
        rx = value; received++; rx_notified = false;
        regs[0x84 / 4] = rx_slot;
        regs[0x80 / 4] |= 32 | (rx_slot ? 16 : 64);
        rx_due += slots[rx_slot]; rx_slot ^= 1;
    }
    notify();
}
uint32_t Mcasp::read(uint32_t offset, uint32_t size, uint64_t cycle) {
    if (size != 4 || offset & 3) throw std::runtime_error("McASP requires aligned 32-bit register accesses");
    advance(cycle);
    if (offset == 0x2000 && (rfifoctl & 0x10000)) {
        if (rfifo.empty()) throw std::runtime_error("McASP read FIFO is empty");
        uint32_t value = rfifo.front(); rfifo.pop_front();
        if (read_owed) read_owed--;
        notify(); return value;
    }
    if (offset == 0x1000) return 0x44311100;
    if (offset == 0x1010) return wfifoctl;
    if (offset == 0x1014) return uint32_t(wfifo.size());
    if (offset == 0x1018) return rfifoctl;
    if (offset == 0x101c) return uint32_t(rfifo.size());
    if (offset == 0x2000 || offset == 0x2b8) {
        // An empty buffer reads the word it held last. An EDMA request that waited behind a long transfer reads it
        // so, after an earlier request took the word (Enaga's dmacost, 4 KiB transfers on the audio's controller).
        if (!rx) return rx_last;
        uint32_t value = rx_last = *rx; rx.reset(); regs[0x80 / 4] &= ~32u; rx_notified = false; notify(); return value;
    }
    if (!control(offset)) throw std::runtime_error("unimplemented McASP register read");
    if (offset == 0x44 || offset == 0x60 || offset == 0xa0) return regs[0x44 / 4];
    if (offset == 0x80 || offset == 0xc0) return status(offset == 0x80);
    if (offset == 0x1b4) return regs[offset / 4] | ((regs[0xc0 / 4] & 32) ? 16 : 0);
    if (offset == 0x1b8) return regs[offset / 4] | (rx ? 32 : 0);
    return regs[offset / 4];
}
void Mcasp::write(uint32_t offset, uint32_t value, uint32_t size, uint64_t cycle) {
    if (size != 4 || offset & 3) throw std::runtime_error("McASP requires aligned 32-bit register accesses");
    advance(cycle);
    if (offset == 0x2000 && (wfifoctl & 0x10000)) {
        if (wfifo.size() < AFIFO_WORDS) wfifo.push_back(value); // 23.0.21.3.4: a word written to a full FIFO is discarded
        if (write_owed) write_owed--;
        notify(); return;
    }
    if (offset == 0x1010 || offset == 0x1018) {
        bool write_side = offset == 0x1010;
        uint32_t &held = write_side ? wfifoctl : rfifoctl, old = held;
        if ((value & 0x10000) && ((value & 255) != 1 || (value >> 8 & 255) > AFIFO_WORDS))
            throw std::runtime_error("McASP audio FIFO supports one serialiser each way (NUMDMA 1) and up to 64 words an event");
        held = value & 0x1ffff;
        if (!(held & 0x10000) || !(old & 0x10000)) { (write_side ? wfifo : rfifo).clear(); (write_side ? write_owed : read_owed) = 0; }
        if (write_side) tx_notified = false; else rx_notified = false;
        notify(); return;
    }
    if (offset == 0x2000 || offset == 0x234) {
        if (!(regs[0x44 / 4] & 0x400)) throw std::runtime_error("McASP transmit serializer is held in reset");
        if (tx) { regs[0xc0 / 4] |= 0x80; notify(); return; }
        tx = value; regs[0xc0 / 4] &= ~32u; tx_notified = false; notify(); return;
    }
    if (!control(offset)) throw std::runtime_error("unimplemented McASP register write");
    if ((offset == 0x48 || offset == 0x4c || offset == 0x50 || offset == 0x8c || offset == 0xcc) && value)
        throw std::runtime_error("McASP mute, loopback, DIT or event control mode is not implemented");
    if (offset == 0x80 || offset == 0xc0) { regs[offset / 4] &= ~(value & 0xf7); notify(); return; }
    if (offset == 0x84 || offset == 0xc4) throw std::runtime_error("McASP slot register is read-only");
    if (offset == 0x44 || offset == 0x60 || offset == 0xa0) {
        uint32_t mask = offset == 0x60 ? 31 : offset == 0xa0 ? 0x1f00 : 0x1f1f;
        uint32_t old = regs[0x44 / 4], next = (old & ~mask) | (value & mask);
        // External clocks are required to synchronize reset release. Preserve requested clears.
        if (!clocks_ready()) next &= old;
        regs[0x44 / 4] = next;
        if (!(next & 0x400)) { tx.reset(); regs[0xc0 / 4] = 0; tx_notified = tx_failed = false; }
        else if (!(old & 0x400)) { regs[0xc0 / 4] |= 32; tx_notified = false; }
        if (!(next & 4)) { rx.reset(); regs[0x80 / 4] = 0; rx_notified = false; }
    } else regs[offset / 4] = value;
    advance(cycle);
}
