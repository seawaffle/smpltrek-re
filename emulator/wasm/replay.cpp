// Replay a call trace (call_trace.py) against the core and time it: the same source builds natively
// and with Emscripten, so the two times compare the host, not the program.
//
// Usage: replay TRACE [repeats]
// Prints the time inside c6_run and c6_usb_run (guest execution), the time in every other call, and
// how many results and output buffers differ from the recording (0 when the replay is exact).
#include "core.h"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

struct Pointer {
    void *value;
    template <class T> operator T *() const { return static_cast<T *>(value); }
};

struct Arg {
    uint64_t scalar = 0;
    void *address = nullptr;
    Pointer pointer() const { return {address}; }
};

void *last_pointer;
template <class T> uint64_t pointer_result(T *value) { last_pointer = (void *)value; return 0; }

#include "dispatch.inc"

uint32_t crc32(const uint8_t *data, size_t size) {
    static uint32_t table[256];
    if (!table[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xedb88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
    uint32_t c = 0xffffffffu;
    for (size_t i = 0; i < size; i++) c = table[(c ^ data[i]) & 0xff] ^ (c >> 8);
    return c ^ 0xffffffffu;
}

struct Reader {
    const uint8_t *at, *end;
    template <class T> T take() {
        if (size_t(end - at) < sizeof(T)) throw std::runtime_error("trace ends inside a call");
        T value;
        std::memcpy(&value, at, sizeof(T));
        at += sizeof(T);
        return value;
    }
    const uint8_t *bytes(size_t size) {
        if (size_t(end - at) < size) throw std::runtime_error("trace ends inside a buffer");
        const uint8_t *start = at;
        at += size;
        return start;
    }
};

struct Function {
    std::string name, kinds;
    uint64_t calls = 0, result_differs = 0, buffer_differs = 0;
    double seconds = 0, recorded_seconds = 0;
};

}  // namespace

int main(int argc, char **argv) {
    if (argc < 2) { std::fprintf(stderr, "usage: replay TRACE [repeats]\n"); return 2; }
    int repeats = argc > 2 ? std::atoi(argv[2]) : 1;
    FILE *file = std::fopen(argv[1], "rb");
    if (!file) { std::perror(argv[1]); return 1; }
    std::vector<uint8_t> trace;
    for (uint8_t chunk[1 << 16]; size_t n = std::fread(chunk, 1, sizeof chunk, file);) trace.insert(trace.end(), chunk, chunk + n);
    std::fclose(file);

    try {
        Reader header{trace.data(), trace.data() + trace.size()};
        if (std::memcmp(header.bytes(4), "C6TR", 4) || header.take<uint32_t>() != 1) throw std::runtime_error("not a version 1 call trace");
        std::vector<Function> functions(header.take<uint32_t>());
        if (functions.size() != sizeof NAMES / sizeof *NAMES) throw std::runtime_error("dispatch.inc is for another function table");
        for (size_t i = 0; i < functions.size(); i++) {
            auto &f = functions[i];
            uint8_t length = header.take<uint8_t>();
            f.name.assign((const char *)header.bytes(length), length);
            length = header.take<uint8_t>();
            f.kinds.assign((const char *)header.bytes(length), length);
            (void)header.take<char>();
            if (f.name != NAMES[i]) throw std::runtime_error("dispatch.inc is for another function table: " + f.name);
        }
        const uint8_t *calls = header.at;

        for (int repeat = 0; repeat < repeats; repeat++) {
            for (auto &f : functions) f.calls = f.result_differs = f.buffer_differs = 0, f.seconds = f.recorded_seconds = 0;
            std::vector<void *> machines;
            std::vector<std::vector<uint64_t>> storage(16);
            Reader r{calls, trace.data() + trace.size()};
            uint64_t total_calls = 0;
            while (r.at < r.end) {
                unsigned id = r.take<uint16_t>();
                if (id >= functions.size()) throw std::runtime_error("bad function id in trace");
                Function &f = functions[id];
                Arg args[16];
                size_t used = 0, sizes[16];
                int buffer_args[16], buffers = 0;
                for (size_t i = 0; i < f.kinds.size(); i++) {
                    switch (r.take<uint8_t>()) {
                    case 0: args[i].scalar = r.take<uint64_t>(); break;
                    case 1: args[i].address = machines.at(r.take<uint32_t>()); break;
                    case 2: {
                        uint32_t size = r.take<uint32_t>();
                        auto &space = storage[used];
                        space.assign(size / 8 + 1, 0);  // 8-byte aligned and writable
                        std::memcpy(space.data(), r.bytes(size), size);
                        args[i].address = space.data();
                        sizes[i] = size, buffer_args[buffers++] = int(i), used++;
                        break;
                    }
                    case 3: args[i].address = nullptr; break;
                    default: throw std::runtime_error("bad argument tag in trace");
                    }
                }
                auto start = std::chrono::steady_clock::now();
                uint64_t result = dispatch(id, args);
                f.seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
                uint64_t recorded = r.take<uint64_t>();
                f.recorded_seconds += r.take<uint64_t>() * 1e-9;
                if (f.name == "c6_create") {
                    if (recorded != machines.size()) throw std::runtime_error("machines created out of order");
                    machines.push_back(last_pointer);
                } else if (result != recorded && f.kinds.size() && f.name != "c6_error") {
                    f.result_differs++;
                }
                if (r.take<uint32_t>() != uint32_t(buffers)) throw std::runtime_error("buffer count differs");
                for (int b = 0; b < buffers; b++) {
                    int i = buffer_args[b];
                    if (crc32((const uint8_t *)args[i].address, sizes[i]) != r.take<uint32_t>()) f.buffer_differs++;
                }
                if (f.name == "c6_destroy")
                    for (auto &machine : machines)
                        if (machine == args[0].address) machine = nullptr;
                f.calls++, total_calls++;
            }
            double run = 0, other = 0, recorded_run = 0, recorded_other = 0;
            uint64_t differs = 0;
            for (auto &f : functions) {
                bool executes = f.name == "c6_run" || f.name == "c6_usb_run";
                (executes ? run : other) += f.seconds;
                (executes ? recorded_run : recorded_other) += f.recorded_seconds;
                if (f.result_differs || f.buffer_differs) {
                    std::printf("  %s: %llu calls, %llu results and %llu buffers differ\n", f.name.c_str(), (unsigned long long)f.calls,
                                (unsigned long long)f.result_differs, (unsigned long long)f.buffer_differs);
                    differs += f.result_differs + f.buffer_differs;
                }
            }
            std::printf("{\"repeat\": %d, \"calls\": %llu, \"run_seconds\": %.4f, \"other_seconds\": %.4f, "
                        "\"recorded_run_seconds\": %.4f, \"recorded_other_seconds\": %.4f, \"differences\": %llu}\n",
                        repeat, (unsigned long long)total_calls, run, other, recorded_run, recorded_other, (unsigned long long)differs);
            std::fflush(stdout);
            for (void *machine : machines) if (machine) c6_destroy(machine);
        }
    } catch (const std::exception &error) {
        std::fprintf(stderr, "replay: %s\n", error.what());
        return 1;
    }
    return 0;
}
