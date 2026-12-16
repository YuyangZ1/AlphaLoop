#pragma once

// Reading an ITCH sample file as a stream of byte chunks.
//
// NASDAQ publishes its sample days gzip-compressed (several GB each, three to
// four times that uncompressed). read_stream() decompresses as it reads, so the
// uncompressed day never has to fit in memory or on disk. A file that does not
// start with the gzip magic bytes is read as it is.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>

namespace alphaloop::itch {

using ChunkSink = std::function<void(const std::uint8_t* data, std::size_t n)>;

struct ReadStats {
  std::uint64_t file_bytes = 0;    // bytes read from the file
  std::uint64_t stream_bytes = 0;  // bytes passed to the sink (decompressed)
  bool gzip = false;
};

// Read `path` and pass its (decompressed) contents to `sink` in chunks of at
// most `chunk_size` bytes. Concatenated gzip members are read one after the
// other, as gzip itself does. Throws std::runtime_error if the file cannot be
// opened, is corrupt, or ends inside a gzip member.
ReadStats read_stream(const std::string& path, const ChunkSink& sink,
                      std::size_t chunk_size = std::size_t{1} << 20);

}  // namespace alphaloop::itch
