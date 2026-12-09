// hls_mux.h — a tiny HLS (CMAF / fragmented MP4) packager for tsukue_rtc.
//
// The same H.264 (openh264) and Opus frames that go out over WebRTC are cut into ~1 s fMP4
// segments kept in memory; tsukue_rtc serves them at /hls/index.m3u8, /hls/init.mp4, /hls/sN.m4s.
// HLS is plain HTTPS, so it passes any proxy / CDN (no TURN), at the price of ~2-4 s of delay.
// Packaging only runs while someone fetched the playlist in the last 15 s.
#pragma once
#include <cstdint>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <vector>

class HlsMux {
public:
    static constexpr double SEG_SEC = 1.0;   // target segment length (one IDR each)
    static constexpr size_t KEEP = 8;        // segments kept for the playlist

    // Called on every playlist / segment request.
    void touch(double now) { std::lock_guard<std::mutex> l(m_); last_access_ = now; }
    bool active(double now) { std::lock_guard<std::mutex> l(m_); return last_access_ > 0 && now - last_access_ < 15; }

    // One encoded frame: NAL units without start codes, its 90 kHz time, whether it is an IDR.
    // Returns true if the encoder should make the next frame an IDR (segment boundary due).
    void video(const std::vector<std::pair<const uint8_t *, size_t>> &nals, uint64_t ts90, bool key, int w, int h) {
        std::lock_guard<std::mutex> l(m_);
        for (auto &n : nals) {                      // keep the newest SPS / PPS for the init segment
            int t = n.first[0] & 0x1f;
            if (t == 7) sps_.assign(n.first, n.first + n.second);
            if (t == 8) pps_.assign(n.first, n.first + n.second);
        }
        if (w != w_ || h != h_) { w_ = w; h_ = h; init_.clear(); }
        if (init_.empty() && !sps_.empty() && !pps_.empty()) build_init();
        if (init_.empty()) return;
        if (key && cur_.vid.size() && ts90 - cur_.v0 >= (uint64_t)(SEG_SEC * 90000 * 0.9)) cut(ts90);
        if (!cur_.started) {
            if (!key) return;                       // segments start with an IDR
            cur_ = Seg(); cur_.started = true; cur_.v0 = ts90; cur_.a0 = ts90 * 48000 / 90000;
        }
        Sample s; s.ts = ts90; s.key = key;
        for (auto &n : nals) {                      // AVCC: 4-byte length + NAL
            int t = n.first[0] & 0x1f;
            if (t == 7 || t == 8) continue;         // parameter sets live in avcC
            uint32_t L = (uint32_t)n.second;
            uint8_t b[4] = { (uint8_t)(L >> 24), (uint8_t)(L >> 16), (uint8_t)(L >> 8), (uint8_t)L };
            s.data.insert(s.data.end(), b, b + 4);
            s.data.insert(s.data.end(), n.first, n.first + n.second);
        }
        if (!s.data.empty()) cur_.vid.push_back(std::move(s));
    }
    bool want_idr(uint64_t ts90) {                  // ask for an IDR once the segment is long enough
        std::lock_guard<std::mutex> l(m_);
        return !cur_.started || ts90 - cur_.v0 >= (uint64_t)(SEG_SEC * 90000);
    }

    // One Opus packet (20 ms), 48 kHz time.
    void audio(const uint8_t *p, size_t n, uint64_t ts48) {
        std::lock_guard<std::mutex> l(m_);
        if (!cur_.started || ts48 < cur_.a0) return;
        Sample s; s.ts = ts48; s.data.assign(p, p + n);
        cur_.aud.push_back(std::move(s));
    }

    // HTTP: fills body / content type; false = 404.
    bool get(const std::string &name, std::string &body, std::string &ctype) {
        std::lock_guard<std::mutex> l(m_);
        if (name == "index.m3u8") {
            if (segs_.empty() || init_.empty()) return false;
            double maxd = 1;
            for (auto &s : segs_) if (s.dur > maxd) maxd = s.dur;
            body = "#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-INDEPENDENT-SEGMENTS\n";
            body += "#EXT-X-TARGETDURATION:" + std::to_string((int)(maxd + 0.999)) + "\n";
            body += "#EXT-X-MEDIA-SEQUENCE:" + std::to_string(segs_.front().seq) + "\n";
            body += "#EXT-X-MAP:URI=\"init.mp4?g=" + std::to_string(init_gen_) + "\"\n";
            for (auto &s : segs_) {
                char d[32]; snprintf(d, sizeof d, "%.3f", s.dur);
                body += std::string("#EXTINF:") + d + ",\ns" + std::to_string(s.seq) + ".m4s\n";
            }
            ctype = "application/vnd.apple.mpegurl";
            return true;
        }
        if (name.compare(0, 8, "init.mp4") == 0) {
            if (init_.empty()) return false;
            body.assign((const char *)init_.data(), init_.size()); ctype = "video/mp4"; return true;
        }
        unsigned q;
        if (sscanf(name.c_str(), "s%u.m4s", &q) == 1)
            for (auto &s : segs_) if (s.seq == q) { body = s.bytes; ctype = "video/iso.segment"; return true; }
        return false;
    }

private:
    struct Sample { uint64_t ts = 0; bool key = false; std::vector<uint8_t> data; };
    struct Seg { bool started = false; uint64_t v0 = 0, a0 = 0; std::vector<Sample> vid, aud; };
    struct Done { unsigned seq; double dur; std::string bytes; };

