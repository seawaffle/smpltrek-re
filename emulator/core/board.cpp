#include "board.h"
#include <algorithm>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <unordered_set>

static int psc_module(uint32_t address);
namespace {
struct InvalidateDeadline {
    uint64_t &value;
    ~InvalidateDeadline() { value = 0; }
};
std::runtime_error unknown(uint32_t address) {
    char text[80]; std::snprintf(text, sizeof text, "unimplemented MMIO register 0x%08x", address);
    return std::runtime_error(text);
}
constexpr uint32_t INTC = 0x01800000, PDC = 0x01810000, CACHE = 0x01840000;
constexpr uint32_t SYSCFG = 0x01c14000;
constexpr uint32_t SYSCFG1 = 0x01e2c000;
constexpr uint32_t DDRC = 0xb0000000;
constexpr uint32_t GPIO = 0x01e26000;
constexpr uint32_t EDMA = 0x01c00000;
constexpr uint32_t MMCSD = 0x01c40000;
constexpr uint32_t I2C0 = 0x01c22000;
constexpr uint32_t MCASP0 = 0x01d00000;
constexpr uint32_t USB0 = 0x01e00000;
constexpr std::array<uint32_t, 2> SPI{0x01c41000, 0x01f0e000};
constexpr std::array<uint32_t, 3> UART{0x01c42000, 0x01d0c000, 0x01d0d000};
constexpr std::array<uint32_t, 2> PSC{0x01c10000, 0x01e27000};
constexpr std::array<uint32_t, 4> TIMER{0x01c20000, 0x01c21000, 0x01f0c000, 0x01f0d000};
// T64P0_TINT12, T64P1_TINT12, T64P2_TINTALL, T64P3_TINTALL (only the 1:2 half of each timer is modelled).
constexpr std::array<unsigned, 4> TIMER_EVENT{4, 40, 25, 86};
constexpr std::array<unsigned, 4> TIMER_EVENT34{64, 48, 25, 86}; // timers 2 and 3 raise one event for both halves
bool syscfg(uint32_t off) {
    return off == 0x38 || off == 0x3c || off == 0x40 || off == 0x44 || off == 0x110 || off == 0x114 || off == 0x118 ||
           (0x120 <= off && off <= 0x18c && !(off & 3));
}
bool timer_register(uint32_t off) {
    return (4 <= off && off <= 0x28 && !(off & 3)) || (0x34 <= off && off <= 0x44 && !(off & 3)) ||
           (0x60 <= off && off < 0x80 && !(off & 3));
}
bool group(uint32_t offset, uint32_t first) { return first <= offset && offset < first + 16 && !(offset & 3); }
bool cache_base(uint32_t offset) {
    static const std::unordered_set<uint32_t> offsets{0x4000, 0x4010, 0x4018, 0x4020, 0x4030, 0x4040, 0x4048};
    return offsets.contains(offset);
}
bool cache_command(uint32_t offset) {
    static const std::unordered_set<uint32_t> offsets{0x5000, 0x5004, 0x5008, 0x5028, 0x5040, 0x5044, 0x5048};
    return offsets.contains(offset);
}
}

