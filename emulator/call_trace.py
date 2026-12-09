"""Record every call a CPU makes into the compiled core, for replay outside Python (wasm/replay.cpp).

Set SMPLTREK_CALL_TRACE to a file path and each CPU created writes its calls there (one CPU per
process: a second one overwrites the file). The trace holds whatever the calls carried, firmware
and card images included, so keep it under work/.

Format, little-endian: b"C6TR", u32 version, u32 function count, then per function its name
(u8 length, bytes), argument kinds (u8 count, one ASCII letter each: I u32, i i32, Q u64, p pointer)
and result kind (one letter, or "-" for none). Then calls until end of file:
u16 function, per argument a tag (0 scalar u64, 1 machine u32 index, 2 buffer u32 length + bytes,
3 null), the result as u64 (a machine index for c6_create; 0 for pointers), the call's host time as
u64 ns, then u32 count and one CRC-32 per buffer argument of its bytes after the call.
"""
import atexit
import ctypes as C
import os
import struct
import time
import zlib

TRACE_ENV = "SMPLTREK_CALL_TRACE"
VERSION = 1


def _kind(ctype):
    if ctype is None:
        return "-"
    if ctype is C.c_uint32:
        return "I"
    if ctype is C.c_int:
        return "i"
    if ctype is C.c_uint64:
        return "Q"
    return "p"  # c_void_p, c_char_p, POINTER(...)


def _buffer(argument):
    """(ctypes object holding the memory, size) for a pointer argument, or None for null."""
    if argument is None:
        return None
    target = getattr(argument, "_obj", argument)  # byref() keeps its object here
    if isinstance(target, (bytes, bytearray)):
        return target, len(target)
    if isinstance(target, C._SimpleCData) or isinstance(target, (C.Array, C.Structure)):
        return target, C.sizeof(target)
    raise TypeError(f"call trace cannot record a {type(argument).__name__} pointer argument")


def _bytes(target, size):
    if isinstance(target, (bytes, bytearray)):
        return bytes(target)
    return C.string_at(C.addressof(target), size)


class CallRecorder:
    """Stands in for the CDLL: attribute c6_<name> is the recorded function."""

    def __init__(self, library, signatures, path):
        self._library, self._file = library, open(path, "wb")
        self._ids, self._machines = {}, {}
        atexit.register(self._file.flush)
        self._file.write(b"C6TR" + struct.pack("<II", VERSION, len(signatures)))
        for index, (name, (result, args)) in enumerate(signatures.items()):
            encoded = ("c6_" + name).encode()
            kinds = "".join(map(_kind, args)).encode()
            self._file.write(struct.pack("<B", len(encoded)) + encoded + struct.pack("<B", len(kinds)) + kinds
                             + _kind(result).encode())
            self._ids[name] = index, args
            setattr(self, "c6_" + name, self._wrap(name, getattr(library, "c6_" + name)))

    def __getattr__(self, name):  # functions outside the signature table are not recorded
        return getattr(self._library, name)

    def _wrap(self, name, function):
        index, kinds = self._ids[name]

        def recorded(*arguments):
            out, buffers = [struct.pack("<H", index)], []
            for position, (argument, ctype) in enumerate(zip(arguments, kinds)):
                if ctype is C.c_void_p and position == 0 and name != "block_install":
                    out.append(struct.pack("<BI", 1, self._machines[argument]))
                elif _kind(ctype) == "p":
                    found = _buffer(argument)
                    if found is None:
                        out.append(b"\x03")
                    else:
                        buffers.append(found)
                        out.append(struct.pack("<BI", 2, found[1]) + _bytes(*found))
                else:
                    out.append(struct.pack("<BQ", 0, int(argument) & (1 << 64) - 1))
            start = time.perf_counter_ns()
            result = function(*arguments)
            elapsed = time.perf_counter_ns() - start
            if name == "create":
                value = self._machines.setdefault(result, len(self._machines))
            elif function.restype in (C.c_void_p, C.c_char_p) or result is None:
                value = 0
            else:
                value = int(result) & (1 << 64) - 1
            out.append(struct.pack("<QQI", value, elapsed, len(buffers)))
            out.extend(struct.pack("<I", zlib.crc32(_bytes(*found))) for found in buffers)
            self._file.write(b"".join(out))
            if name == "destroy":
                self._file.flush()
            return result
        return recorded

    def close(self):
        self._file.close()


def recorder(library, signatures):
    path = os.environ.get(TRACE_ENV)
    return CallRecorder(library, signatures, path) if path else library
