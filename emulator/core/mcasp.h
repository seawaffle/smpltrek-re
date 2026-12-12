#ifndef SMPLTREK_EMULATOR_MCASP_H
#define SMPLTREK_EMULATOR_MCASP_H
#include <array>
#include <cstdint>
#include <deque>
#include <functional>
#include <optional>
#include <vector>

struct AudioWord { uint64_t cycle; uint32_t slot, value; };
// Functional two 32-bit slot I2S. SmplTrek family: external 48 kHz clock, AXR13 TX and AXR14 RX. Liven (`liven`):
// the McASP makes the clocks from 24.576 MHz (inferred) on its AHCLKX pin, AXR0 TX and AXR1 RX.
class Mcasp {
    std::array<uint32_t, 192> regs{};
    std::optional<uint32_t> tx, rx;
    uint32_t rx_last = 0;   // the word RBUF held last: what an empty RBUF reads
    uint64_t tx_due = UINT64_MAX, rx_due = UINT64_MAX;
    uint32_t tx_slot = 0, rx_slot = 0;
    bool tx_notified = false, rx_notified = false, irq = false;
    bool tx_failed = false;
    // The audio FIFO between the data port and the serialisers (SPRUH79C 23.0.21.3.4, 23.1.44-48): 64 words each
    // way. `owed` is what is left of the words the host was last asked for (WNUMEVT, RNUMEVT).
    static constexpr size_t AFIFO_WORDS = 64;
    uint32_t wfifoctl = 0x1004, rfifoctl = 0x1004, write_owed = 0, read_owed = 0;
    std::deque<uint32_t> wfifo, rfifo;
    void pump();
    std::vector<uint32_t> input;
    uint64_t input_words = 0, padding_words = 0, nonzero_input_words = 0;
    uint32_t input_position = 0;
    bool input_loop = false;
    void notify();
    void validate(bool receive) const;
    uint64_t frame_cycles() const;
    uint32_t status(bool receive) const;
public:
    bool liven = false;
    std::function<bool()> clocks_ready;
    std::function<bool(bool)> pins_ready;
    std::function<void(bool)> dma_request;
    std::function<void()> interrupt;
    uint64_t transmitted = 0, received = 0, underruns = 0, overruns = 0;
    std::deque<AudioWord> output;
    void reset();
    void module_reset();
    // Raw little-endian slot pairs at the digital ADC boundary; copied before RX starts.
    void load_input(const uint8_t *data, uint32_t size, bool loop);
    void input_stats(uint64_t *fields) const;
    void advance(uint64_t cycle);
    uint32_t read(uint32_t offset, uint32_t size, uint64_t cycle);
    void write(uint32_t offset, uint32_t value, uint32_t size, uint64_t cycle);
    uint64_t next_event() const { return tx_due < rx_due ? tx_due : rx_due; }
};
#endif