void Board::enable(unsigned profile) {
    bool gpio_handoff = profile == 1, power_on = profile == 2;
    liven = profile == 3;
    reserved_low_writes = false; reserved_writes.clear();
    reserved_low_reads = false; reserved_read_count = 0; reserved_reads.clear();
    usb_reserved_count = 0; usb_reserved_reads.clear();
    panel = PanelStream{}; panel.levels[15] = 12000;
    keys_down = 0;
    enabled = true; accesses = 0; pending_interrupts = 0; registers.clear(); timers = {}; timers34 = {}; watchdog = {};
    excep_line = false;
    psc_violations.clear(); psc_logged = 0; psc_strict = false;
    deadline = 0; eager_polling = false;
    psc_deadline.fill(UINT64_MAX);
    pru.power_on(); pru_now = 0; dsp_held = false; dsp_reset = 0;
    pru.clock_running = [this] { return (registers[PSC[0] + 0x800 + 13 * 4] & 63) == 3; };
    // A PRU's access the model cannot carry out stops the run, named as the PRU's. One case can be let through:
    // a register of a module that is not enabled, which some device models refuse outright. What the chip does
    // there is not known; with pru_tolerant the load reads 0 and the store is dropped, counted in pru_refused
    // (the PSC violation is recorded either way).
    pru_tolerant = false; pru_refused = 0;
    auto refused = [this](uint32_t address, unsigned core, bool write, const std::exception &error) {
        int found = psc_module(address);
        if (pru_tolerant && found >= 0 && (registers[PSC[unsigned(found) >> 8] + 0x800 + (unsigned(found) & 0xff) * 4] & 63) != 3) {
            pru_refused++; return;
        }
        char text[64];
        std::snprintf(text, sizeof text, "PRU%u: %s 0x%08x: ", core, write ? "store to" : "load from", address);
        throw std::runtime_error(std::string(text) + error.what());
    };
    pru.bus_read = [this, refused](uint32_t address, unsigned size, unsigned core) -> uint32_t {
        try {
            if (contains(address, size)) return read(address, size, pru_now, 0xfffffff1 + core);
            return bus_load(address, size);
        } catch (const std::exception &error) { refused(address, core, false, error); return 0; }
    };
    pru.bus_write = [this, refused](uint32_t address, uint32_t value, unsigned size, unsigned core) {
        try {
            if (contains(address, size)) write(address, value, size, pru_now, 0xfffffff1 + core);
            else bus_store(address, value, size);
        } catch (const std::exception &error) { refused(address, core, true, error); }
    };
    edma = Edma{};
    edma.copy = [this](uint32_t src, uint32_t dst, uint32_t size) { dma_copy(src, dst, size); };
    edma.interrupt = [this] { event(8); };
    // What a transfer takes: 1,626 cycles a KiB between memories, DDR to DDR on either controller (Enaga's unit
    // session 28, `dmacost`: 1 KiB to 1 MiB, chained or alone). Other memories are taken to be the same. A transfer
    // to or from a peripheral (0x01000000-0x01ffffff) takes no time here: none has been timed.
    edma.duration = [](uint32_t source, uint32_t destination, uint32_t bytes) -> uint64_t {
        auto peripheral = [](uint32_t address) { return address >> 24 == 1; };
        return peripheral(source) || peripheral(destination) ? 0 : (uint64_t(bytes) * 1626 + 1023) / 1024;
    };
    // EDMA3_0's transfer controllers are PSC0 modules 1 and 2. A transfer request for one that is not enabled waits,
    // and is recorded like an access to a module that is off (the manual does not say what the chip does with it).
    edma.controller_ready = [this](unsigned tc) { return (registers[PSC[0] + 0x800 + (1 + tc) * 4] & 63) == 3; };
    edma.waiting = [this](unsigned, unsigned tc) { psc_check(0x01c08000 + 0x400 * tc, true, edma_now, 0xfffffff0); };
    edma.completed = [this](unsigned channel) {
        if (stop_at.kind == 2 && stop_at.number == channel && stop_at.remaining && !--stop_at.remaining) stop_at.hit = true;
    };
    mmcsd.reset();
    mmcsd.pins_ready = [this] { return (registers[SYSCFG + 0x148] & 0xffffff) == 0x222222; };
    mmcsd.dma_request = [this](bool receive) { edma.event(receive ? 16 : 17); };
    mmcsd.clock_running = [this] { return (registers[PSC[0] + 0x814] & 63) == 3; };
    mmcsd.interrupt = [this] { event(15); };
    codec.liven = mcasp.liven = liven;
    analogue.fill(128); analogue[15] = 255; converter_byte = 0; // pots centred, full battery
    codec.reset(); i2c.reset();
    usb = Usb{};
    usb.clock_running = [this] { return (registers[PSC[1] + 0x804] & 63) == 3; };
    usb.interrupt = [this] { event(19); };
    i2c.interrupt = [this] { event(36); };
    i2c.start = [this](uint32_t address, bool read, uint64_t) {
        if (address != 0x18 || (registers[SYSCFG + 0x130] & 0xff00) != 0x2200) return false;
        codec.start(read); return true;
    };
    i2c.send = [this](uint8_t byte, uint64_t cycle) { return codec.send(byte, cycle); };
    i2c.receive = [this](uint64_t cycle) { return codec.receive(cycle); };
    i2c.stop = [](uint64_t) {};
    mcasp.reset();
    mcasp.interrupt = [this] { event(61); };
    mcasp.dma_request = [this](bool receive) { edma.event(receive ? 0 : 1); };
    mcasp.clocks_ready = [this] {
        if (liven) return true; // the McASP is the clock master
        if (!(codec.inspect(0, 3) & 0x80) || (codec.inspect(0, 8) & 0xc0) != 0xc0) return false;
        // Board profile: inferred 24.576 MHz codec MCLK, stock 48 kHz PLL and 32-bit I2S.
        if ((codec.inspect(0, 3) & 7) != 2 || codec.inspect(0, 4) != 0x20 || codec.inspect(0, 5) ||
            codec.inspect(0, 6) || codec.inspect(0, 2) || (codec.inspect(0, 9) & 0xf0) != 0x30)
            throw std::runtime_error("codec serial clock profile supports only stock 48 kHz 32-bit I2S");
        return true;
    };
    mcasp.pins_ready = [this](bool receive) {
        if (liven) return (registers[PSC[1] + 0x81c] & 63) == 3;
        return (registers[PSC[1] + 0x81c] & 63) == 3 &&
            (registers[SYSCFG + 0x120] & 0xf0f0) == 0x1010 &&
            (registers[SYSCFG + 0x124] & (receive ? 0xf0 : 0xf00)) == (receive ? 0x10 : 0x100);
    };
    oled = Oled{};
    flash = {}; flash[0].configuration = 0x0f; selected_flash = -1;
    for (unsigned index = 0; index < SPI.size(); index++) {
        spi[index].reset();
        spi[index].pins_ready = [this, index](uint32_t word) { return spi_pins(index, word); };
        spi[index].deselect = [this, index](uint64_t cycle) {
            if (liven && index == 1) converter_byte = 0;
            if (index == (liven ? 1u : 0u) && selected_flash >= 0) {
                flash[selected_flash].deselect(cycle); selected_flash = -1;
            }
        };
        spi[index].dma_request = [this, index](bool receive) { edma.event((index ? 18 : 14) + (receive ? 0 : 1)); };
        spi[index].exchange = [this, index](uint32_t word, uint64_t cycle) -> uint32_t {
            if (index == 0) {
                if ((spi[0].control(0x50 + ((word >> 24) & 3) * 4) & 31) != 8)
                    throw std::runtime_error("SPI NOR profile requires 8-bit transfers");
                uint32_t cs = (~(word >> 16)) & 3;
                if (cs == 3) throw std::runtime_error("multiple SPI NOR chip selects asserted");
                int target = cs == 1 ? 0 : cs == 2 ? 1 : -1;
                if (selected_flash >= 0 && selected_flash != target) flash[selected_flash].deselect(cycle);
                selected_flash = target;
                return target < 0 ? 255 : flash[target].exchange(uint8_t(word), cycle);
            }
            if (liven) { // the SPI NOR flash is SPI1's only device, on CS0
                if ((spi[1].control(0x50 + ((word >> 24) & 3) * 4) & 31) != 8) throw std::runtime_error("SPI NOR profile requires 8-bit transfers");
                if ((word >> 16) & 1) {
                    if (selected_flash == 0) flash[0].deselect(cycle);
                    selected_flash = -1;
                    uint8_t level = analogue[(registers[GPIO + 0x14] & ~registers[GPIO + 0x10]) >> 16 & 15];
                    return converter_byte++ & 1 ? uint8_t(level << 5) : level >> 3;
                }
                selected_flash = 0;
                return flash[0].exchange(uint8_t(word), cycle);
            }
            if ((word >> 16) & 1) return 255; // CS0 inactive.
            if ((spi[index].control(0x50 + ((word >> 24) & 3) * 4) & 31) != 8)
                throw std::runtime_error("OLED profile requires 8-bit SPI transfers");
            uint32_t dc = 1u << 11;
            if ((registers[GPIO + 0x38] & dc) || ((registers[SYSCFG + 0x134] >> 16) & 15) != 8)
                return 255; // No configured D/C output: the device does not receive a valid command/data level.
            oled.send(uint8_t(word), registers[GPIO + 0x3c] & dc, cycle);
            return 255; // write-only display; no SOMI connection is modeled.
        };
    }
    for (unsigned index = 0; index < UART.size(); index++) {
        uart[index].reset();
        uart[index].clock_running = [this, index] {
            uint32_t module = index ? PSC[1] + 0x800 + (11 + index) * 4 : PSC[0] + 0x824;
            return (registers[module] & 63) == 3;
        };
        uart[index].pins_ready = [this, index] {
            return index == 0 ? (registers[SYSCFG + 0x12c] & 0xff0000) == 0x220000
                             : index == 1 && (registers[SYSCFG + 0x130] & 0xff000000) == 0x22000000;
        };
        uart[index].interrupt = [this, index] { constexpr unsigned events[] = {38, 46, 61}; event(events[index]); };
        // EDMA3_0 events (SPRS590G Table 6-12): UART0 8 and 9, UART1 12 and 13, UART2 30 and 31.
        uart[index].dma_request = [this, index](bool receive) { constexpr unsigned events[] = {8, 12, 30}; edma.event(events[index] + (receive ? 0 : 1)); };
        uart_sent[index].count = 0;
        uart[index].transmitted = [this, index](uint8_t byte, uint64_t cycle) { // disconnected, silent peer profile
            auto &sent = uart_sent[index]; size_t at = sent.count++ % sent.bytes.size();
            sent.bytes[at] = byte; sent.cycles[at] = cycle;
            if (index == 0 && midi.loopback) { uart[0].receive(byte, cycle) ? midi.looped++ : midi.ignored++; }
        };
    }
    midi = MidiIn{};
    gpio_scheduled.clear();
    gpio_trace = GpioTrace{}; gpio_trace.watch[3] = 1u << (16 + 9);
    gpio_inputs = {0, 0xd4010000, liven ? 0u : 0x05b50001u, 0, 0};
    for (unsigned pair = 0; pair < 5; pair++) registers[GPIO + 0x10 + pair * 0x28] = 0xffffffff;
    // Bootloader handoff keeps GP4[11] (power hold) asserted. At a power-on every pin is still an input.
    // On the Liven board GP4[11] is a keyboard column.
    if (!power_on && !liven) { registers[GPIO + 0x60] &= ~(1u << 11); registers[GPIO + 0x64] = 1u << 11; }
    for (unsigned index = 0; index < PSC.size(); index++) {
        uint32_t base = PSC[index], count = index ? 32 : 16;
        registers[base + 0x200] = registers[base + 0x204] = 1;
        registers[base + 0x300] = registers[base + 0x304] = 0x001ff101; // PDCTLn reset (SPRUH79C 8.6.13/14)
        for (unsigned module = 0; module < count; module++) {
            // Default enabled interconnect/DSP/RAM plus DDR inherited from the loader.
            bool on = index ? module >= 24 || module == 6 || (gpio_handoff && module == 3)
                            : module == 11 || module == 12 || module == 15 || (power_on && module == 4);
            // DDR (PSC1 6) and, with the GPIO hand-off, GPIO (PSC1 3) are the bootloader's assumed state; the rest
            // are SPRUH79C's defaults. What BOOT 1.0.17 leaves on is not traced (UNKNOWNS.md, "Clocks").
            psc_assumed[index][module] = index ? module == 6 || (gpio_handoff && module == 3) : power_on && module == 4;
            registers[base + 0xa00 + module * 4] = (on ? 3 : 0) | (index == 0 && module == 15 ? 0x100 : 0);
            registers[base + 0x800 + module * 4] = 0xa00 | (on ? 0x1403 : 0);
            if (index == 0 && module == 15) registers[base + 0x800 + 60] = 0x1d03;   // as the unit reads it
        }
    }
    registers[INTC + 0x104] = 0x07060504;
    registers[INTC + 0x108] = 0x0b0a0908;
    registers[INTC + 0x10c] = 0x0f0e0d0c;
    for (uint32_t i = 0; i < 4; i++) {
        registers[INTC + 0x80 + i * 4] = 0xffffffff;
        registers[INTC + 0xc0 + i * 4] = 0xffffffff;
    }
    // Handoff profile: the cache state the stock bootloader leaves, read on the unit (M1 bench B1):
    // L2 all SRAM (bits 16 and 24 are read-only identity), L1P and L1D fully cache, and these MAR bits.
    registers[CACHE] = 0x01010000; registers[CACHE + 0x20] = 4; registers[CACHE + 0x40] = 3;
    for (unsigned index : {17, 128, 192, 193, 194, 195, 199}) registers[CACHE + 0x8000 + index * 4] = 1;
    // Power-on profile (2): where BOOT 1.0.17 itself starts, as the boot ROM is assumed to leave the chip after
    // the AIS stream (emulator/README.md, "Running the bootloader"). SPRUFK5A reset values for the cache: L2 all
    // RAM, L1P and L1D all cache, nothing in DDR cacheable. SPI0 on (the ROM read the flash through it), DDR2 on
    // (AIS function 3), GPIO off, every GPIO an input, SYSCFG locked.
    if (power_on) {
        registers[CACHE + 0x20] = registers[CACHE + 0x40] = 7;
        for (unsigned index : {17, 128, 192, 193, 194, 195, 199}) registers[CACHE + 0x8000 + index * 4] = 0;
    }
    // SPRUH79C reset values of SYSCFG0 registers the model only stores.
    registers[SYSCFG + 0x110] = 0x44442222; registers[SYSCFG + 0x114] = 0x44440000; registers[SYSCFG + 0x118] = 0x54604404;
    registers[SYSCFG + 0x170] = 0xffffffff;                                   // SUSPSRC
    // HOST1CFG, where the DSP starts when its local reset is released: the boot ROM (SPRUH79C 10.5.6: bits 31-10 hold the
    // address, the rest is reserved). The unit reads 00700001 (Enaga unit session 7), so bit 0 reads 1 here.
    // Only stored: the harness passes the address to c6_local_reset.
    registers[SYSCFG + 0x44] = 0x00700001;
    registers[SYSCFG + 0x188] = registers[SYSCFG + 0x18c] = 0xff00;           // CFGCHIP3, CFGCHIP4
    // KICK0R/KICK1R hold the unlock keys: the bootloader's assumed hand-off (its SYSCFG writes are not traced).
    registers[SYSCFG + 0x38] = power_on ? 0 : 0x83e70b13;
    registers[SYSCFG + 0x3c] = power_on ? 0 : 0x95a4f1e0;
    registers[SYSCFG1 + 0xc] = 0xffffffff;
    registers[SYSCFG1 + 0x10] = 0xc3ffffff;
}
uint32_t Board::dsp_entry() const {
    auto found = registers.find(SYSCFG + 0x44);
    return found == registers.end() ? 0x00700000u : found->second & 0xfffffc00u;
}
void Board::reserved_guard() const {
    auto value = [this](uint32_t address) { auto found = registers.find(address); return found == registers.end() ? 0u : found->second; };
    for (unsigned i = 0; i < 4; i++) if (value(INTC + 0xc0 + i * 4) != 0xffffffff)
        throw std::runtime_error("reserved-low write policy requires all exception events masked");
    // Conservatively reject event combiners and directly routed memory-system errors,
    // even if IER currently disables them. Later CPU IER writes then cannot expose an
    // unresolved event. This is a continuation policy, not a silicon bus-error model.
    for (unsigned i = 0; i < 12; i++) {
        uint32_t event = value(INTC + 0x104 + (i / 4) * 4) >> ((i % 4) * 8) & 127;
        if (event <= 3 || event >= 119)
            throw std::runtime_error("reserved-low write policy cannot expose unresolved interrupt routing");
    }
}
bool Board::reserved_write(uint32_t address, const uint8_t *data, uint32_t size, uint64_t cycle, uint32_t pc, bool guest) {
    if (!reserved_low_writes || address >= RESERVED_END) return false;
    if (!guest || pc == 0xfffffff0 || !size || size > 8 || uint64_t(address) + size > RESERVED_END)
        throw std::runtime_error("reserved-low policy supports CPU stores only, wholly below L2 ROM");
    reserved_guard();
    if (reserved_writes.size() >= 4096) throw std::runtime_error("reserved-low write trace capacity exceeded");
    uint64_t value = 0;
    for (unsigned i = 0; i < size; i++) value |= uint64_t(data[i]) << (i * 8);
    reserved_writes.push_back({cycle, value, pc, address, size});
    return true;
}
bool Board::contains(uint32_t address, uint32_t size) const {
    if (!enabled || !size || size > 4 || uint64_t(address) + size > 0x100000000ull) return false;
    return device(address, size);
}
bool Board::device_page(uint32_t base) const {
    for (uint32_t offset = 0; offset < 4096; offset++) if (device(base + offset, 1)) return true;
    return false;
}
bool Board::device(uint32_t address, uint32_t size) const {
    if ((address >= INTC && uint64_t(address) + size <= INTC + 0x200) || (address == PDC && size == 4) ||
        (address >= CACHE && uint64_t(address) + size <= CACHE + 0x8400) ||
        (address >= SYSCFG && uint64_t(address) + size <= SYSCFG + 0x190) ||
        (address >= SYSCFG1 && uint64_t(address) + size <= SYSCFG1 + 0x1c) ||
        (address >= DDRC && uint64_t(address) + size <= uint64_t(DDRC) + 0x1000) ||
        (address >= EDMA && uint64_t(address) + size <= EDMA + 0x8800) ||
        (address >= Pru::BASE && uint64_t(address) + size <= Pru::BASE + Pru::SIZE) ||
        (address >= MMCSD && uint64_t(address) + size <= MMCSD + 0x78) ||
        (address >= I2C0 && uint64_t(address) + size <= I2C0 + 0x60) ||
        (address >= USB0 && uint64_t(address) + size <= USB0 + 0x10000) ||
        (address >= MCASP0 && uint64_t(address) + size <= MCASP0 + 0x300) ||
        (address >= MCASP0 + 0x1000 && uint64_t(address) + size <= MCASP0 + 0x1020) ||
        (address >= MCASP0 + 0x2000 && uint64_t(address) + size <= MCASP0 + 0x2004) ||
        (address >= GPIO && uint64_t(address) + size <= GPIO + 0xd8)) return true;
    for (auto base : TIMER) if (address >= base && uint64_t(address) + size <= base + 0x80) return true;
    for (auto base : PSC) if (address >= base && uint64_t(address) + size <= base + 0x1000) return true;
    for (auto base : SPI) if (address >= base && uint64_t(address) + size <= base + 0x80) return true;
    for (auto base : UART) if (address >= base && uint64_t(address) + size <= base + 0x38) return true;
    return false;
}
void Board::uart_receive(unsigned index, uint8_t byte, uint64_t now) {
    if (!enabled || index >= UART.size()) throw std::runtime_error("invalid UART index");
    if (index == 1 && panel.enabled) throw std::runtime_error("UART1 input comes from the panel stream while it is on");
    uart[index].receive(byte, now);
    deadline = 0;
}
uint64_t Board::midi_character() const {
    uint64_t programmed = uart[0].character_cycles();
    return programmed ? programmed : MidiIn::CHARACTER_CYCLES;
}
void Board::midi_in(const uint8_t *data, size_t size, uint64_t cycle) {
    if (!enabled) throw std::runtime_error("MIDI IN needs the board");
    if (midi.loopback) throw std::runtime_error("MIDI IN is cabled to MIDI OUT while the loopback is on");
    if (size > MidiIn::CAPACITY - midi.queue.size()) throw std::runtime_error("MIDI IN queue is full (1 MiB)");
    if (!size) return;
    if (midi.queue.empty()) midi.next = cycle + midi_character();
    midi.queue.insert(midi.queue.end(), data, data + size);
    deadline = 0;
}
void Board::midi_loopback(bool on) {
    if (!enabled) throw std::runtime_error("the MIDI loopback needs the board");
    if (on && !midi.queue.empty()) throw std::runtime_error("MIDI IN still has queued bytes to deliver");
    midi.loopback = on;
}
void Board::gpio_schedule(unsigned bank, unsigned pin, bool high, uint64_t cycle, uint64_t now) {
    if (!enabled || bank > 8 || pin > 15) throw std::runtime_error("invalid GPIO input");
    if (cycle < now) throw std::runtime_error("GPIO edge is scheduled in the past");
    if (gpio_scheduled.size() >= 65536) throw std::runtime_error("too many scheduled GPIO edges (65536)");
    auto after = std::upper_bound(gpio_scheduled.begin(), gpio_scheduled.end(), cycle,
                                  [](uint64_t at, const GpioEdge &edge) { return at < edge.cycle; });
    gpio_scheduled.insert(after, GpioEdge{cycle, uint8_t(bank), uint8_t(pin), high});
    deadline = 0;
}
void Board::gpio_schedule_clear(unsigned bank, unsigned pin) {
    if (!enabled || bank > 8 || pin > 15) throw std::runtime_error("invalid GPIO input");
    std::erase_if(gpio_scheduled, [=](const GpioEdge &edge) { return edge.bank == bank && edge.pin == pin; });
    deadline = 0;
}
Board::Driven Board::gpio_driven(unsigned pair) const {
    auto value = [this](uint32_t address) { auto it = registers.find(address); return it == registers.end() ? 0u : it->second; };
    uint32_t base = GPIO + 0x10 + pair * 0x28, outputs = ~value(base);
    if (pair == 4) outputs &= 0xffff;
    if (pair == 3 && (value(SYSCFG + 0x164) & 15) != 8) outputs &= ~(1u << (16 + 9)); // GP7[9] is not on its pin
    return {outputs, value(base + 4) & outputs};
}
void Board::gpio_record(unsigned pair, Driven previous, uint64_t cycle) {
    Driven now = gpio_driven(pair);
    uint32_t changed = gpio_trace.watch[pair] & now.outputs & (~previous.outputs | (now.levels ^ previous.levels));
    for (unsigned bit = 0; changed; bit++, changed >>= 1) if (changed & 1)
        gpio_trace.rows[gpio_trace.count++ % gpio_trace.rows.size()] =
            GpioChange{cycle, uint8_t(pair * 2 + bit / 16), uint8_t(bit % 16), (now.levels >> bit & 1) != 0};
}
void Board::gpio_watch(unsigned bank, unsigned pin, bool on, uint64_t cycle) {
    if (!enabled || bank > 8 || pin > 15) throw std::runtime_error("invalid GPIO pin");
    uint32_t mask = 1u << ((bank % 2) * 16 + pin), &watch = gpio_trace.watch[bank / 2];
    if (!on) { watch &= ~mask; return; }
    if (watch & mask) return;
    Driven before = gpio_driven(bank / 2); before.outputs &= ~mask; // a pin already driving starts with its level
    watch |= mask; gpio_record(bank / 2, before, cycle);
}
void Board::panel_stream(bool on, uint64_t cycle) {
    if (!enabled) throw std::runtime_error("the panel stream needs the board");
    if (on == panel.enabled) return;
    panel.enabled = on; panel.position = 0;
    panel.next = panel.message_start = on ? cycle + PanelStream::MESSAGE_CYCLES : UINT64_MAX;
    deadline = 0;
}
void Board::panel_level(unsigned channel, uint32_t value) {
    if (!enabled || channel > 15 || value > 16383) throw std::runtime_error("invalid panel channel or level");
    panel.levels[channel] = uint16_t(value);
}
bool Board::spi_pins(unsigned index, uint32_t word) {
    uint32_t selected = (~(word >> 16)) & (index ? 1 : 3);
    uint32_t required = (index ? 0x600 : 0xe00) | selected;
    if ((spi[index].control(0x14) & required) != required) return false;
    if (index == 0) return (registers[SYSCFG + 0x12c] & 0xffff) == 0x1111 && (registers[SYSCFG + 0x130] & 255) == 0x11;
    return (registers[SYSCFG + 0x134] & 0xf00ff0) == 0x100110;
}
void Board::gpio_input(unsigned bank, unsigned pin, bool high) {
    if (!enabled || bank > 8 || pin > 15) throw std::runtime_error("invalid GPIO input");
    deadline = 0;
    uint32_t mask = 1u << ((bank % 2) * 16 + pin), &inputs = gpio_inputs[bank / 2];
    uint32_t previous = gpio_levels(bank / 2);
    if (high) inputs |= mask; else inputs &= ~mask;
    gpio_edges(bank / 2, previous);
}
uint32_t Board::gpio_levels(unsigned pair) const {
    auto value = [this](uint32_t address) { auto it = registers.find(address); return it == registers.end() ? 0u : it->second; };
    uint32_t base = GPIO + 0x10 + pair * 0x28, inputs = gpio_inputs[pair];
    if (liven) {
        // Two 2 x 16 matrices, rows driven high (docs/20-liven-key-map.md): keys 0-31 are the switch bits, rows
        // GP0[2..3] on columns GP5[0..15]; keys 32-63 the keyboard bits, rows GP0[0..1] on GP4[0..15].
        if (keys_down && pair == 2) {
            uint32_t rows = value(GPIO + 0x14) & ~value(GPIO + 0x10);
            for (unsigned row = 0; row < 4; row++) if (rows & (1u << row)) {
                uint32_t columns = uint32_t(keys_down >> ((row < 2 ? 2 + row : row - 2) * 16)) & 0xffff;
                inputs |= row < 2 ? columns : columns << 16;
            }
        }
        return (inputs & value(base)) | (value(base + 4) & ~value(base));
    }
    if (keys_down && pair == 1) {
        // Rows GP2[0..5], columns GP3[1..6,9,11]. Ideal switches, no contact bounce/ghosting.
        uint32_t rows = value(base + 4) & ~value(base) & 63;
        uint32_t columns = 0, row_mux = value(SYSCFG + 0x138);
        for (unsigned row = 0; row < 6; row++) if ((rows & (1u << row)) && ((row_mux >> ((7 - row) * 4)) & 15) == 8)
            columns |= uint32_t(keys_down >> (row * 8)) & (row ? 255u : 239u); // Key 4 is a separate pin.
        for (unsigned column = 0; column < 8; column++) if (columns & (1u << column)) {
            unsigned pin = column < 6 ? column + 1 : column == 6 ? 9 : 11;
            // SPRS590G 3.6: PINMUX selects output drivers, not peripheral input paths.
            // In particular stock leaves column 6 (GP3[9]) at its tri-state reset mux.
            inputs |= 1u << (16 + pin);
        }
    }
    if (pair == 2 && (keys_down & 16))
        inputs &= ~(1u << 26); // Key 4: GP5[10], active low, independent of selected row.
    return (inputs & value(base)) | (value(base + 4) & ~value(base));
}
void Board::gpio_edges(unsigned pair, uint32_t previous) {
    uint32_t base = GPIO + 0x10 + pair * 0x28, levels = gpio_levels(pair);
    uint32_t changed = (levels ^ previous) & registers[base];
    uint32_t edges = changed & ((levels & registers[base + 0x14]) | (~levels & registers[base + 0x1c]));
    for (unsigned half = 0; half < (pair == 4 ? 1u : 2u); half++) {
        unsigned bank = pair * 2 + half;
        uint32_t mask = edges & (0xffffu << (half * 16));
        bool pending = registers[base + 0x24] & (0xffffu << (half * 16));
        registers[base + 0x24] |= mask;
        if (mask && !pending && (registers[GPIO + 8] & (1u << bank))) {
            constexpr unsigned events[] = {65, 41, 49, 52, 54, 59, 62, 72, 75};
            event(events[bank]);
        }
    }
}
void Board::key_input(unsigned key, bool down) {
    if (!enabled || key >= (liven ? 64u : 48u)) throw std::runtime_error("key index must be 0..47, or 0..63 on the Liven board");
    uint32_t previous1 = gpio_levels(1), previous2 = gpio_levels(2);
    if (down) keys_down |= uint64_t(1) << key; else keys_down &= ~(uint64_t(1) << key);
    gpio_edges(1, previous1); gpio_edges(2, previous2); deadline = 0;
}
void Board::complete_psc(unsigned index) {
    uint32_t base = PSC[index], count = index ? 32 : 16, domains = registers[base + 0x128];
    for (unsigned module = 0; module < count; module++) {
        unsigned domain = module == count - 1 ? 1 : 0;
        if (!(domains & (1u << domain))) continue;
        uint32_t next = registers[base + 0xa00 + module * 4] & 7;
        // SwRstDisable and SyncReset hold the module in reset (SPRUH79C 8.2.2, Table 8-3): entering either from
        // Disable or Enable puts the peripheral's registers back to their reset values.
        if (next < 2 && (registers[base + 0x800 + module * 4] & 63) >= 2) module_reset(index, module);
        // LRST (bit 8) reads 0 outside the DSP's module: the unit read MDSTAT4 00000A00 in SwRstDisable (Enaga
        // unit session 11), where the TRM's figure gives R-1.
        registers[base + 0x800 + module * 4] = 0xa00 | next |
            (next == 1 || next == 3 ? 0x1000 : 0) | (next == 2 || next == 3 ? 0x400 : 0);
        // The DSP's own module: LRSTDONE reads 0 and LRST follows MDCTL15 (the unit reads MDSTAT15 00001D03).
        if (index == 0 && module == 15)
            registers[base + 0x800 + 60] = (registers[base + 0x800 + 60] & ~0x300u) | (registers[base + 0xa00 + 60] & 0x100);
    }
    registers[base + 0x128] = 0; psc_deadline[index] = UINT64_MAX;
}
// A PSC module reset. The peripherals with a model here: EDMA3 CC0, SPI0, MMC/SD0, UART0 (PSC0 0, 4, 5, 9); McASP0,
// SPI1, UART1, UART2 (PSC1 7, 10, 12, 13). What is outside the chip keeps its state: the SD card, the flash, the
// display, the captured audio. Not reset: USB0 (PSC1 1), whose model also holds the host's side of the bus, and
// the modules the model only stores registers for (GPIO, the EDMA transfer controllers).
void Board::module_reset(unsigned index, unsigned module) {
    if (index == 0 && module == 0) {
        Edma fresh;
        fresh.copy = std::move(edma.copy); fresh.interrupt = std::move(edma.interrupt); fresh.completed = std::move(edma.completed);
        fresh.controller_ready = std::move(edma.controller_ready); fresh.waiting = std::move(edma.waiting);
        fresh.duration = std::move(edma.duration);
        edma = std::move(fresh);
    } else if (index == 0 && module == 4) {
        if (selected_flash >= 0) { flash[selected_flash].deselect(0); selected_flash = -1; }
        spi[0].reset();
    } else if (index == 0 && module == 5) {
        SdCard card = std::move(mmcsd.card); mmcsd.reset(); mmcsd.card = std::move(card);
    } else if (index == 0 && module == 9) uart[0].reset();
    else if (index == 0 && module == 13) pru.module_reset();
    else if (index == 1 && module == 7) mcasp.module_reset();
    else if (index == 1 && module == 10) spi[1].reset();
    else if (index == 1 && (module == 12 || module == 13)) uart[module - 11].reset();
    else return;
    deadline = 0;
}
void Board::event(unsigned number) {
    if (number >= 128) throw std::runtime_error("invalid DSP event");
    registers[INTC + (number / 32) * 4] |= 1u << (number % 32);
    for (unsigned interrupt = 4; interrupt < 16; interrupt++) {
        uint32_t mux = registers[INTC + 0x104 + ((interrupt - 4) / 4) * 4];
        if (((mux >> (((interrupt - 4) % 4) * 8)) & 127) == number) pending_interrupts |= 1u << interrupt;
    }
    excep_update();
}
void Board::excep_update() {
    bool level = false;
    for (unsigned i = 0; i < 4; i++)
        level |= (registers[INTC + i * 4] & ~registers[INTC + 0xc0 + i * 4] & (i ? ~0u : ~0xfu)) != 0;
    if (level && !excep_line) pending_interrupts |= EXCEP_PENDING;
    excep_line = level;
}
// Only Timer64P1 is wired to the chip's reset; TIMMODE 2 on another timer is not modelled.
bool Board::watchdog_counting() const {
    auto control = registers.find(TIMER[1] + 0x20);
    return (watchdog.state == Watchdog::Active || watchdog.state == Watchdog::Service) &&
           control != registers.end() && (control->second >> 6 & 3);
}
void Board::watchdog_timeout(uint64_t cycle, uint8_t cause) {
    auto base = TIMER[1];
    watchdog.state = Watchdog::Timeout; watchdog.cause = cause; watchdog.reset_cycle = cycle;
    registers[base + 0x28] = (registers[base + 0x28] & ~0x4000u) | 0x8000; // WDFLAG set, WDEN cleared
    registers[base + 0x10] = registers[base + 0x14] = 0;                   // "the timer is reset"
    timers[1].deadline = UINT64_MAX;
    throw ChipReset(cycle);
}
// A write to Timer64P1 while it is a watchdog. True if the write was dealt with here (taken or ignored).
bool Board::watchdog_write(uint32_t off, uint32_t value, uint64_t cycle) {
    auto base = TIMER[1]; auto &w = watchdog;
    if (w.state == Watchdog::Disabled) return false;
    if (w.state == Watchdog::Timeout) { w.ignored_writes++; return true; }
    bool running = w.state == Watchdog::Active || w.state == Watchdog::Service;
    if (off == 0x10 || off == 0x14 || off == 0x18 || off == 0x1c) {
        if (w.state == Watchdog::Initial) return false;
        w.ignored_writes++; return true;
    }
    if (off == 0x20 || off == 0x24) {
        if (!running) return false;
        w.ignored_writes++; return true;
    }
    if (off != 0x28) return false;
    uint32_t key = value >> 16, &control = registers[base + 0x28];
    if (w.state == Watchdog::Initial) {
        control = (value & 0xffff4000u) | (control & ~value & 0x8000u); // WDFLAG is cleared by writing 1
        if (key == 0xa5c6 && (control & 0x4000)) w.state = Watchdog::PreActive;
        return true;
    }
    if ((value ^ control) & 0x4000) w.ignored_writes++; // WDEN is write-protected from Pre-active on
    control = (control & 0xffffu) | (value & 0xffff0000u);
    if (w.state == Watchdog::PreActive) {
        if (key == 0xda7e) {
            w.state = Watchdog::Active; w.last_service = cycle;
            control &= ~0x8000u; registers[base + 0x10] = registers[base + 0x14] = 0;
            timers[1].last = cycle; timers[1].fraction = 0;
        } else if (key != 0xa5c6) w.state = Watchdog::Initial;
        return true;
    }
    if (key == 0xa5c6) w.state = Watchdog::Service;
    else if (key != 0xda7e) watchdog_timeout(cycle, 2);
    else if (w.state == Watchdog::Service) {
        w.state = Watchdog::Active; w.services++; w.last_service = cycle;
        registers[base + 0x10] = registers[base + 0x14] = 0;
        timers[1].last = cycle; timers[1].fraction = 0;
    }
    return true;
}
Board::WatchdogState Board::watchdog_state(uint64_t cycle) {
    auto base = TIMER[1];
    if (watchdog.state != Watchdog::Timeout) update_timer(1, cycle);
    return {uint64_t(registers[base + 0x14]) << 32 | registers[base + 0x10],
            uint64_t(registers[base + 0x1c]) << 32 | registers[base + 0x18]};
}
void Board::schedule_timer(unsigned index, uint64_t cycle) {
    auto base = TIMER[index]; auto &timer = timers[index];
    uint32_t mode = registers[base + 0x20] >> 6 & 3;
    uint32_t global = registers[base + 0x24];
    uint32_t period = registers[base + 0x18];
    uint64_t numerator = index < 2 ? 2 : 1, denominator = index < 2 ? 31 : 2;
    if (index == 1 && watchdog.state != Watchdog::Disabled) {
        uint64_t period64 = uint64_t(registers[base + 0x1c]) << 32 | period;
        uint64_t counter = uint64_t(registers[base + 0x14]) << 32 | registers[base + 0x10];
        uint64_t needed = counter < period64 ? period64 - counter : 0;
        if (!watchdog_counting() || needed > (uint64_t(1) << 56)) timer.deadline = UINT64_MAX;
        else timer.deadline = needed ? cycle + (needed * denominator - timer.fraction + numerator - 1) / numerator : cycle;
        return;
    }
    if (!(global >> 2 & 3)) { // 64-bit general-purpose timer: TIM34:TIM12 counts to PRD34:PRD12.
        uint64_t period64 = uint64_t(registers[base + 0x1c]) << 32 | period;
        uint64_t counter = uint64_t(registers[base + 0x14]) << 32 | registers[base + 0x10];
        uint64_t needed = counter < period64 ? period64 - counter : period64 == UINT64_MAX ? UINT64_MAX : period64 + 1;
        if (!mode || (global & 3) != 3 || !period64 || needed > (uint64_t(1) << 56)) {
            timer.deadline = UINT64_MAX; return; // a match further off than any run (2^56 ticks) is not scheduled
        }
        timer.deadline = cycle + (needed * denominator - timer.fraction + numerator - 1) / numerator;
        return;
    }
    if (!mode || !(global & 1) || !period) { timer.deadline = UINT64_MAX; return; }
    if ((global >> 2 & 3) != 1) throw std::runtime_error("timer modes other than 64-bit general-purpose, dual 32-bit unchained and Timer64P1's watchdog are not implemented");
    uint64_t counter = registers[base + 0x10];
    uint64_t needed = counter < period ? period - counter : uint64_t(period) + 1;
    timer.deadline = cycle + (needed * denominator - timer.fraction + numerator - 1) / numerator;
}
void Board::update_timer(unsigned index, uint64_t cycle) {
    auto base = TIMER[index]; auto &timer = timers[index];
    if (cycle < timer.last) { timer.last = cycle; timer.fraction = 0; }
    uint32_t mode = registers[base + 0x20] >> 6 & 3;
    uint32_t period = registers[base + 0x18];
    uint64_t numerator = index < 2 ? 2 : 1, denominator = index < 2 ? 31 : 2;
    if (index == 1 && watchdog.state != Watchdog::Disabled) {
        if (!watchdog_counting()) { timer.last = cycle; timer.fraction = 0; return; }
        uint64_t period64 = uint64_t(registers[base + 0x1c]) << 32 | period;
        uint64_t old = uint64_t(registers[base + 0x14]) << 32 | registers[base + 0x10];
        uint64_t expiry = timer.deadline; // set when the counter was last scheduled: the cycle of the match
        uint64_t elapsed = (cycle - timer.last) * numerator + timer.fraction;
        uint64_t total = old + elapsed / denominator; timer.fraction = elapsed % denominator; timer.last = cycle;
        if (total >= period64) watchdog_timeout(std::min(expiry, cycle), 1);
        registers[base + 0x10] = uint32_t(total); registers[base + 0x14] = uint32_t(total >> 32);
        schedule_timer(index, cycle);
        return;
    }
    if (!(registers[base + 0x24] >> 2 & 3)) { // 64-bit general-purpose timer
        uint64_t period64 = uint64_t(registers[base + 0x1c]) << 32 | period;
        if (!mode || (registers[base + 0x24] & 3) != 3 || !period64) { timer.last = cycle; return; }
        if (mode == 3) throw std::runtime_error("timer continuous reload is not implemented");
        uint64_t elapsed = (cycle - timer.last) * numerator + timer.fraction;
        uint64_t ticks = elapsed / denominator; timer.fraction = elapsed % denominator; timer.last = cycle;
        uint64_t old = uint64_t(registers[base + 0x14]) << 32 | registers[base + 0x10];
        uint64_t total = old + ticks; // no wrap: a run is far shorter than 2^64 ticks, and a counter at its period restarts
        bool one_shot = false;
        if (ticks && (old < period64 ? total >= period64 : total - period64 > period64)) {
            registers[base + 0x44] |= 2;
            if (!(registers[base + 0x24] & 0x10) || (registers[base + 0x44] & 1)) event(TIMER_EVENT[index]);
            if (mode == 1) { registers[base + 0x20] &= ~0xc0u; total = period64; one_shot = true; }
        }
        if (!one_shot && period64 != UINT64_MAX) total %= period64 + 1;
        registers[base + 0x10] = uint32_t(total); registers[base + 0x14] = uint32_t(total >> 32);
        schedule_timer(index, cycle);
        return;
    }
    if (!mode || !(registers[base + 0x24] & 1) || !period) { timer.last = cycle; return; }
    uint64_t elapsed = (cycle - timer.last) * numerator + timer.fraction;
    uint64_t ticks = elapsed / denominator; timer.fraction = elapsed % denominator; timer.last = cycle;
    uint64_t old = registers[base + 0x10], total = old + ticks;
    if (ticks && (old < period ? total >= period : total >= uint64_t(period) * 2 + 1)) {
        registers[base + 0x44] |= 2;
        if (!(registers[base + 0x24] & 0x10) || (registers[base + 0x44] & 1)) event(TIMER_EVENT[index]);
        if (mode == 1) { registers[base + 0x20] &= ~0xc0u; total = period; }
        else if (mode == 3) throw std::runtime_error("timer continuous reload is not implemented");
    }
    registers[base + 0x10] = mode == 1 ? uint32_t(total) : uint32_t(total % (uint64_t(period) + 1));
    schedule_timer(index, cycle);
}
// The 3:4 half of a dual 32-bit unchained timer (TIMMODE 1): TIM34 counts to PRD34 under ENAMODE34 and TIM34RS.
bool Board::upper_counts(unsigned index) const {
    auto at = [&](uint32_t off) { auto found = registers.find(TIMER[index] + off); return found == registers.end() ? 0u : found->second; };
    return (at(0x24) >> 2 & 3) == 1 && (at(0x24) & 2) && (at(0x20) >> 22 & 3) && at(0x1c);
}
void Board::schedule_upper(unsigned index, uint64_t cycle) {
    auto base = TIMER[index]; auto &timer = timers34[index];
    if (!upper_counts(index)) { timer.deadline = UINT64_MAX; return; }
    if (registers[base + 0x24] & 0xff00) throw std::runtime_error("TIM34's prescaler (TDDR34, PSC34) is not implemented");
    if ((registers[base + 0x20] >> 22 & 3) == 3) throw std::runtime_error("timer continuous reload is not implemented");
    uint64_t numerator = index < 2 ? 2 : 1, denominator = index < 2 ? 31 : 2;
    uint64_t counter = registers[base + 0x14], period = registers[base + 0x1c];
    uint64_t needed = counter < period ? period - counter : period + 1;
    timer.deadline = cycle + (needed * denominator - timer.fraction + numerator - 1) / numerator;
}
void Board::update_upper(unsigned index, uint64_t cycle) {
    auto base = TIMER[index]; auto &timer = timers34[index];
    if (cycle < timer.last) { timer.last = cycle; timer.fraction = 0; }
    if (!upper_counts(index)) { timer.last = cycle; return; }
    uint64_t numerator = index < 2 ? 2 : 1, denominator = index < 2 ? 31 : 2;
    uint64_t elapsed = (cycle - timer.last) * numerator + timer.fraction;
    uint64_t ticks = elapsed / denominator; timer.fraction = elapsed % denominator; timer.last = cycle;
    uint64_t old = registers[base + 0x14], period = registers[base + 0x1c], total = old + ticks;
    bool one_shot = (registers[base + 0x20] >> 22 & 3) == 1, matched = ticks && (old < period ? total >= period : total >= period * 2 + 1);
    if (matched) {
        registers[base + 0x44] |= 0x20000;
        if (!(registers[base + 0x24] & 0x10) || (registers[base + 0x44] & 0x10000)) {
            event(TIMER_EVENT34[index]);
            if (index == 0) edma.event(11); // T64P0_TINT34. Timers 2 and 3 request from EDMA3_1, which isn't modelled.
        }
        if (one_shot) registers[base + 0x20] &= ~0xc00000u;
    }
    registers[base + 0x14] = matched && one_shot ? uint32_t(period) : uint32_t(total % (period + 1));
    schedule_upper(index, cycle);
}
void Board::advance(uint64_t cycle) {
    if (!enabled || (!eager_polling && cycle < deadline)) return;
    for (unsigned i = 0; i < timers.size(); i++) if (cycle >= timers[i].deadline) update_timer(i, cycle);
    for (unsigned i = 0; i < timers34.size(); i++) if (cycle >= timers34[i].deadline) update_upper(i, cycle);
    for (unsigned i = 0; i < PSC.size(); i++) if (cycle >= psc_deadline[i]) {
        // Preserve the MMC engine's stopped-clock accounting through the transition edge.
        if (cycle) mmcsd.advance(cycle - 1);
        complete_psc(i);
    }
    if (pru.running() && !pru_busy) {
        // A PRU's own bus access can come back here (a register read advances its device): not into the PRUs.
        struct Busy { bool &flag; Busy(bool &f) : flag(f) { flag = true; } ~Busy() { flag = false; } } busy{pru_busy};
        pru_now = cycle; pru.run(cycle - cycle % PRU_QUANTUM);
    }
    for (auto &controller : spi) controller.advance(cycle);
    while (cycle >= panel.next) {
        unsigned channel = PanelStream::ORDER[panel.position / 3], part = panel.position % 3;
        if (!part) panel.sending = panel.levels[channel];
        uart[1].receive(uint8_t(part == 0 ? 0xb0 | channel : part == 1 ? panel.sending & 0x7f : panel.sending >> 7), panel.next);
        if (part == 2) { panel.messages++; panel.next = panel.message_start += PanelStream::MESSAGE_CYCLES; }
        else panel.next += std::min<uint64_t>(std::max<uint64_t>(uart[1].character_cycles(), 1), PanelStream::MESSAGE_CYCLES / 3);
        panel.position = (panel.position + 1) % 48;
    }
    while (!gpio_scheduled.empty() && cycle >= gpio_scheduled.front().cycle) {
        GpioEdge edge = gpio_scheduled.front(); gpio_scheduled.pop_front();
        gpio_input(edge.bank, edge.pin, edge.high);
    }
    while (cycle >= midi.next) {
        uint8_t byte = midi.queue.front(); midi.queue.pop_front();
        uart[0].receive(byte, midi.next) ? midi.delivered++ : midi.ignored++;
        midi.next = midi.queue.empty() ? UINT64_MAX : midi.next + midi_character();
    }
    for (auto &controller : uart) controller.advance(cycle);
    mmcsd.advance(cycle);
    i2c.advance(cycle);
    mcasp.advance(cycle);
    usb.advance(cycle);
    edma_now = cycle; edma.service(cycle);
    deadline = UINT64_MAX;
    for (const auto &timer : timers) deadline = std::min(deadline, timer.deadline);
    for (const auto &timer : timers34) deadline = std::min(deadline, timer.deadline);
    for (auto at : psc_deadline) deadline = std::min(deadline, at);
    for (const auto &controller : spi) deadline = std::min(deadline, controller.next_event());
    for (const auto &controller : uart) deadline = std::min(deadline, controller.next_event());
    deadline = std::min({deadline, panel.next, midi.next});
    if (!gpio_scheduled.empty()) deadline = std::min(deadline, gpio_scheduled.front().cycle);
    deadline = std::min({deadline, mmcsd.next_event(), i2c.next_event(), mcasp.next_event(), usb.next_event(), edma.next_event()});
    if (pru.running()) deadline = std::min(deadline, cycle - cycle % PRU_QUANTUM + PRU_QUANTUM);
}
void Board::record(uint32_t address, uint32_t value, uint32_t size, bool write, uint64_t cycle, uint32_t pc) {
    log[accesses++ % log.size()] = BoardAccess{cycle, pc, address, value, size, uint32_t(write)};
    if (!capture.on || (!write && capture.writes_only)) return;
    bool wanted = false;
    for (auto [start, end] : capture.ranges) if (address >= start && address < end) { wanted = true; break; }
    if (!wanted) return;
    if (!write && !capture.rows.empty()) {
        auto &last = capture.rows.back();
        if (!last.write && last.pc == pc && last.address == address && last.value == value && last.size == size) {
            last.repeat++; return;
        }
    }
    if (capture.rows.size() >= capture.limit) { capture.dropped++; return; }
    capture.rows.push_back({cycle, pc, address, value, size, uint32_t(write), 1});
    capture.recorded++;
}
uint32_t Board::read_word(uint32_t address, uint64_t cycle) {
    advance(cycle);
    // SYS/BIOS Cache_wait performs a dummy write/read of EMIFB_CFG to drain DDR writes.
    // RAM is coherent, so the barrier is already complete. These two registers are read-only.
    if (address == DDRC) return 0x40311b1f;
    if (address == DDRC + 4) return 0x40000004; // asynchronous clocks; inherited PHY ready.
    if (address >= DDRC && address < DDRC + 0x1000) throw unknown(address);
    if (address == SYSCFG1 + 0xc || address == SYSCFG1 + 0x10) return registers[address];
    if (address >= SYSCFG1 && address < SYSCFG1 + 0x1c) throw unknown(address);
    for (unsigned index = 0; index < UART.size(); index++) if (address >= UART[index] && address < UART[index] + 0x38) {
        // The stock driver disables PWREMU before enabling the module's functional clock.
        // Keep the configuration plane accessible; serial shifting is clock-gated.
        return uart[index].read(address - UART[index], cycle);
    }
    if (address >= EDMA && address < EDMA + 0x8000) {
        if ((registers[PSC[0] + 0x800] & 63) != 3) throw std::runtime_error("EDMA CC0 module is not enabled in PSC0");
        return edma.read(address - EDMA);
    }
    // EDMA3_0's transfer controllers (SPRUH79C 16.4.3). A transfer takes no time here and none fails, so TCSTAT reads
    // idle and the error registers 0. TCCFG: 4 FIFO entries, a 64-bit bus, a 128-byte FIFO (Table 16-66).
    // As a unit reads them (Enaga's session 28): REVID 0x40008B00, and an idle TCSTAT 0x100 on a controller never
    // used, 0x1100 and 0x1900 on used ones. Bits 12-11 are DFSTRTPTR, the head of the 4-entry destination FIFO: here
    // it steps with each transfer request, which is a reading of those three values and not timed.
    if (address >= EDMA + 0x8000 && address < EDMA + 0x8800) {
        uint32_t off = address & 0x3ff;
        if (off == 0) return 0x40008b00;
        if (off == 4) return 0x212;
        // PROGBUSY and SRCACTV (bits 0 and 1) while a transfer holds the controller.
        if (off == 0x100) return 0x100 | (edma.transfer_requests((address >> 10) & 1) & 3) << 11 | (edma.busy((address >> 10) & 1) ? 3 : 0);
        if (off == 0x120 || off == 0x12c) return 0;
        if (off == 0x124 || off == 0x140) return registers[address];
        throw unknown(address);
    }
    if (address >= GPIO && address < GPIO + 0xd8) {
        if ((registers[PSC[1] + 0x80c] & 63) != 3) throw std::runtime_error("GPIO module is not enabled in PSC1");
        uint32_t off = address - GPIO;
        if (off == 8) return registers[address];
        if (off < 0x10 || off & 3) throw unknown(address);
        unsigned pair = (off - 0x10) / 0x28, reg = (off - 0x10) % 0x28;
        uint32_t base = GPIO + 0x10 + pair * 0x28;
        if (reg == 8 || reg == 12) return registers[base + 4];
        if (reg == 0x10) return gpio_levels(pair);
        if (reg == 0x18 || reg == 0x20) return registers[base + reg - 4];
        return registers[address];
    }
    for (unsigned index = 0; index < PSC.size(); index++) if (address >= PSC[index] && address < PSC[index] + 0x1000) {
        uint32_t off = address - PSC[index], count = index ? 32 : 16;
        if (off == 0x120 || off == 0x128 || off == 0x200 || off == 0x204 || off == 0x300 || off == 0x304 ||
            (off >= 0x800 && off < 0x800 + count * 4 && !(off & 3)) ||
            (off >= 0xa00 && off < 0xa00 + count * 4 && !(off & 3))) return registers[address];
        throw unknown(address);
    }
    if (address >= SYSCFG && address < SYSCFG + 0x190) {
        if (address == SYSCFG + 0x184) return usb.phy_value(cycle);
        if (syscfg(address - SYSCFG)) return registers[address];
        throw unknown(address);
    }
    for (unsigned i = 0; i < TIMER.size(); i++) if (address >= TIMER[i] && address < TIMER[i] + 0x80) {
        if (!timer_register(address - TIMER[i])) throw unknown(address);
        update_timer(i, cycle); update_upper(i, cycle); return registers[address];
    }
    // PDCCMD (SPRUFK5A 9.3): MEGPD is bit 16, and bits 15-0 always read 1.
    if (address == PDC) return (megpd() ? 0x10000u : 0u) | 0xffffu;
    uint32_t off = address - INTC;
    if (off < 0x200) {
        // After a discarded low store the event flags read as before: on the unit EVTFLAG0-3, EFR and IERR
        // were unchanged by STW, STH and STB at 0x0, 0x10 and 0x200 (bench M2, LOWW).
        if (group(off, 0) || group(off, 0x80) || group(off, 0xc0) || (0x104 <= off && off <= 0x10c && !(off & 3)))
            return registers[address];
        if (group(off, 0x20) || group(off, 0x40)) return 0;
        if (group(off, 0xa0)) return registers[INTC + off - 0xa0] & ~registers[INTC + off - 0x20];
        if (group(off, 0xe0)) return registers[INTC + off - 0xe0] & ~registers[INTC + off - 0x20];
        // INTXSTAT: no dropped interrupt is ever recorded here (the model keeps one pending bit per interrupt and
        // does not detect a second event before the first is taken), so it reads 0. INTXCLR is write-only.
        if (off == 0x180 || off == 0x184) return 0;
        throw unknown(address);
    }
    off = address - CACHE;
    if (off == 0 || off == 0x20 || off == 0x24 || off == 0x40 || off == 0x44 || cache_base(off)) return registers[address];
    if (cache_base(off - 4) || cache_command(off)) return 0; // coherent memory: maintenance completes immediately
    if (0x8000 <= off && off < 0x8400 && !(off & 3)) return registers[address];
    throw unknown(address);
}
void Board::write_word(uint32_t address, uint32_t value, uint64_t cycle) {
    advance(cycle);
    if (address == DDRC || address == DDRC + 4) return;
    if (address >= DDRC && address < DDRC + 0x1000) throw unknown(address);
    if (address == SYSCFG1 + 0xc || address == SYSCFG1 + 0x10) { registers[address] = value; return; }
    if (address >= SYSCFG1 && address < SYSCFG1 + 0x1c) throw unknown(address);
    for (unsigned index = 0; index < UART.size(); index++) if (address >= UART[index] && address < UART[index] + 0x38) {
        uart[index].write(address - UART[index], value, cycle); return;
    }
    if (address >= EDMA && address < EDMA + 0x8000) {
        if ((registers[PSC[0] + 0x800] & 63) != 3) throw std::runtime_error("EDMA CC0 module is not enabled in PSC0");
        edma.write(address - EDMA, value); return;
    }
    if (address >= EDMA + 0x8000 && address < EDMA + 0x8800) {
        uint32_t off = address & 0x3ff;
        if (off == 0x124) registers[address] = value & 0xd;         // ERREN
        else if (off == 0x140) registers[address] = value & 7;      // RDRATE
        else if (off != 0x128 && off != 0x130) throw unknown(address);   // ERRCLR, ERRCMD: no error is ever set
        return;
    }
    if (address >= GPIO && address < GPIO + 0xd8) {
        if ((registers[PSC[1] + 0x80c] & 63) != 3) throw std::runtime_error("GPIO module is not enabled in PSC1");
        uint32_t off = address - GPIO;
        if (off == 8) { registers[address] = value & 0x1ff; return; }
        if (off < 0x10 || off & 3) throw unknown(address);
        unsigned pair = (off - 0x10) / 0x28, reg = (off - 0x10) % 0x28;
        uint32_t base = GPIO + 0x10 + pair * 0x28;
        uint32_t previous = gpio_levels(pair);
        Driven driven = gpio_driven(pair);
        if (pair == 4) value &= 0xffff;
        if (reg == 0x10) throw std::runtime_error("GPIO IN_DATA is read-only");
        if (reg == 8 || reg == 0x14 || reg == 0x1c) registers[base + (reg == 8 ? 4 : reg)] |= value;
        else if (reg == 12 || reg == 0x18 || reg == 0x20) registers[base + (reg == 12 ? 4 : reg - 4)] &= ~value;
        else if (reg == 0x24) registers[address] &= ~value;
        else registers[address] = value;
        gpio_edges(pair, previous);
        gpio_record(pair, driven, cycle);
        return;
    }
    for (unsigned index = 0; index < PSC.size(); index++) if (address >= PSC[index] && address < PSC[index] + 0x1000) {
        uint32_t base = PSC[index], off = address - base, count = index ? 32 : 16;
        if (off >= 0xa00 && off < 0xa00 + count * 4 && !(off & 3)) {
            if ((value & 7) > 3) throw std::runtime_error("PSC automatic sleep/wake is not implemented");
            uint32_t before = registers[address];
            registers[address] = value & (index ? 0x80000007 : 0x80000707);
            if (index == 0 && off == 0xa00 + 15 * 4 && ((before ^ registers[address]) & 0x100)) {
                dsp_held = !(registers[address] & 0x100); dsp_reset++;       // LRST acts at once, with no PTCMD
                registers[base + 0x800 + 15 * 4] = (registers[base + 0x800 + 15 * 4] & ~0x100u) | (registers[address] & 0x100);
            }
            return;
        }
        if (off == 0x120) {
            registers[base + 0x128] |= value & 3;
            // Functional transition latency, not a measurement of the physical PSC.
            if (value & 3) psc_deadline[index] = cycle + 16;
            return;
        }
        if (off == 0x300 || off == 0x304) {
            if (!(value & 1)) throw std::runtime_error("PSC power-domain shutdown is not implemented");
            registers[address] = value; return;
        }
        throw unknown(address);
    }
    if (address >= SYSCFG && address < SYSCFG + 0x190) {
        auto off = address - SYSCFG;
        if (!syscfg(off)) throw unknown(address);
        if (off == 0x38 || off == 0x3c) { registers[address] = value; return; }
        if (registers[SYSCFG + 0x38] != 0x83e70b13 || registers[SYSCFG + 0x3c] != 0x95a4f1e0) return;
        if (off == 0x44) { registers[address] = (value & 0xfffffc00) | 1; return; }
        if (off == 0x184) { usb.configure_phy(value, cycle); registers[address] = value & 0xffff; return; }
        uint32_t previous1 = 0, previous2 = 0;
        bool matrix_mux = keys_down && !liven && (off == 0x138 || off == 0x13c || off == 0x140 || off == 0x14c);
        if (matrix_mux) { previous1 = gpio_levels(1); previous2 = gpio_levels(2); }
        Driven driven = gpio_driven(3);
        if (off == 0x178) registers[SYSCFG + 0x174] &= ~value;
        else if (off == 0x174) registers[address] |= value;
        else registers[address] = value;
        if (matrix_mux) { gpio_edges(1, previous1); gpio_edges(2, previous2); }
        if (off == 0x164) gpio_record(3, driven, cycle);
        return;
    }
    for (unsigned i = 0; i < TIMER.size(); i++) if (address >= TIMER[i] && address < TIMER[i] + 0x80) {
        auto off = address - TIMER[i];
        if (!timer_register(off)) throw unknown(address);
        update_timer(i, cycle); update_upper(i, cycle);
        if (i == 1 && watchdog_write(off, value, cycle)) { schedule_timer(i, cycle); schedule_upper(i, cycle); return; }
        if (off == 0x44) registers[address] = (value & 0x50005u) | (registers[address] & ~(value & 0xa000au) & 0xa000au);
        else registers[address] = value;
        if (off == 0x24 && !(value & 1)) { registers[TIMER[i] + 0x10] = 0; timers[i].fraction = 0; }
        if (off == 0x24 && !(value & 2)) { registers[TIMER[i] + 0x14] = 0; timers34[i].fraction = 0; } // TIM34 held in reset
        if (i == 1 && off == 0x24) // TIMMODE 2 with both halves out of reset: the watchdog's Initial state
            watchdog.state = (value & 0xf) == 0xb ? Watchdog::Initial : Watchdog::Disabled;
        schedule_timer(i, cycle); schedule_upper(i, cycle); return;
    }
    if (address == PDC) { registers[PDC] = value & 0x10000; return; }
    uint32_t off = address - INTC;
    if (off < 0x200) {
        if (group(off, 0x20)) {
            for (unsigned bit = 0; bit < 32; bit++) if (value & (1u << bit)) event(((off - 0x20) / 4) * 32 + bit);
            return;
        }
        if (group(off, 0x40)) { registers[INTC + off - 0x40] &= ~value; excep_update(); return; }
        if (group(off, 0x80) || group(off, 0xc0) || (0x104 <= off && off <= 0x10c && !(off & 3))) {
            uint32_t previous = registers[address];
            registers[address] = off >= 0x104 ? value & 0x7f7f7f7f : value;
            if (reserved_low_writes && !reserved_writes.empty()) {
                try { reserved_guard(); }
                catch (...) { registers[address] = previous; throw; }
            }
            if (group(off, 0xc0)) excep_update();
            return;
        }
        if (off == 0x184) return;   // INTXCLR: nothing recorded to clear
        throw unknown(address);
    }
    off = address - CACHE;
    if (off == 0 || off == 0x20 || off == 0x40) registers[address] = (value & 7) | (off ? 0 : 0x01010000);
    else if (off == 0x24 || off == 0x44) registers[address] = (value & 1) | ((registers[address] & 1) << 16);
    else if (cache_base(off)) registers[address] = value & ~3u;
    else if (cache_base(off - 4) || cache_command(off)) {}
    else if (0x8000 <= off && off < 0x8400 && !(off & 3)) registers[address] = value & 9;
    else throw unknown(address);
    if (cache_written) cache_written(off, value);
}
// The PSC module that gates a peripheral's address (SPRUH79C Tables 8-1, 8-2), as (psc << 8 | module), or -1 for a
// peripheral with no module (I2C0, Timer64P0-P3, SYSCFG, the PSCs, the interrupt and cache controllers).
static int psc_module(uint32_t address) {
    struct Range { uint32_t start, end; int module; };
    static constexpr Range ranges[] = {
        {0x01c00000, 0x01c08000, 0x000}, {0x01c08000, 0x01c08400, 0x001}, {0x01c08400, 0x01c08800, 0x002},
        {Pru::BASE, Pru::BASE + Pru::SIZE, 0x00d}, {0x01c41000, 0x01c41080, 0x004}, {0x01c40000, 0x01c40078, 0x005}, {0x01c42000, 0x01c42038, 0x009},
        {0x01e00000, 0x01e10000, 0x101}, {0x01e26000, 0x01e260d8, 0x103}, {DDRC, DDRC + 0x1000, 0x106},
        {0x01d00000, 0x01d03000, 0x107}, {0x01f0e000, 0x01f0e080, 0x10a}, {0x01e28000, 0x01e28060, 0x10b},
        {0x01d0c000, 0x01d0c038, 0x10c}, {0x01d0d000, 0x01d0d038, 0x10d},
    };
    for (const auto &r : ranges) if (address >= r.start && address < r.end) return r.module;
    return -1;
}
void Board::psc_check(uint32_t address, bool write, uint64_t cycle, uint32_t pc) {
    int found = psc_module(address);
    if (found < 0) return;
    unsigned index = unsigned(found) >> 8, module = unsigned(found) & 0xff;
    uint32_t state = registers[PSC[index] + 0x800 + module * 4] & 63;
    if (state == 3) return;
    psc_violations.push_back({cycle, pc, address, uint32_t(write), index, module, state}); psc_logged++;
    if (psc_violations.size() > PSC_LOG) psc_violations.pop_front();
    if (psc_strict) {
        char text[160];
        std::snprintf(text, sizeof text, "%s of 0x%08x with PSC%u module %u in state %u (not Enable)",
                      write ? "write" : "read", address, index, module, state);
        throw std::runtime_error(text);
    }
}
uint32_t Board::read(uint32_t address, uint32_t size, uint64_t cycle, uint32_t pc, bool trace) {
    if (!contains(address, size) || (address & 3) + size > 4) throw unknown(address);
    if (trace) psc_check(address, false, cycle, pc);
    InvalidateDeadline changed{deadline};
    deadline = 0; // reads can consume FIFOs, acknowledge flags, or generate DMA requests
    if (address == USB0 + 0x80c || address == USB0 + 0x84c) {
        // Not documented registers (StarterWare reads them as Stellaris status words). The unit read 0 at
        // both with no exception or event flag: M1 bench I5, USB0 clocked, PHY ready, no host attached.
        if (!trace || pc == 0xfffffff0 || size != 4)
            throw std::runtime_error("USB reserved words are measured for aligned 32-bit CPU reads only");
        advance(cycle);
        if (!usb.clock_running() || !usb.phy_ready)
            throw std::runtime_error("USB reserved words are measured only with USB0 clocked and its PHY ready");
        usb_reserved_count++;
        if (usb_reserved_reads.size() < 4096) usb_reserved_reads.push_back({cycle, 0, pc, address, size});
        record(address, 0, size, false, cycle, pc);
        return 0;
    }
    if (address - Pru::BASE < Pru::SIZE) {
        uint32_t value = pru.read(address - Pru::BASE, size, cycle);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    if (address >= USB0 && address < USB0 + 0x10000) {
        uint32_t value = usb.read(address - USB0, size, cycle);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    if (address >= MCASP0 && address < MCASP0 + 0x2004) {
        uint32_t value = mcasp.read(address - MCASP0, size, cycle);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    if (address >= I2C0 && address < I2C0 + 0x60) {
        uint32_t value = i2c.read(address - I2C0, size, cycle);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    if (address >= MMCSD && address < MMCSD + 0x78) {
        uint32_t value = mmcsd.read(address - MMCSD, size, cycle, pc == 0xfffffff0);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    for (unsigned index = 0; index < SPI.size(); index++) if (address >= SPI[index] && address < SPI[index] + 0x80) {
        uint32_t module = index ? PSC[1] + 0x828 : PSC[0] + 0x810;
        if ((registers[module] & 63) != 3) throw std::runtime_error("SPI module is not enabled in PSC");
        uint32_t value = spi[index].read(address - SPI[index], size, cycle);
        if (trace) record(address, value, size, false, cycle, pc);
        return value;
    }
    uint32_t value = read_word(address & ~3u, cycle) >> ((address & 3) * 8);
    if (size < 4) value &= (1u << (size * 8)) - 1;
    if (trace) record(address, value, size, false, cycle, pc);
    return value;
}
void Board::write(uint32_t address, uint32_t value, uint32_t size, uint64_t cycle, uint32_t pc, bool trace) {
    if (!contains(address, size) || (address & 3) + size > 4) throw unknown(address);
    if (trace) psc_check(address, true, cycle, pc);
    InvalidateDeadline changed{deadline};
    deadline = 0;
    if (address == USB0 + 0x808 || address == USB0 + 0x848) {
        // The matching interrupt-disable words: a store of 0 changed nothing on the unit (M1 bench I5).
        if (!trace || pc == 0xfffffff0 || size != 4 || value)
            throw std::runtime_error("USB reserved words are measured for aligned 32-bit CPU stores of 0 only");
        advance(cycle);
        if (!usb.clock_running() || !usb.phy_ready)
            throw std::runtime_error("USB reserved words are measured only with USB0 clocked and its PHY ready");
        record(address, value, size, true, cycle, pc);
        usb_reserved_count++;
        if (usb_reserved_reads.size() < 4096) usb_reserved_reads.push_back({cycle, 0, pc, address, size});
        return;
    }
    if (trace) record(address, value, size, true, cycle, pc);
    if (address - Pru::BASE < Pru::SIZE) { pru.write(address - Pru::BASE, value, size, cycle); return; }
    if (address >= USB0 && address < USB0 + 0x10000) { usb.write(address - USB0, value, size, cycle); return; }
    if (address >= MCASP0 && address < MCASP0 + 0x2004) {
        mcasp.write(address - MCASP0, value, size, cycle); return;
    }
    if (address >= I2C0 && address < I2C0 + 0x60) {
        i2c.write(address - I2C0, value, size, cycle); return;
    }
    if (address >= MMCSD && address < MMCSD + 0x78) {
        mmcsd.write(address - MMCSD, value, size, cycle); return;
    }
    for (auto base : UART) if (address >= base && address < base + 0x38) {
        uint32_t offset = address - base;
        if ((offset & ~3u) == 0x30 && size < 4) {
            uint32_t shift = (offset & 3) * 8, mask = ((1u << (size * 8)) - 1) << shift;
            value = (read_word(address & ~3u, cycle) & ~mask) | ((value << shift) & mask);
        } else if (offset & 3) return;
        // THR and RBR share an address. Never read RBR to synthesize a byte write.
        write_word(address & ~3u, value, cycle); return;
    }
    for (unsigned index = 0; index < SPI.size(); index++) if (address >= SPI[index] && address < SPI[index] + 0x80) {
        uint32_t module = index ? PSC[1] + 0x828 : PSC[0] + 0x810;
        if ((registers[module] & 63) != 3) throw std::runtime_error("SPI module is not enabled in PSC");
        spi[index].write(address - SPI[index], value, size, cycle);
        return;
    }
    if (size == 4) write_word(address, value, cycle);
    else {
        uint32_t shift = (address & 3) * 8, mask = ((1u << (size * 8)) - 1) << shift;
        write_word(address & ~3u, (read_word(address & ~3u, cycle) & ~mask) | ((value << shift) & mask), cycle);
    }
}
BoardAccess Board::access(uint64_t sequence) const {
    if (sequence >= accesses || sequence + log.size() < accesses) throw std::runtime_error("MMIO trace entry expired");
    return log[sequence % log.size()];
}
