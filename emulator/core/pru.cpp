#include "pru.h"
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>

void Pru::power_on() {
    core = {}; dsp_strays = 0;
    for (auto &ram : data) ram.fill(0);
    for (auto &ram : code) ram.fill(0);
}
// The RAMs keep their contents (assumed: a module reset resets logic, and nothing says it clears memory).
void Pru::module_reset() {
    for (auto &c : core) {
        c.enabled = c.counting = c.sleeping = c.carry = c.single_step = false;
        c.pc = c.pc_reset = c.cycle_count = c.wakeup = c.block_index = c.pointer0 = c.pointer1 = 0;
    }
}
void Pru::fault(unsigned k, const char *what, uint32_t word) const {
    char text[160];
    std::snprintf(text, sizeof text, "PRU%u: %s (instruction 0x%08x at word %u)", k, what, word, core[k].pc);
    throw std::runtime_error(text);
}
// PRU cycles a load or store takes beyond the instruction's own. Measured on the unit as the period of a
// five-instruction polling loop (Enaga unit sessions 8 and 11): 91 ns reading shared RAM, 118 ns a PSC register,
// 127 ns GPIO IN_DATA, 171 ns DDR; at 5.376 ns a cycle that is 17, 22, 24 and 32 cycles, so 12, 17, 19 and 27
// for the load. Assumed: every other register as the PSC, the core's own memories 2, writes as reads.
unsigned Pru::latency(uint32_t address) {
    if (address < 0x10000) return 2;
    if (address - 0x80000000u < 0x20000) return 12;
    if (address - 0xc0000000u < 0x20000000u) return 27;
    if (address - 0x01e26000u < 0x1000) return 19;
    return 17;
}
// The constants table LBCO and SBCO index (SPRUH79C Table 12-1). Entries 24 to 31 take a field from the core's
// CONTABBLKIDX0, CONTABPROPTR0 and CONTABPROPTR1.
uint32_t Pru::constant(unsigned k, unsigned entry) const {
    static constexpr uint32_t fixed[24] = {
        0x00004000, 0x01c20000, 0x01c22000, 0x00000000, 0x00002000, 0x01c40000, 0x01c41000, 0x01c42000,
        0x01d02000, 0x01d06000, 0x01d0a000, 0x01d0c000, 0x01d0d000, 0x01e00000, 0x01e25000, 0x01e10000,
        0x01e12000, 0x01e28000, 0x01f00000, 0x01f02000, 0x01f04000, 0x01f06000, 0x01f07000, 0x01f08000};
    const Core &c = core[k];
    switch (entry) {
    case 24: return (c.block_index & 15) << 8;
    case 25: return 0x01d00000 | (c.block_index >> 16 & 15) << 8;
    case 26: return 0x01d04000;
    case 27: return 0x01d08000;
    case 28: return 0x11000000 | (c.pointer0 & 0xffff) << 8;
    case 29: return 0x40000000 | (c.pointer0 >> 16) << 8;
    case 30: return 0x80000000 | (c.pointer1 & 0xffff) << 8;
    case 31: return 0xc0000000 | (c.pointer1 >> 16) << 8;
    default: return fixed[entry];
    }
}
// The control block (SPRUH79C 12.8.1.3). CONTROL: bit 0 SOFTRESET (writing 0 resets the core, its program counter
// taking PCRESETVAL; reads 1), 1 ENABLE, 2 SLEEPING (stored), 3 COUNTENABLE, 8 SINGLESTEP, 15 RUNSTATE (read-only),
// 31-16 PCRESETVAL. +4 STATUS: the program counter, in words. +8 WAKEUP (stored). +0xC CYCLECNT: one for every
// cycle with ENABLE and COUNTENABLE set; at 0xFFFFFFFF it stops and clears COUNTENABLE; a write clears it, only
// while the counter or the core is disabled. +0x10 STALLCNT reads 0. +0x20, +0x28, +0x2C the constants table's
// programmable fields. +0x400 the registers R0-R31 and +0x480 the constants table, for debug: read-only here.
uint32_t Pru::control_read(unsigned k, uint32_t offset) const {
    const Core &c = core[k];
    if (offset >= 0x400 && offset < 0x480) return c.r[(offset - 0x400) / 4];
    if (offset >= 0x480) return constant(k, (offset - 0x480) / 4);
    switch (offset) {
    case 0x0: return 1u | (c.enabled ? 2u : 0) | (c.sleeping ? 4u : 0) | (c.counting ? 8u : 0) | (c.single_step ? 0x100u : 0) |
                     (c.enabled ? 0x8000u : 0) | (c.pc_reset << 16);
    case 0x4: return c.pc;
    case 0x8: return c.wakeup;
    case 0xc: return c.cycle_count;
    case 0x20: return c.block_index;
    case 0x28: return c.pointer0;
    case 0x2c: return c.pointer1;
    default: return 0;
    }
}
void Pru::control_write(unsigned k, uint32_t offset, uint32_t value, uint64_t cycle) {
    Core &c = core[k];
    if (offset == 0x0) {
        bool was = c.enabled;
        c.pc_reset = value >> 16; c.counting = value & 8; c.sleeping = value & 4; c.single_step = value & 0x100;
        if (!(value & 1)) { c.pc = c.pc_reset; c.carry = false; c.was_reset = true; }
        c.enabled = value & 2;
        if (c.enabled && !was) c.next = cycle;
    } else if (offset == 0x8) c.wakeup = value;
    else if (offset == 0xc) { if (!c.counting || !c.enabled) c.cycle_count = 0; }
    else if (offset == 0x20) c.block_index = value & 0x000f000f;
    else if (offset == 0x28) c.pointer0 = value;
    else if (offset == 0x2c) c.pointer1 = value;
}
uint8_t *Pru::block(uint32_t offset, unsigned size) {
    if (offset + size <= 0x200) return data[0].data() + offset;
    if (offset >= 0x2000 && offset + size <= 0x2200) return data[1].data() + (offset - 0x2000);
    if (offset >= 0x8000 && offset + size <= 0x9000) return code[0].data() + (offset - 0x8000);
    if (offset >= 0xc000 && offset + size <= 0xd000) return code[1].data() + (offset - 0xc000);
    return nullptr;
}
uint32_t Pru::read(uint32_t offset, unsigned size, uint64_t) {
    if (uint8_t *at = block(offset, size)) { uint32_t value = 0; std::memcpy(&value, at, size); return value; }
    for (unsigned k = 0; k < 2; k++) if (offset - (0x7000 + 0x800 * k) < 0x500) {
        uint32_t value = control_read(k, (offset - (0x7000 + 0x800 * k)) & ~3u) >> ((offset & 3) * 8);
        return size < 4 ? value & ((1u << (size * 8)) - 1) : value;
    }
    dsp_strays++;
    return 0;
}
void Pru::write(uint32_t offset, uint32_t value, unsigned size, uint64_t cycle) {
    if (uint8_t *at = block(offset, size)) { std::memcpy(at, &value, size); return; }
    for (unsigned k = 0; k < 2; k++) if (offset - (0x7000 + 0x800 * k) < 0x500) {
        if (size != 4 || (offset & 3)) throw std::runtime_error("PRU control registers take aligned 32-bit writes");
        control_write(k, offset - (0x7000 + 0x800 * k), value, cycle);
        return;
    }
    dsp_strays++;
}
uint32_t Pru::local_read(unsigned k, uint32_t address, unsigned size, uint64_t cycle) {
    if (address >= 0x10000) { core[k].bus_reads++; return bus_read(address, size, k); }
    if (address + size <= 0x200) { uint32_t value = 0; std::memcpy(&value, data[k].data() + address, size); return value; }
    if (address >= 0x2000 && address + size <= 0x2200) { uint32_t value = 0; std::memcpy(&value, data[k ^ 1].data() + address - 0x2000, size); return value; }
    if (address >= 0x7000 && address < 0x8000 && (address & 0x7ff) < 0x500) return read(address, size, cycle);
    core[k].strays++;
    return 0;
}
void Pru::local_write(unsigned k, uint32_t address, uint32_t value, unsigned size, uint64_t cycle) {
    if (address >= 0x10000) { core[k].bus_writes++; bus_write(address, value, size, k); return; }
    if (address + size <= 0x200) { std::memcpy(data[k].data() + address, &value, size); return; }
    if (address >= 0x2000 && address + size <= 0x2200) { std::memcpy(data[k ^ 1].data() + address - 0x2000, &value, size); return; }
    if (address >= 0x7000 && address < 0x8000 && (address & 0x7ff) < 0x500) { write(address, value, size, cycle); return; }
    core[k].strays++;
}
uint64_t Pru::next_event() const {
    uint64_t at = UINT64_MAX;
    for (const auto &c : core) if (c.enabled && c.next < at) at = c.next;
    return at;
}
void Pru::run(uint64_t until) {
    if (!running()) return;
    if (clock_running && !clock_running()) {       // the clock is stopped: nothing runs, and no time is owed
        for (auto &c : core) if (c.enabled && c.next < until) c.next = until;
        return;
    }
    for (;;) {
        int k = -1;
        for (int i = 0; i < 2; i++) if (core[i].enabled && core[i].next < until && (k < 0 || core[i].next < core[k].next)) k = i;
        if (k < 0) return;
        step(unsigned(k));
    }
}
namespace {
// A register field: bits 4-0 the register, 7-5 the part (.b0-.b3, .w0-.w2, or all of it).
struct Field { unsigned reg, shift; uint32_t mask; unsigned width; };
Field field(uint32_t bits) {
    unsigned sel = bits >> 5 & 7, reg = bits & 31;
    if (sel < 4) return {reg, sel * 8, 0xffu, 8};
    if (sel < 7) return {reg, (sel - 4) * 8, 0xffffu, 16};
    return {reg, 0, 0xffffffffu, 32};
}
}
void Pru::step(unsigned k) {
    Core &c = core[k];
    if (c.pc >= 1024) fault(k, "the program counter left the 4 KiB instruction RAM", 0);
    uint32_t w; std::memcpy(&w, code[k].data() + c.pc * 4, 4);
    uint64_t now = c.next;
    c.was_reset = false;
    unsigned cost = 1;
    uint32_t next_pc = c.pc + 1;
    auto get = [&](uint32_t bits) {
        Field f = field(bits);
        return f.reg == 31 ? 0u : (c.r[f.reg] >> f.shift) & f.mask;   // R31 reads the input pins: none modelled
    };
    auto put = [&](uint32_t bits, uint32_t value) {
        Field f = field(bits);
        if (f.reg == 31) return;                                      // R31 writes raise system events: no INTC here
        c.r[f.reg] = (c.r[f.reg] & ~(f.mask << f.shift)) | ((value & f.mask) << f.shift);
    };
    bool immediate = w >> 24 & 1;
    uint32_t op2 = immediate ? w >> 16 & 0xff : get(w >> 16 & 0xff);
    switch (w >> 29) {
    case 0: {                                   // arithmetic and logic: Rd = Rs1 op op2
        uint64_t a = get(w >> 8 & 0xff), b = op2, result;
        unsigned width = field(w & 0xff).width, op = w >> 25 & 15;
        switch (op) {
        case 0: result = a + b; c.carry = result >> width & 1; break;                     // ADD
        case 1: result = a + b + c.carry; c.carry = result >> width & 1; break;           // ADC
        case 2: result = a - b; c.carry = result >> width & 1; break;                     // SUB (carry: borrow)
        case 3: result = a - b - c.carry; c.carry = result >> width & 1; break;           // SUC
        case 4: result = a << (b & 31); break;                                            // LSL
        case 5: result = a >> (b & 31); break;                                            // LSR
        case 6: result = b - a; c.carry = result >> width & 1; break;                     // RSB
        case 7: result = b - a - c.carry; c.carry = result >> width & 1; break;           // RSC
        case 8: result = a & b; break;
        case 9: result = a | b; break;
        case 10: result = a ^ b; break;
        case 11: result = ~a; break;
        case 12: result = a < b ? a : b; break;                                           // MIN
        case 13: result = a > b ? a : b; break;                                           // MAX
        case 14: result = a & ~(uint64_t(1) << (b & 31)); break;                          // CLR
        default: result = a | (uint64_t(1) << (b & 31)); break;                           // SET
        }
        put(w & 0xff, uint32_t(result));
        break;
    }
    case 1: {
        unsigned op = w >> 25 & 15;
        uint32_t target = immediate ? w >> 8 & 0xffff : op2;
        if (op == 0) next_pc = target & 0xffff;                                            // JMP
        else if (op == 1) { put(w & 0xff, c.pc + 1); next_pc = target & 0xffff; }          // JAL
        else if (op == 2) put(w & 0xff, w >> 8 & 0xffff);                                  // LDI
        else if (op == 3) {                                                                // LMBD
            uint32_t a = get(w >> 8 & 0xff), found = 32;
            for (int bit = int(field(w >> 8 & 0xff).width) - 1; bit >= 0; bit--) if ((a >> bit & 1) == (op2 & 1)) { found = uint32_t(bit); break; }
            put(w & 0xff, found);
        }
        else if (op == 5) { c.enabled = false; c.halts++; next_pc = c.pc; }                // HALT: stays on it
        else fault(k, "SCAN, SLP and the later cores' instructions are not modelled", w);
        break;
    }
    case 2: case 3: {                           // QBxx: bit 29 op2 > Rs1, bit 28 equal, bit 27 op2 < Rs1
        uint32_t a = get(w >> 8 & 0xff), b = op2;
        unsigned condition = w >> 27 & 7;
        if (!condition) fault(k, "unknown instruction", w);
        if ((condition & 4 && b > a) || (condition & 2 && b == a) || (condition & 1 && b < a)) {
            int32_t offset = int32_t((w >> 25 & 3) << 8 | (w & 0xff));
            if (offset & 0x200) offset -= 0x400;
            next_pc = uint32_t(int32_t(c.pc) + offset) & 0xffff;
        }
        break;
    }
    case 6: {                                   // QBBC, QBBS: a bit of Rs1 clear or set
        unsigned kind = w >> 27 & 3;
        if (kind != 1 && kind != 2) fault(k, "unknown instruction", w);
        bool set = get(w >> 8 & 0xff) >> (op2 & 31) & 1;
        if (set == (kind == 2)) {
            int32_t offset = int32_t((w >> 25 & 3) << 8 | (w & 0xff));
            if (offset & 0x200) offset -= 0x400;
            next_pc = uint32_t(int32_t(c.pc) + offset) & 0xffff;
        }
        break;
    }
    case 4: case 7: {                           // LBCO, SBCO, LBBO, SBBO: bytes between memory and the registers,
        bool load = w >> 28 & 1;                // at a constants table entry or at Rb, plus the offset
        unsigned length = (w >> 25 & 7) << 4 | (w >> 13 & 7) << 1 | (w >> 7 & 1);
        length = length < 124 ? length + 1 : c.r[0] >> ((length - 124) * 8) & 0xff;      // 124-127: R0.b0-b3
        unsigned first = (w & 31) * 4 + (w >> 5 & 3);
        if (first + length > 128) fault(k, "a burst past R31", w);
        uint32_t address = ((w >> 29) == 4 ? constant(k, w >> 8 & 31) : c.r[w >> 8 & 31]) + op2;
        cost += latency(address) + (length ? (length - 1) / 4 : 0);
        auto *bytes = reinterpret_cast<uint8_t *>(c.r.data());
        for (unsigned done = 0; done < length;) {
            uint32_t at = address + done;
            unsigned size = length - done >= 4 && !(at & 3) ? 4 : length - done >= 2 && !(at & 1) ? 2 : 1;
            if (load) { uint32_t value = local_read(k, at, size, now); std::memcpy(bytes + first + done, &value, size); }
            else { uint32_t value = 0; std::memcpy(&value, bytes + first + done, size); local_write(k, at, value, size, now); }
            done += size;
        }
        break;
    }
    default: fault(k, "unknown instruction", w);
    }
    c.executed++;
    if (c.was_reset) next_pc = c.pc;       // it reset itself through its own CONTROL
    if (c.counting) {
        if (c.cycle_count >= UINT32_MAX - cost) { c.cycle_count = UINT32_MAX; c.counting = false; }
        else c.cycle_count += cost;
    }
    if (c.single_step) c.enabled = false;
    c.pc = next_pc;
    c.next = now + uint64_t(cost) * CPU_CYCLES;
}
