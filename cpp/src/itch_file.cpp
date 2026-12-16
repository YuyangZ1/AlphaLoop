#include "alphaloop/itch_file.hpp"

#include <zlib.h>

#include <cstdio>
#include <memory>
#include <stdexcept>
#include <vector>

namespace alphaloop::itch {

namespace {

struct FileCloser {
  void operator()(std::FILE* f) const { std::fclose(f); }
};
using File = std::unique_ptr<std::FILE, FileCloser>;

std::size_t read_some(std::FILE* f, std::vector<std::uint8_t>& buf, const std::string& path) {
  const std::size_t n = std::fread(buf.data(), 1, buf.size(), f);
  if (n < buf.size() && std::ferror(f)) throw std::runtime_error("read error: " + path);
  return n;
}

ReadStats read_plain(std::FILE* f, const std::string& path, const ChunkSink& sink,
                     std::size_t chunk_size) {
  ReadStats stats;
  std::vector<std::uint8_t> buf(chunk_size);
  for (;;) {
    const std::size_t n = read_some(f, buf, path);
    if (n == 0) break;
    stats.file_bytes += n;
    stats.stream_bytes += n;
    sink(buf.data(), n);
  }
  return stats;
}

ReadStats read_gzip(std::FILE* f, const std::string& path, const ChunkSink& sink,
                    std::size_t chunk_size) {
  ReadStats stats;
  stats.gzip = true;
  z_stream z{};
  // 16 + MAX_WBITS: expect a gzip header and trailer, and check the trailer's
  // CRC-32 and length.
  if (inflateInit2(&z, 16 + MAX_WBITS) != Z_OK) throw std::runtime_error("zlib init failed");
  struct InflateEnd {
    z_stream* z;
    ~InflateEnd() { inflateEnd(z); }
  } guard{&z};

  std::vector<std::uint8_t> in(chunk_size);
  std::vector<std::uint8_t> out(chunk_size);
  bool in_member = true;  // inside a gzip member that has not ended yet
  for (;;) {
    if (z.avail_in == 0) {
      const std::size_t n = read_some(f, in, path);
      if (n == 0) break;
      stats.file_bytes += n;
      z.next_in = in.data();
      z.avail_in = static_cast<uInt>(n);
    }
    if (!in_member) {
      // More input after a member's end: another member follows.
      if (inflateReset(&z) != Z_OK) throw std::runtime_error("zlib reset failed");
      in_member = true;
    }
    z.next_out = out.data();
    z.avail_out = static_cast<uInt>(out.size());
    const int rc = inflate(&z, Z_NO_FLUSH);
    if (rc != Z_OK && rc != Z_STREAM_END && rc != Z_BUF_ERROR) {
      throw std::runtime_error("corrupt gzip data in " + path + (z.msg ? ": " + std::string(z.msg) : ""));
    }
    const std::size_t produced = out.size() - z.avail_out;
    if (produced > 0) {
      stats.stream_bytes += produced;
      sink(out.data(), produced);
    }
    if (rc == Z_STREAM_END) in_member = false;
  }
  if (in_member && stats.file_bytes > 0) {
    throw std::runtime_error("gzip data in " + path + " ends inside a member (truncated file?)");
  }
  return stats;
}

}  // namespace

ReadStats read_stream(const std::string& path, const ChunkSink& sink, std::size_t chunk_size) {
  if (chunk_size == 0) throw std::invalid_argument("chunk_size must be positive");
  File f(std::fopen(path.c_str(), "rb"));
  if (!f) throw std::runtime_error("cannot open " + path);
  const int c0 = std::fgetc(f.get());
  const int c1 = std::fgetc(f.get());
  std::rewind(f.get());
  const bool gzip = c0 == 0x1f && c1 == 0x8b;
  return gzip ? read_gzip(f.get(), path, sink, chunk_size)
              : read_plain(f.get(), path, sink, chunk_size);
}

}  // namespace alphaloop::itch
