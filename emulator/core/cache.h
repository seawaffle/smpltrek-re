#ifndef SMPLTREK_EMULATOR_CACHE_H
#define SMPLTREK_EMULATOR_CACHE_H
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
// modes, L1P, the write buffer's merging, and a DMA or host write to a line the cache holds (the cache would then
// hold stale data on the chip; here the line just stays valid).
class CacheModel {
public:
    struct Row { uint64_t loads = 0, stores = 0, l1d_load_misses = 0, l1d_store_misses = 0, l2_load_misses = 0,
                          l2_store_misses = 0, l2_writebacks = 0, uncached = 0; };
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
    Level l1d{2, 6}, l2{4, 7};
    std::unordered_map<uint64_t, Row> rows; // by fetch packet address, and in the upper half the interrupt it ran in
    bool l2_ram = false; // part of L2 is RAM: 0x00800000 and 0x11800000 are then cached by L1D alone
    void level2(Row &row, uint32_t address, bool store) {
        if (auto *line = l2.find(address)) { line->dirty |= store; return; }
        ++(store ? row.l2_store_misses : row.l2_load_misses);
        if (l2.sets && l2.allocate(address, store).dirty) row.l2_writebacks++;
    }
    void line(Row &row, uint32_t at, bool store) {
        bool internal = l2_ram && ((at >= 0x00800000u && at < 0x00840000u) || (at >= 0x11800000u && at < 0x11840000u));
        if (!internal && !cacheable[at >> 24]) { row.uncached++; return; }
        if (auto *held = l1d.find(at)) { held->dirty |= store; return; }
        ++(store ? row.l1d_store_misses : row.l1d_load_misses);
        if (!internal) level2(row, at, store);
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
    std::vector<bool> cacheable = std::vector<bool>(256); // by MAR index, address >> 24
    static uint32_t l1d_bytes(uint32_t mode) { return mode == 0 ? 0 : mode >= 4 ? 32768 : 2048u << mode; }
    static uint32_t l2_bytes(uint32_t mode) { return mode == 0 ? 0 : mode >= 4 ? 262144 : 16384u << mode; }
    // A mode change invalidates the cache (SPRUFK5A 3.3.4, 4.3.4).
    void l1d_mode(uint32_t mode) { l1d.resize(l1d_bytes(mode)); }
    void l2_mode(uint32_t mode) { l2.resize(l2_bytes(mode)); l2_ram = l2_bytes(mode) < 262144; }
    void clear() { rows.clear(); lost_lines = lost_bytes = 0; lost.clear(); }
    // `interrupt` is the CPU interrupt the access ran in (the outermost, if they nest), 0 outside any.
    void access(uint32_t pc, uint32_t interrupt, uint32_t address, uint32_t size, bool store) {
        Row &row = rows[uint64_t(interrupt) << 32 | pc];
        ++(store ? row.stores : row.loads);
        uint32_t last = (address + size - 1) & ~63u;
        for (uint32_t at = address & ~63u;; at += 64) { line(row, at, store); if (at == last) break; }
    }
    // Block and global coherence operations. `keep` is a writeback that leaves the lines valid; `writes_back` is
    // false for a plain invalidate, which drops what a written line held. An operation on L2 acts on L1D as well
    // (SPRUFK5A Tables 3-4, 3-5, 4-5, 4-6). Written-back data counts nowhere: no instruction caused it.
    void coherence(bool level2_too, uint32_t begin, uint64_t end, bool keep, bool writes_back) {
        auto drop = [&](uint32_t at, uint32_t bytes) {
            lost_lines++; lost_bytes += bytes;
            if (lost.size() < 256) lost.push_back(at);
        };
        l1d.invalidate(begin, end, keep, [&](uint32_t at) {
            // Written back, an L1D line lands in L2 and makes that line dirty if L2 holds it; else it goes outside.
            if (writes_back) { if (auto *line = l2.find(at)) line->dirty = true; }
            else drop(at, 64);
        });
        if (level2_too) l2.invalidate(begin, end, keep, [&](uint32_t at) { if (!writes_back) drop(at, 128); });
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
};
#endif
