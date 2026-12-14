#ifndef SMPLTREK_EMULATOR_CACHE_H
#define SMPLTREK_EMULATOR_CACHE_H
#include <algorithm>
#include <array>
#include <cstdint>
#include <unordered_map>
#include <vector>

// The C674x megamodule's data caches as an observer (SPRUFK5A chapters 3 and 4): it counts hits and misses for the
// CPU's own loads and stores and changes nothing the guest can see. Memory stays coherent and no cycle is charged.
//
//   L1D  two ways, 64-byte lines, read-allocate only: a write miss goes to L2 and allocates nothing (3.3.2, 3.5.3)
//   L2   four ways, 128-byte lines, allocates on a read or a write miss (4.3.2)
//   both replace the least recently used line of the set
//
// The sizes are the guest's own L1DCFG and L2CFG modes and the cacheable regions its MAR bits. Not modelled: freeze
// modes, the write buffer's merging, and a DMA or host write to a line the cache holds (the cache would then
// hold stale data on the chip; here the line just stays valid).
//
// The write buffer, an estimate: a store that misses L1D and hits L2 (or L2 RAM) takes an entry, the entries drain
// one every `buffer_drain` cycles, and a store that finds all `buffer_depth` entries taken waits for the oldest. The
// wait is counted in `write_buffer_stalls`; the CPU here is not held, so the buffer keeps its own clock (the CPU's
// cycles plus the waits so far). Depth 7 and 6 cycles fit Enaga's unit session 22 (a store a line in bursts of 16,
// 256 and 1,024: 2.2, 4.5 and 4.6 cycles a store above the loop's own) and give 5.0 a word store in a long run
// against session 21's 5.3. L2 store misses keep their own cost and take no entry. On Enaga's CAPACITY workload the
// waits come to 2.2 to 2.8 a store and the estimate falls further below the unit than with a flat 5.3 a store
// (unit session 22 against this model, 2026-12-07), so cache_report charges them only in BUFFER_COSTS.
//
// L1D's banks (3.3.6.1, 3.5.1): eight of 32 bits, picked by address bits 4-2, one access each a cycle. Two accesses
// of one execute packet that need the same bank cost the chip a cycle, counted in `bank_conflicts` (on the second
// access) except where the manual says there is none: two reads or two writes of the same word, a store that misses
// L1D, and a non-aligned access. Charged one cycle each, they bring 14 more of the 89 figures of Enaga's BENCH to
// within 4 cycles or 0.3% of the unit (session 26, 2026-12-10), most of them exactly.
//
// L1P, the program cache (SPRUFK5A chapter 2): direct-mapped, 32-byte lines (a fetch packet each), its size the
// guest's L1PCFG mode. Each packet the CPU issues outside a loop buffer reads the lines it spans; a line L1P lacks
// is read from L2, which allocates it as it would a data read (so code and data share L2 here as on the chip).
// `l1p_misses` counts them all, and `l1p_l2_misses` those L2 lacked too. `l1p_branch_misses` and
// `l1p_l2_branch_misses` count the misses of each a sequential fetch-ahead would not have covered: on neither the line after the one fetched before nor the line
// after the last one missed. Enaga's unit sessions 23 and 24 (2026-12-07): code that misses L1P on every line costs
// nothing as long as the misses run in sequence (`code_large`, 48 KiB straight; `branch_packed`, 64 small functions
// one after another, each called cold from a loop elsewhere: 256 misses and 64 calls a run, nothing measurable).
// Calls into 64 functions 1 KiB apart that conflict in L1P cost about 23 cycles each (`branch_spread`: 11,900
// cycles a run, 2,048 misses, 512 of them branch misses here). So the cost is about 23 a branch miss, and a miss
// in sequence costs about nothing.
// That code issued one instruction a cycle. SPRUFK5A 2.7.2: a miss in sequence is hidden only by the cycles the
// packets before it take to dispatch, and Table 2-13 (L2 cache) comes to 6 cycles a fetch packet less the execute
// packets in it: none at one instruction a packet, 5 for a fetch packet that is one execute packet.
// `l1p_sequence_stalls` counts that for each miss on the line after the one fetched before: 6 less the cycles since
// that line was first issued, if any are left. From the manual; not timed on a unit.
class CacheModel {
public:
    struct Row { uint64_t loads = 0, stores = 0, l1d_load_misses = 0, l1d_store_misses = 0, l2_load_misses = 0,
                          l2_store_misses = 0, l2_writebacks = 0, uncached = 0, write_buffer_stalls = 0,
                          l1p_misses = 0, l1p_branch_misses = 0, l1p_l2_misses = 0, l1p_l2_branch_misses = 0, bank_conflicts = 0,
                          l1p_sequence_stalls = 0, block_op_words = 0, block_op_writebacks = 0; };
private:
    struct Level {
        unsigned ways, shift; uint32_t sets = 0;
        Level(unsigned ways, unsigned shift) : ways(ways), shift(shift) {}
        struct Line { uint32_t tag = 0; bool dirty = false; uint64_t used = 0; }; // tag: line number + 1, 0 if invalid
        std::vector<Line> lines;
        uint64_t clock = 0;
        void resize(uint32_t bytes) { sets = bytes >> shift; sets /= ways; lines.assign(size_t(sets) * ways, Line{}); }
        Line *find(uint32_t address) {
            if (!sets) return nullptr;
            uint32_t number = address >> shift; Line *set = &lines[size_t(number % sets) * ways];
            for (unsigned way = 0; way < ways; way++) if (set[way].tag == number + 1) { set[way].used = ++clock; return &set[way]; }
            return nullptr;
        }
        // Takes the set's least recently used line for this address. Returns the line it replaced.
        Line allocate(uint32_t address, bool dirty) {
            uint32_t number = address >> shift; Line *set = &lines[size_t(number % sets) * ways], *victim = set;
            for (unsigned way = 1; way < ways; way++) if (set[way].used < victim->used) victim = &set[way];
            Line old = *victim; *victim = {number + 1, dirty, ++clock};
            return old;
        }
        template <typename Dirty> void invalidate(uint32_t begin, uint64_t end, bool keep, Dirty &&dirty) {
            for (auto &line : lines) {
                if (!line.tag) continue;
                uint64_t at = uint64_t(line.tag - 1) << shift;
                if (at + (1u << shift) <= begin || at >= end) continue;
                if (line.dirty) dirty(uint32_t(at));
                line.dirty = false; if (!keep) line.tag = 0;
            }
        }
    };
    Level l1d{2, 6}, l2{4, 7}, l1p{1, 5};
    uint32_t fetched = UINT32_MAX, missed = UINT32_MAX; // line numbers: the last program line read, the last missed
    uint64_t fetched_at = 0; // the cycle `fetched` was first issued in
    std::unordered_map<uint64_t, Row> rows; // by fetch packet address, and in the upper half the interrupt it ran in
    bool l2_ram = false; // part of L2 is RAM: 0x00800000 and 0x11800000 are then cached by L1D alone
    void level2(Row &row, uint32_t address, bool store) {
        if (auto *line = l2.find(address)) { line->dirty |= store; return; }
        ++(store ? row.l2_store_misses : row.l2_load_misses);
        if (l2.sets && l2.allocate(address, store).dirty) row.l2_writebacks++;
    }
    std::array<uint64_t, 32> buffer{}; // when each entry has drained, oldest first from buffer_head
    unsigned buffer_head = 0, buffer_used = 0;
    uint64_t buffer_waited = 0;
    void buffered(Row &row, uint64_t now) {
        uint64_t t = now + buffer_waited;
        while (buffer_used && buffer[buffer_head] <= t) { buffer_head = (buffer_head + 1) % buffer.size(); buffer_used--; }
        if (buffer_used >= buffer_depth) {
            uint64_t wait = buffer[buffer_head] - t;
            row.write_buffer_stalls += wait; buffer_waited += wait; t += wait;
            buffer_head = (buffer_head + 1) % buffer.size(); buffer_used--;
        }
        uint64_t start = buffer_used ? std::max(t, buffer[(buffer_head + buffer_used - 1) % buffer.size()]) : t;
        buffer[(buffer_head + buffer_used) % buffer.size()] = start + buffer_drain;
        buffer_used++;
    }
    void drain(Row &row, uint64_t now) { // a load that misses L1D waits until the buffer is empty
        if (!buffer_read_waits || !buffer_used) return;
        uint64_t t = now + buffer_waited, last = buffer[(buffer_head + buffer_used - 1) % buffer.size()];
        if (last > t) { row.write_buffer_stalls += last - t; buffer_waited += last - t; }
        buffer_used = 0;
    }
    // The packet's earlier access, if it used L1D's banks: both accesses of a packet carry the same `now`.
    uint64_t bank_time = UINT64_MAX; uint32_t bank_address = 0, bank_size = 0, banks = 0; bool bank_store = false;
    void bank(Row &row, uint32_t address, uint32_t size, bool store, uint64_t now) {
        if (address % size || !cacheable[address >> 24] || (store && !l1d.find(address))) return;
        const uint32_t used = (size == 8 ? 3u : 1u) << (address >> 2 & 7), wide = std::max(size, bank_size) == 8 ? 3 : 2;
        if (now == bank_time && used & banks && !(store == bank_store && address >> wide == bank_address >> wide)) row.bank_conflicts++;
        bank_time = now; bank_address = address; bank_size = size; banks = used; bank_store = store;
    }
    void line(Row &row, uint32_t at, bool store, uint64_t now) {
        bool internal = l2_ram && ((at >= 0x00800000u && at < 0x00840000u) || (at >= 0x11800000u && at < 0x11840000u));
        if (!internal && !cacheable[at >> 24]) { row.uncached++; return; }
        if (auto *held = l1d.find(at)) { held->dirty |= store; return; }
        ++(store ? row.l1d_store_misses : row.l1d_load_misses);
        if (!store) drain(row, now);
        uint64_t l2_store_misses = row.l2_store_misses;
        if (!internal) level2(row, at, store);
        if (store && row.l2_store_misses == l2_store_misses) buffered(row, now);
        if (store || !l1d.sets) return;
        // The line replaced in L1D goes back to L2 if it was written (a victim writeback, SPRUFK5A 3.5.2).
        auto old = l1d.allocate(at, false);
        if (old.tag && old.dirty) {
            uint32_t victim = (old.tag - 1) << 6;
            if (cacheable[victim >> 24]) level2(row, victim, true);
        }
    }
public:
    bool enabled = false;
    unsigned buffer_depth = 7, buffer_drain = 6; // at most 32 entries
    bool buffer_read_waits = false;
    std::vector<bool> cacheable = std::vector<bool>(256); // by MAR index, address >> 24
    static uint32_t l1d_bytes(uint32_t mode) { return mode == 0 ? 0 : mode >= 4 ? 32768 : 2048u << mode; }
    static uint32_t l2_bytes(uint32_t mode) { return mode == 0 ? 0 : mode >= 4 ? 262144 : 16384u << mode; }
    // The CPU's cycle count started again from 0 (a harness reset): what was timed against the old count is dropped.
    void clock_restarted() { buffer_used = 0; buffer_waited = 0; bank_time = UINT64_MAX; }
    // A mode change invalidates the cache (SPRUFK5A 3.3.4, 4.3.4).
    void l1d_mode(uint32_t mode) { l1d.resize(l1d_bytes(mode)); }
    void l2_mode(uint32_t mode) { l2.resize(l2_bytes(mode)); l2_ram = l2_bytes(mode) < 262144; }
    void l1p_mode(uint32_t mode) { l1p.resize(l1d_bytes(mode)); } // L1P's sizes are L1D's (SPRUFK5A 2.4)
    void clear() { fetched = missed = UINT32_MAX; bank_time = UINT64_MAX; rows.clear(); lost_lines = lost_bytes = 0; lost.clear(); buffer_used = 0; buffer_waited = 0; }
    // `interrupt` is the CPU interrupt the access ran in (the outermost, if they nest), 0 outside any.
    // `now`: the CPU's cycle count, for the write buffer.
    void access(uint32_t pc, uint32_t interrupt, uint32_t address, uint32_t size, bool store, uint64_t now = 0) {
        Row &row = rows[uint64_t(interrupt) << 32 | pc];
        ++(store ? row.stores : row.loads);
        bank(row, address, size, store, now);
        uint32_t last = (address + size - 1) & ~63u;
        for (uint32_t at = address & ~63u;; at += 64) { line(row, at, store, now); if (at == last) break; }
    }
    // The CPU issues the packet at [pc, next): reads the program lines it spans.
    void fetch(uint32_t pc, uint32_t next, uint32_t interrupt, uint64_t now = 0) {
        uint32_t first = pc >> 5, last = next > pc ? (next - 1) >> 5 : first;
        for (uint32_t number = first;; number++) {
            if (number != fetched) {
                bool sequential = number == fetched + 1 || number == missed + 1;
                uint64_t hidden = number == fetched + 1 ? now - fetched_at : 6;
                fetched = number; fetched_at = now;
                uint32_t at = number << 5;
                bool internal = l2_ram && ((at >= 0x00800000u && at < 0x00840000u) || (at >= 0x11800000u && at < 0x11840000u));
                if ((internal || cacheable[at >> 24]) && l1p.sets && !l1p.find(at)) {
                    Row &row = rows[uint64_t(interrupt) << 32 | pc];
                    row.l1p_misses++;
                    if (!sequential) row.l1p_branch_misses++;
                    else if (hidden < 6) row.l1p_sequence_stalls += 6 - hidden;
                    if (!internal && !l2.find(at)) {
                        row.l1p_l2_misses++;
                        if (!sequential) row.l1p_l2_branch_misses++;
                        if (l2.sets && l2.allocate(at, false).dirty) row.l2_writebacks++;
                    }
                    l1p.allocate(at, false); missed = number;
                }
            }
            if (number == last) break;
        }
    }
    // An L1P invalidate, or the L1P part of an L2 invalidate.
    void invalidate_program(uint32_t begin, uint64_t end) { l1p.invalidate(begin, end, false, [](uint32_t) {}); fetched = missed = UINT32_MAX; }
    // Block and global coherence operations. `keep` is a writeback that leaves the lines valid; `writes_back` is
    // false for a plain invalidate, which drops what a written line held. An operation on L2 acts on L1D as well
    // (SPRUFK5A Tables 3-4, 3-5, 4-5, 4-6). Returns the 128-byte blocks an operation on L2 wrote back to memory.
    uint32_t coherence(bool level2_too, uint32_t begin, uint64_t end, bool keep, bool writes_back) {
        auto drop = [&](uint32_t at, uint32_t bytes) {
            lost_lines++; lost_bytes += bytes;
            if (lost.size() < 256) lost.push_back(at);
        };
        std::vector<uint32_t> written;
        l1d.invalidate(begin, end, keep, [&](uint32_t at) {
            // Written back, an L1D line lands in L2 and makes that line dirty if L2 holds it; else it goes outside.
            if (writes_back) { if (auto *line = l2.find(at)) line->dirty = true; written.push_back(at >> 7); }
            else drop(at, 64);
        });
        if (!level2_too) return 0;
        l2.invalidate(begin, end, keep, [&](uint32_t at) { if (writes_back) written.push_back(at >> 7); else drop(at, 128); });
        std::sort(written.begin(), written.end());
        return uint32_t(std::unique(written.begin(), written.end()) - written.begin());
    }
    // A block operation on L2 takes the chip time the emulator does not charge: `block_op_words` are the words of
    // its range, `block_op_writebacks` the 128-byte blocks it wrote back. Enaga's dmacost on a unit (sessions 28 and
    // 29): an invalidate of 128 KiB or 1 MiB takes 214 cycles a KiB whatever the cache holds, a writeback of
    // written data 1,449.
    void block_op(uint32_t pc, uint32_t interrupt, uint32_t words, uint32_t writebacks) {
        Row &row = rows[uint64_t(interrupt) << 32 | pc];
        row.block_op_words += words; row.block_op_writebacks += writebacks;
    }
    // Written lines dropped by an invalidate with no writeback: on the chip their data is gone and memory holds
    // what it held before (the emulator's memory is coherent, so the guest here still reads what it wrote).
    uint64_t lost_lines = 0, lost_bytes = 0;
    std::vector<uint32_t> lost; // the first 256 line addresses
    const std::unordered_map<uint64_t, Row> &result() const { return rows; }
    // Lines holding written data that has not reached memory, within [begin, end): (address, level 1 or 2).
    std::vector<std::pair<uint32_t, unsigned>> dirty(uint32_t begin, uint64_t end) const {
        std::vector<std::pair<uint32_t, unsigned>> found;
        for (unsigned level = 1; level <= 2; level++) {
            const Level &cache = level == 1 ? l1d : l2;
            for (const auto &line : cache.lines) {
                uint64_t at = uint64_t(line.tag - 1) << cache.shift;
                if (line.tag && line.dirty && at + (1u << cache.shift) > begin && at < end) found.push_back({uint32_t(at), level});
            }
        }
        return found;
    }
    uint32_t l1d_size() const { return l1d.sets * 2 * 64; }
    uint32_t l2_size() const { return l2.sets * 4 * 128; }
    uint32_t l1p_size() const { return l1p.sets * 32; }
};
#endif
