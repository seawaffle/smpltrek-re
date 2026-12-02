/* palette-swap.js -- rewrap a Sonicware system firmware update for another device of the family.
 *
 * A port of tools/palette_swap.py (which stays the reference). It changes ONLY three header words:
 *
 *   1. the "family" word of the cmtd container header (file offset 0x10), and
 *   2. both integrity fields (the outer cmtd CRC and the inner mmtd CRC), recomputed with the TARGET
 *      device's CRC-32 seeds.
 *
 * No code, data, section, entry point or version number is modified. Nothing here touches the network:
 * the file is read, checked and rewritten in memory.
 *
 * Plain script, no dependencies: loaded by index.html with a <script> tag (it sets window.PaletteSwap) and by
 * Node with require() for tools/test_palette_swap_web.py, which checks it byte for byte against the Python tool.
 */
(function (root) {
  'use strict';

  // family: the cmtd header word at 0x10. seeds: zlib-convention CRC-32 seeds per image type; an image's
  // stored field equals crc32(image with its own +8..+11 zeroed, seed) (docs/12-update-container.md).
  // sdName: the file name the device looks for on the SD card. bootKey: held with power to enter BOOT MODE.
  const DEVICES = {
    smpltrek: {
      label: 'Sonicware SmplTrek', short: 'SmplTrek', family: 5,
      seeds: { cmtd: 0x6D2DCD30, mmtd: 0x1FC67D2F }, sdName: 'SmplTrek.bin', bootKey: 'HOME',
      proof: 'A Lofi-12 XT file rewrapped this way was accepted up to the confirmation screen on one ' +
             'SmplTrek (BOOT 1.0.17) and then cancelled. A file straight from this tool has not been installed.',
    },
    lofi12: {
      label: 'Sonicware Lofi-12 XT', short: 'Lofi-12 XT', family: 12,
      seeds: { cmtd: 0x8061B03E, mmtd: 0x2929E2B7 }, sdName: 'Lofi-12 XT.bin', bootKey: 'PAD',
      proof: 'This project has not tried any converted file on a real Lofi-12 XT.',
    },
    cydrums: {
      label: 'Sonicware CyDrums', short: 'CyDrums', family: 8,
      seeds: { cmtd: 0x9763BE13, mmtd: 0x2C577CBB }, sdName: 'CyDrums.bin', bootKey: 'PAD',
      proof: 'This project has not tried any converted file on a real CyDrums.',
    },
  };

  // A product name that every official image of that product contains and the other two products' images do
  // not (all 13 official releases; every Lofi-12 XT and CyDrums image also holds "SmplTrek" once, so a SmplTrek
  // image is one with neither name). Only a sanity check that the payload matches the product the file is
  // sealed as; never used to modify anything.
  const PAYLOAD_NAMES = { lofi12: 'Lofi-12', cydrums: 'CyDrums' };

  /** The request was understood but will not be carried out. */
  class Refused extends Error {}

  const CRC_TABLE = (() => {
    const table = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
      table[n] = c >>> 0;
    }
    return table;
  })();

  /** zlib.crc32(bytes[start:end], seed): the running value is passed in and returned uninverted. */
  function crc32(bytes, start, end, seed) {
    let c = ~seed >>> 0;
    for (let i = start; i < end; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xFF] ^ (c >>> 8);
    return ~c >>> 0;
  }

  function word(data, offset) {
    return (data[offset] | data[offset + 1] << 8 | data[offset + 2] << 16 | data[offset + 3] << 24) >>> 0;
  }

  function putWord(data, offset, value) {
    data[offset] = value & 0xFF; data[offset + 1] = value >>> 8 & 0xFF;
    data[offset + 2] = value >>> 16 & 0xFF; data[offset + 3] = value >>> 24 & 0xFF;
  }

  function hasTag(data, offset, tag) {
    for (let i = 0; i < 4; i++) if (data[offset + i] !== tag.charCodeAt(i)) return false;
    return true;
  }

  /**
   * Validate a modern cmtd container and return its mmtd descriptor. Only system-only files (exactly one
   * descriptor, of type 3 = mmtd) are accepted. Files that bundle a content (pmtd) image are refused:
   * writing another product's content partitions is a different, untested risk.
   */
  function parseSystemUpdate(data) {
    const length = data.length;
    if (length < 24 || !hasTag(data, 0, 'cmtd')) throw new Refused("This is not a Sonicware 'cmtd' update file.");
    if (word(data, 4) !== length) {
      throw new Refused('The size in the header does not match the file (a damaged download, or an older layout this tool does not handle).');
    }
    const count = word(data, 20);
    if (count < 1 || 24 + count * 24 > length) throw new Refused('The file lists an implausible number of images.');
    const descriptors = [];
    let end = 24 + count * 24;
    for (let index = 0; index < count; index++) {
      const at = 24 + 24 * index;
      const kind = word(data, at), offset = word(data, at + 16), size = word(data, at + 20);
      descriptors.push({ kind, version: [word(data, at + 4), word(data, at + 8), word(data, at + 12)], offset, size });
      if (!(offset === end && offset + size <= length)) throw new Refused('The image table in the header is inconsistent.');
      end = offset + size;
    }
    if (end !== length) throw new Refused('The file does not end where its header says.');
    if (count !== 1 || descriptors[0].kind !== 3) {
      if (descriptors.some(d => d.kind === 2)) {
        throw new Refused('This release bundles factory content (sounds and data) with the system. ' +
          'Only system-only updates can be converted: writing another product\'s content to a device has never been tested. ' +
          'Try a different release.');
      }
      throw new Refused('This file has a layout this tool does not handle.');
    }
    const { version, offset, size } = descriptors[0];
    if (size < 36 || !hasTag(data, offset, 'mmtd') || word(data, offset + 4) !== size) {
      throw new Refused('The system image does not match its entry in the header.');
    }
    for (let i = 0; i < 3; i++) {
      if (word(data, offset + 16 + 4 * i) !== version[i]) throw new Refused('The header and the system image disagree about the version.');
    }
    const sections = word(data, offset + 32);
    if (sections < 1 || 36 + 12 * sections > size) throw new Refused('The system image lists an implausible number of sections.');
    // Walk every section header and length (tools/sonicware_integrity.py parse()).
    let pos = 36;
    for (let i = 0; i < sections; i++) {
      if (!(pos + 12 <= size && hasTag(data, offset + pos, 'sect'))) throw new Refused('The system image is malformed (bad section header).');
      pos += 12 + word(data, offset + pos + 8);
      if (pos > size) throw new Refused('The system image is malformed (a section runs past its end).');
    }
    if (pos !== size) throw new Refused('The system image is malformed (its sections do not fill it).');
    return { version, mmtdOffset: offset, mmtdSize: size, entry: word(data, offset + 28), sections };
  }

  /** CRC-32 of an image's declared extent with its own +8..+11 zeroed. */
  function imageCrc(data, offset, size, seed) {
    let crc = crc32(data, offset, offset + 8, seed);
    crc = crc32(new Uint8Array(4), 0, 4, crc);
    return crc32(data, offset + 12, offset + size, crc);
  }

  /** True if both stored CRCs equal the ones computed with these seeds. */
  function matchesProfile(data, info, seeds) {
    return imageCrc(data, 0, data.length, seeds.cmtd) === word(data, 8) &&
      imageCrc(data, info.mmtdOffset, info.mmtdSize, seeds.mmtd) === word(data, info.mmtdOffset + 8);
  }

  /**
   * The device whose family word AND seeds fit this file. The family word alone is not enough: it is 8 for
   * both CyDrums and the ELZ_1 play, which use different seeds.
   */
  function identify(data, info) {
    const family = word(data, 16);
    for (const key of Object.keys(DEVICES)) {
      if (DEVICES[key].family === family && matchesProfile(data, info, DEVICES[key].seeds)) return key;
    }
    throw new Refused('This file does not check out as an unmodified official SmplTrek, Lofi-12 XT or CyDrums system update. ' +
      'It may be a damaged download, a file that was already modified, or an update for a different Sonicware product.');
  }

  function contains(data, start, end, text) {
    const first = text.charCodeAt(0);
    for (let i = data.indexOf(first, start); i >= 0 && i + text.length <= end; i = data.indexOf(first, i + 1)) {
      let k = 1;
      while (k < text.length && data[i + k] === text.charCodeAt(k)) k++;
      if (k === text.length) return true;
    }
    return false;
  }

  /** Guess the product from the names in the system image (heuristic). */
  function sniffPayload(data, info) {
    const start = info.mmtdOffset, end = start + info.mmtdSize;
    const hits = Object.keys(PAYLOAD_NAMES).filter(key => contains(data, start, end, PAYLOAD_NAMES[key]));
    if (hits.length === 1) return hits[0];
    if (hits.length === 0 && contains(data, start, end, 'SmplTrek')) return 'smpltrek';
    return null;
  }

  /** Everything the page needs to know about an input file; throws Refused if it is not a stock system update. */
  function inspect(data) {
    const info = parseSystemUpdate(data);
    const source = identify(data, info);
    const payload = sniffPayload(data, info);
    if (payload !== null && payload !== source) {
      throw new Refused(`This file is sealed as a ${DEVICES[source].short} update, but the app inside it is the ${DEVICES[payload].short}'s. ` +
        'It has probably been converted already. Start again from the official download.');
    }
    return { info, source };
  }

  /** Rewrap `data` for `targetKey`: three header words, nothing else. Returns { bytes, changed }. */
  function convert(data, info, targetKey) {
    const target = DEVICES[targetKey];
    const result = new Uint8Array(data);   // a copy
    putWord(result, 16, target.family);
    // The inner CRC first: the outer one covers it.
    putWord(result, info.mmtdOffset + 8, imageCrc(result, info.mmtdOffset, info.mmtdSize, target.seeds.mmtd));
    putWord(result, 8, imageCrc(result, 0, result.length, target.seeds.cmtd));
    const allowed = offset => (offset >= 8 && offset < 12) || (offset >= 16 && offset < 20) ||
      (offset >= info.mmtdOffset + 8 && offset < info.mmtdOffset + 12);
    const changed = [];
    for (let i = 0; i < data.length; i++) {
      if (data[i] !== result[i]) {
        if (!allowed(i)) throw new Refused('Internal error: a byte outside the header changed. Nothing was produced.');
        changed.push(i);
      }
    }
    if (!matchesProfile(result, info, target.seeds)) throw new Refused('Internal error: the converted file does not verify. Nothing was produced.');
    return { bytes: result, changed };
  }

  // ------------------------------------------------------------------------------------------------------
  // Input: a bare .bin, or the single cmtd .bin inside an official .zip.
  // ------------------------------------------------------------------------------------------------------

  const MAX_UPDATE = 128 * 1024 * 1024;   // no update is near this; bounds what a crafted zip can make us allocate

  /** Inflate one zip member, giving up early (null) if it does not start with 'cmtd'. */
  async function readMember(data, entry) {
    const local = entry.localOffset;
    if (local + 30 > data.length || word(data, local) !== 0x04034B50) throw new Refused('The zip archive is damaged.');
    const start = local + 30 + (data[local + 26] | data[local + 27] << 8) + (data[local + 28] | data[local + 29] << 8);
    if (start + entry.compressedSize > data.length) throw new Refused('The zip archive is damaged.');
    const packed = data.subarray(start, start + entry.compressedSize);
    let out;
    if (entry.method === 0) {
      if (entry.size !== entry.compressedSize) throw new Refused('The zip archive is damaged.');
      if (entry.size < 4 || !hasTag(packed, 0, 'cmtd')) return null;
      out = packed.slice();
    } else if (entry.method === 8) {
      if (typeof DecompressionStream === 'undefined') {
        throw new Refused('This browser cannot unpack zip files. Unzip the download yourself and drop the .bin file from inside it.');
      }
      const reader = new Blob([packed]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
      const early = [];
      let earlyLength = 0, filled = 0;
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (!out) {
            early.push(value); earlyLength += value.length;
            if (earlyLength < 4) continue;
            const head = new Uint8Array(earlyLength);
            let at = 0;
            for (const chunk of early) { head.set(chunk, at); at += chunk.length; }
            if (!hasTag(head, 0, 'cmtd')) { await reader.cancel(); return null; }
            if (entry.size > MAX_UPDATE) { await reader.cancel(); throw new Refused('The file in this zip is too large to be a firmware update.'); }
            if (earlyLength > entry.size) { await reader.cancel(); throw new Refused('The zip archive is damaged.'); }
            out = new Uint8Array(entry.size);
            out.set(head, 0); filled = earlyLength;
          } else {
            if (filled + value.length > entry.size) { await reader.cancel(); throw new Refused('The zip archive is damaged.'); }
            out.set(value, filled); filled += value.length;
          }
        }
      } catch (error) {
        if (error instanceof Refused) throw error;
        throw new Refused('The zip archive is damaged (a file inside it does not unpack).');
      }
      if (!out) return null;
      if (filled !== entry.size) throw new Refused('The zip archive is damaged.');
    } else {
      throw new Refused('This zip uses a compression method this page cannot unpack. Unzip it yourself and drop the .bin file from inside it.');
    }
    if (crc32(out, 0, out.length, 0) !== entry.crc) throw new Refused('The zip archive is damaged (a file inside it fails its checksum).');
    return out;
  }

  async function readZip(data) {
    // End of central directory: the last 'PK\5\6' within the final 64 KiB + 22 bytes.
    let eocd = -1;
    for (let i = data.length - 22; i >= 0 && i >= data.length - 22 - 65535; i--) {
      if (word(data, i) === 0x06054B50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Refused('This is not a readable zip archive.');
    const total = data[eocd + 10] | data[eocd + 11] << 8;
    let at = word(data, eocd + 16);
    if (total === 0xFFFF || at === 0xFFFFFFFF) throw new Refused('This zip archive is in a format this page cannot read. Unzip it yourself and drop the .bin file from inside it.');
    const decoder = new TextDecoder('utf-8');
    let found = null;
    for (let index = 0; index < total; index++) {
      if (at + 46 > data.length || word(data, at) !== 0x02014B50) throw new Refused('The zip archive is damaged.');
      const flags = data[at + 8] | data[at + 9] << 8;
      const nameLength = data[at + 28] | data[at + 29] << 8;
      const entry = {
        method: data[at + 10] | data[at + 11] << 8, crc: word(data, at + 16),
        compressedSize: word(data, at + 20), size: word(data, at + 24), localOffset: word(data, at + 42),
        name: decoder.decode(data.subarray(at + 46, at + 46 + nameLength)),
      };
      at += 46 + nameLength + (data[at + 30] | data[at + 31] << 8) + (data[at + 32] | data[at + 33] << 8);
      if (entry.name.startsWith('__MACOSX/') || !entry.name.toLowerCase().endsWith('.bin')) continue;
      if (flags & 1) throw new Refused('This zip archive is encrypted.');
      const bytes = await readMember(data, entry);
      if (bytes === null) continue;
      if (found !== null) throw new Refused('This zip holds more than one update file. Unzip it and drop the one you want.');
      found = { name: entry.name, bytes };
    }
    if (found === null) throw new Refused("There is no Sonicware update (a .bin starting with 'cmtd') inside this zip.");
    return found;
  }

  /** The update inside a dropped file, decided by content, not by file name. Returns { name, bytes }. */
  async function readFirmware(name, data) {
    if (data.length >= 4 && data[0] === 0x50 && data[1] === 0x4B && data[2] === 3 && data[3] === 4) return readZip(data);
    return { name, bytes: data };
  }

  const api = { DEVICES, Refused, crc32, word, parseSystemUpdate, imageCrc, matchesProfile, identify, sniffPayload,
                inspect, convert, readFirmware };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PaletteSwap = api;
})(typeof self !== 'undefined' ? self : this);
