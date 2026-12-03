#ifndef SMPLTREK_EMULATOR_PRU_H
#define SMPLTREK_EMULATOR_PRU_H
#include <array>
#include <cstdint>
#include <functional>

// The C6748's PRU subsystem (SPRUH79C chapter 12): two PRU cores, each with 512
// bytes of data RAM, 4 KiB of instruction RAM and a control block. Modelled from the manuals and from what
// Enaga's unit sessions 7 to 13 saw; emulator/README.md "The PRUs" lists what is measured and what is assumed.
//
// Global map, from 0x01C30000: +0x0000 data RAM 0, +0x2000 data RAM 1, +0x7000 PRU0 control, +0x7800 PRU1
// control, +0x8000 instruction RAM 0, +0xC000 instruction RAM 1. Anything between reads 0 and takes no write
// (the unit: a word at data RAM 0 + 0x200 read back 0), counted in `dsp_strays`. The interrupt controller at
// +0x4000 is not modelled and is one of those gaps.
//
// A core's own map (Table 12-31): 0x0000 its data RAM, 0x2000 the other core's, 0x7000 PRU0's control, 0x7800
// PRU1's; the rest below 0x10000 reads 0 and takes no write (counted per core in `strays`); 0x10000 and up is
// the system bus at that address (the table says reserved; the unit's PRU reaches registers and RAM there).
//
// Time: one instruction is one PRU cycle, two CPU cycles (186 MHz, measured: a 1 s delay loop took 1000 ms).
// LBBO and SBBO add a latency by where the address is (latency()): measured for reads of shared RAM, a PSC
// register, GPIO and DDR; assumed elsewhere and for every write.
class Pru {
public:
    static constexpr uint32_t BASE = 0x01c30000, SIZE = 0x10000;
    static constexpr unsigned CPU_CYCLES = 2;
    struct Core {
        std::array<uint32_t, 32> r{};
        bool carry = false, enabled = false, counting = false, sleeping = false, was_reset = false, single_step = false;
        uint32_t pc = 0, pc_reset = 0, cycle_count = 0, wakeup = 0;
        uint32_t block_index = 0, pointer0 = 0, pointer1 = 0;   // CONTABBLKIDX0, CONTABPROPTR0, CONTABPROPTR1
        uint64_t next = 0;          // the CPU cycle its next instruction starts at
        uint64_t executed = 0, strays = 0, bus_reads = 0, bus_writes = 0, halts = 0;
    };
    std::array<Core, 2> core;
    std::array<std::array<uint8_t, 512>, 2> data{};
    std::array<std::array<uint8_t, 4096>, 2> code{};
    uint64_t dsp_strays = 0;
    // The system bus, for addresses from 0x10000 up: value, size 1, 2 or 4 (aligned), the core asking.
    std::function<uint32_t(uint32_t, unsigned, unsigned)> bus_read;
    std::function<void(uint32_t, uint32_t, unsigned, unsigned)> bus_write;
    std::function<bool()> clock_running;    // PSC0 module 13 in Enable

    void power_on();                        // everything, the RAMs included
    void module_reset();                    // PSC module reset: both cores stopped and their control blocks reset
    bool running() const { return core[0].enabled || core[1].enabled; }
    void run(uint64_t until);               // every instruction that starts before CPU cycle `until`
    uint64_t next_event() const;
    uint32_t read(uint32_t offset, unsigned size, uint64_t cycle);            // from the DSP or the system bus
    void write(uint32_t offset, uint32_t value, unsigned size, uint64_t cycle);
    static unsigned latency(uint32_t address);

private:
    uint32_t control_read(unsigned k, uint32_t offset) const;
    uint32_t constant(unsigned k, unsigned entry) const;
    void control_write(unsigned k, uint32_t offset, uint32_t value, uint64_t cycle);
    uint8_t *block(uint32_t offset, unsigned size);
    uint32_t local_read(unsigned k, uint32_t address, unsigned size, uint64_t cycle);
    void local_write(unsigned k, uint32_t address, uint32_t value, unsigned size, uint64_t cycle);
    void step(unsigned k);
    [[noreturn]] void fault(unsigned k, const char *what, uint32_t word) const;
};
#endif