    std::mutex m_;
    double last_access_ = 0;
    int w_ = 0, h_ = 0;
    std::vector<uint8_t> sps_, pps_, init_;
    unsigned init_gen_ = 0, seq_ = 1;
    Seg cur_;
    std::deque<Done> segs_;

    // ---- tiny ISO-BMFF writer
    struct B {
        std::vector<uint8_t> v;
        void u8(uint32_t x) { v.push_back((uint8_t)x); }
        void u16(uint32_t x) { u8(x >> 8); u8(x); }
        void u32(uint32_t x) { u16(x >> 16); u16(x & 0xffff); }
        void u64(uint64_t x) { u32((uint32_t)(x >> 32)); u32((uint32_t)x); }
        void str(const char *s) { while (*s) u8((uint8_t)*s++); }
        void zero(int n) { while (n--) u8(0); }
        void raw(const std::vector<uint8_t> &x) { v.insert(v.end(), x.begin(), x.end()); }
        size_t open(const char *t) { size_t at = v.size(); u32(0); str(t); return at; }
        size_t full(const char *t, int ver, uint32_t flags) { size_t at = open(t); u32((uint32_t)ver << 24 | flags); return at; }
        void close(size_t at) { uint32_t n = (uint32_t)(v.size() - at); v[at] = n >> 24; v[at + 1] = n >> 16; v[at + 2] = n >> 8; v[at + 3] = n; }
        void put32(size_t at, uint32_t x) { v[at] = x >> 24; v[at + 1] = x >> 16; v[at + 2] = x >> 8; v[at + 3] = x; }
    };
    static void matrix(B &b) { uint32_t m[9] = { 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000 }; for (auto x : m) b.u32(x); }

    void trak(B &b, int id, bool video) {
        size_t tk = b.open("trak");
        size_t th = b.full("tkhd", 0, 3); b.u32(0); b.u32(0); b.u32(id); b.u32(0); b.u32(0); b.zero(8);
        b.u16(0); b.u16(0); b.u16(video ? 0 : 0x0100); b.u16(0); matrix(b);
        b.u32(video ? (uint32_t)w_ << 16 : 0); b.u32(video ? (uint32_t)h_ << 16 : 0); b.close(th);
        size_t md = b.open("mdia");
        size_t mh = b.full("mdhd", 0, 0); b.u32(0); b.u32(0); b.u32(video ? 90000 : 48000); b.u32(0); b.u16(0x55c4); b.u16(0); b.close(mh);
        size_t hd = b.full("hdlr", 0, 0); b.u32(0); b.str(video ? "vide" : "soun"); b.zero(12);
        b.str(video ? "tsukue desk camera" : "tsukue desk mic"); b.u8(0); b.close(hd);
        size_t mi = b.open("minf");
        if (video) { size_t x = b.full("vmhd", 0, 1); b.zero(8); b.close(x); }
        else { size_t x = b.full("smhd", 0, 0); b.zero(4); b.close(x); }
        size_t di = b.open("dinf"); size_t dr = b.full("dref", 0, 0); b.u32(1);
        size_t ur = b.full("url ", 0, 1); b.close(ur); b.close(dr); b.close(di);
        size_t st = b.open("stbl");
        size_t sd = b.full("stsd", 0, 0); b.u32(1);
        if (video) {
            size_t av = b.open("avc1"); b.zero(6); b.u16(1); b.zero(16); b.u16(w_); b.u16(h_);
            b.u32(0x00480000); b.u32(0x00480000); b.u32(0); b.u16(1); b.zero(32); b.u16(0x18); b.u16(0xffff);
            size_t ac = b.open("avcC"); b.u8(1); b.u8(sps_[1]); b.u8(sps_[2]); b.u8(sps_[3]); b.u8(0xff);
            b.u8(0xe1); b.u16((uint32_t)sps_.size()); b.raw(sps_); b.u8(1); b.u16((uint32_t)pps_.size()); b.raw(pps_);
            b.close(ac); b.close(av);
        } else {
            size_t op = b.open("Opus"); b.zero(6); b.u16(1); b.zero(8); b.u16(1); b.u16(16); b.u16(0); b.u16(0);
            b.u32(48000u << 16);
            size_t dp = b.open("dOps"); b.u8(0); b.u8(1); b.u16(312); b.u32(48000); b.u16(0); b.u8(0); b.close(dp);   // Chrome refuses InputSampleRate 16000
            b.close(op);
        }
        b.close(sd);
        for (const char *t : { "stts", "stsc", "stco" }) { size_t x = b.full(t, 0, 0); b.u32(0); b.close(x); }
        size_t sz = b.full("stsz", 0, 0); b.u32(0); b.u32(0); b.close(sz);
        b.close(st); b.close(mi); b.close(md); b.close(tk);
    }

