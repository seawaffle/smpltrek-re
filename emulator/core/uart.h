#ifndef SMPLTREK_EMULATOR_UART_H
#define SMPLTREK_EMULATOR_UART_H
#include <array>
#include <cstdint>
#include <deque>
#include <functional>
#include <optional>

class Uart {
    std::array<uint32_t, 14> regs{};
    std::deque<uint8_t> rx, tx;
    std::optional<uint8_t> shifting;
    uint64_t deadline = UINT64_MAX;
    // Receiver time-out (SPRUH79C 30.2.5.3.1): due four character times after the latest character in or out of the
    // receiver FIFO while it holds one; UINT64_MAX while the timer is stopped.
    uint64_t timeout_at = UINT64_MAX;
    uint32_t line_errors = 0;
    bool interrupt_high = false, thre_pending = true, timed_out = false;
    uint32_t cause() const;
    unsigned trigger() const;
    bool dma_mode() const { return (regs[2] & 9) == 9 && dma_request; }
    void refresh();
    void touch(uint64_t cycle);
    void start(uint64_t cycle);
public:
    std::function<bool()> pins_ready;
    std::function<bool()> clock_running;
    std::function<void()> interrupt;
    // An EDMA event (SPRUH79C 30.2.9), raised in the FIFO mode with FCR's DMAMODE1 set: receive when the receiver
    // FIFO reaches its trigger level or times out, transmit when the transmitter FIFO empties or UTRST is set.
    std::function<void(bool receive)> dma_request;
    std::function<void(uint8_t, uint64_t)> transmitted;
    void reset();
    void advance(uint64_t cycle);
    // False if the receiver is held in reset and the character is lost unseen.
    // The cycle is the one the character's last stop bit ends at.
    bool receive(uint8_t value, uint64_t cycle);
    uint64_t overruns = 0; // characters lost to a full receiver since reset; LSR OE is cleared by reading
    size_t received() const { return rx.size(); }
    uint32_t line_status_errors() const { return line_errors; }
    uint32_t read(uint32_t offset, uint64_t cycle);
    void write(uint32_t offset, uint32_t value, uint64_t cycle);
    uint64_t next_event() const { return deadline < timeout_at ? deadline : timeout_at; }
    // Cycles one character takes at the programmed divisor and format; 0 before a divisor is set.
    uint64_t character_cycles() const {
        uint32_t divisor = (regs[8] & 255) | ((regs[9] & 255) << 8), lcr = regs[3];
        return uint64_t(1 + 5 + (lcr & 3) + (lcr & 8 ? 1 : 0) + (lcr & 4 ? 2 : 1)) * (regs[13] ? 13 : 16) * divisor * 2;
    }
};
#endif
