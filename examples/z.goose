import z from "./z";
import ffi;

fn main() {
    assert(ffi::cstr(z::zlibVersion()) == z::ZLIB_VERSION);

    // One-shot API: lengths are copied in and out through `inout` slots.
    let input: u8[6] = [1, 2, 3, 3, 2, 1];
    var packed: u8[64];
    var n: z::uLong = 64;
    assert(z::compress(packed[0], n, input[0], 6) == z::Z_OK);
    var restored: u8[6];
    var m: z::uLong = 6;
    assert(z::uncompress(restored[0], m, packed[0], n) == z::Z_OK);
    assert(m == 6);
    for i in 0..6 { assert(input[i] == restored[i]); }

    // Streaming API: z_stream is a Goose struct with pointer fields, passed by
    // `ref` because zlib keeps a pointer back to it.
    let text = "streaming through a Goose-owned z_stream, streaming through it again";
    var out: u8[256];
    var s = z::z_stream { .. };
    assert(z::deflate_init(s, z::Z_BEST_COMPRESSION) == z::Z_OK);
    s.next_in = z::address_of(text[0]);
    s.avail_in = text.len as u32;
    s.next_out = z::address_of(out[0]);
    s.avail_out = 256;
    assert(z::deflate(s, z::Z_FINISH) == z::Z_STREAM_END);
    let size = 256 - s.avail_out;  // uInt: u32 on every target, unlike uLong
    assert(z::deflateEnd(s) == z::Z_OK);

    var back: u8[256];
    var t = z::z_stream { .. };
    assert(z::inflate_init(t) == z::Z_OK);
    t.next_in = z::address_of(out[0]);
    t.avail_in = size;
    t.next_out = z::address_of(back[0]);
    t.avail_out = 256;
    assert(z::inflate(t, z::Z_NO_FLUSH) == z::Z_STREAM_END);
    assert(256 - t.avail_out == text.len as u32);
    assert(z::inflateEnd(t) == z::Z_OK);
    for i in 0..text.len { assert(back[i] == text[i]); }
}