    void build_init() {
        B b;
        size_t ft = b.open("ftyp"); b.str("iso6"); b.u32(0); b.str("iso6"); b.str("cmfc"); b.str("mp41"); b.close(ft);
        size_t mv = b.open("moov");
        size_t mh = b.full("mvhd", 0, 0); b.u32(0); b.u32(0); b.u32(1000); b.u32(0); b.u32(0x10000); b.u16(0x100);
        b.zero(10); matrix(b); b.zero(24); b.u32(3); b.close(mh);
        trak(b, 1, true); trak(b, 2, false);
        size_t mx = b.open("mvex");
        for (int id = 1; id <= 2; id++) { size_t t = b.full("trex", 0, 0); b.u32(id); b.u32(1); b.u32(0); b.u32(0); b.u32(0); b.close(t); }
        b.close(mx); b.close(mv);
        init_ = b.v; init_gen_++;
        segs_.clear(); cur_ = Seg();
    }

    // Close the running segment at next_v0 (the IDR that starts the next one) and package it.
    void cut(uint64_t next_v0) {
        Seg s = std::move(cur_); cur_ = Seg();
        if (s.vid.empty()) return;
        B b;
        size_t mf = b.open("moof");
        size_t hd = b.full("mfhd", 0, 0); b.u32(seq_); b.close(hd);
        size_t voff = 0, aoff = 0;
        // video traf
        size_t tf = b.open("traf");
        size_t th = b.full("tfhd", 0, 0x020000); b.u32(1); b.close(th);
        size_t dt = b.full("tfdt", 1, 0); b.u64(s.v0); b.close(dt);
        size_t tr = b.full("trun", 0, 0x000701); b.u32((uint32_t)s.vid.size()); voff = b.v.size(); b.u32(0);
        for (size_t i = 0; i < s.vid.size(); i++) {
            uint64_t end = i + 1 < s.vid.size() ? s.vid[i + 1].ts : next_v0;
            b.u32((uint32_t)(end > s.vid[i].ts ? end - s.vid[i].ts : 3000));
            b.u32((uint32_t)s.vid[i].data.size());
            b.u32(s.vid[i].key ? 0x02000000 : 0x01010000);
        }
        b.close(tr); b.close(tf);
        if (!s.aud.empty()) {                        // audio traf
            size_t ta = b.open("traf");
            size_t ah = b.full("tfhd", 0, 0x020000); b.u32(2); b.close(ah);
            size_t ad = b.full("tfdt", 1, 0); b.u64(s.aud[0].ts); b.close(ad);
            size_t ar = b.full("trun", 0, 0x000301); b.u32((uint32_t)s.aud.size()); aoff = b.v.size(); b.u32(0);
            for (auto &a : s.aud) { b.u32(960); b.u32((uint32_t)a.data.size()); }
            b.close(ar); b.close(ta);
        }
        b.close(mf);
        size_t moof_size = b.v.size();
        size_t mdat = b.open("mdat");
        size_t vstart = b.v.size();
        for (auto &v : s.vid) b.raw(v.data);
        size_t astart = b.v.size();
        for (auto &a : s.aud) b.raw(a.data);
        b.close(mdat);
        b.put32(voff, (uint32_t)(vstart - 0));       // offsets are from the start of the moof (default-base-is-moof)
        if (aoff) b.put32(aoff, (uint32_t)(astart - 0));
        (void)moof_size;
        Done d; d.seq = seq_++; d.dur = (next_v0 - s.v0) / 90000.0;
        d.bytes.assign((const char *)b.v.data(), b.v.size());
        segs_.push_back(std::move(d));
        while (segs_.size() > KEEP) segs_.pop_front();
        // the IDR at next_v0 opens the next segment (video() continues after cut())
    }
};
