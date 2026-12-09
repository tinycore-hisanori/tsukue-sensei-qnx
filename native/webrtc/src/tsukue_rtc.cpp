// tsukue_rtc — a small WebRTC video sender that runs natively on QNX 8 (Raspberry Pi 4).
//
//   usbcam -y -r 15 | tsukue_rtc [-p PORT] [-l ADDR] [-r FPS] [-b KBPS] [-P PRIO] [-H]
//   tsukue_rtc -T 640x480 -H -l 0.0.0.0        test pattern, serves a test page on /
//   -J FILE -j FPS: also keep FILE = newest frame as JPEG (libjpeg), for snapshots / MJPEG fallback
//
// The browser POSTs an SDP offer to /whep (WHEP style, offer must contain its ICE candidates),
// we answer with H.264 and stream:  YUY2 frames → I420 → openh264 → RTP (FU-A) → SRTP → ICE,
// plus Opus audio from the desk microphone (16 kHz PCM over localhost UDP from ear.py), BUNDLEd.
// The same frames are also packaged as HLS (fMP4, ~1 s segments) at /hls/index.m3u8 while requested.
//   ICE: libjuice   DTLS: OpenSSL (we are the DTLS server, keys via "EXTRACTOR-dtls_srtp")
//   SRTP: libsrtp   PLI / FIR from the browser force an IDR frame.
// stdout keeps the same "M <changed per-mille> <luma>" motion lines as `usbcam -w`, plus
// "R <state>" lines for the session, so cam.py can keep using the desk sensor while streaming.
// The encoder thread runs at a QNX real-time priority (-P, default 12, round robin).

#include <juice/juice.h>
#include "srtp.h"
#include <openssl/ssl.h>
#include <openssl/err.h>
#include <openssl/x509.h>
#include <openssl/evp.h>
#include <openssl/ec.h>
#include <openssl/rand.h>
#include "codec_api.h"
#include "hls_mux.h"
#include <jpeglib.h>
#include <opus.h>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <unistd.h>
#include <time.h>
#include <setjmp.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

// ---------------------------------------------------------------- options / logging
static int g_port = 5709, g_fps = 15, g_kbps = 700, g_prio = 12, g_verbose = 0, g_test_page = 0;
static std::string g_bind = "127.0.0.1";
static int g_test_w = 0, g_test_h = 0;
static int g_audio_port = 5710, g_audio_prio = 13;  // -a: 16 kHz s16 mono chunks from ear.py (UDP, localhost)
static std::string g_jpeg_path; static double g_jpeg_fps = 3;   // -J/-j: still frames for snaps and the MJPEG fallback

static void logf(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    fprintf(stderr, "tsukue_rtc: "); vfprintf(stderr, fmt, ap); fputc('\n', stderr);
    va_end(ap);
}
static std::mutex g_out;
static void outf(const char *fmt, ...) {          // line protocol on stdout for cam.py
    std::lock_guard<std::mutex> l(g_out);
    va_list ap; va_start(ap, fmt); vfprintf(stdout, fmt, ap); va_end(ap);
    fputc('\n', stdout); fflush(stdout);
}
static double now_s() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static const double g_t0 = now_s();                // RTP clocks of both streams count from here (for lip sync)

// ---------------------------------------------------------------- frames
static int W = 0, H = 0;
static std::mutex g_fm; static std::condition_variable g_fcv;
static std::vector<uint8_t> g_frame;              // newest YUY2 frame
static uint64_t g_frame_no = 0;
static std::atomic<bool> g_quit{false};

static uint8_t g_prevmap[80 * 60]; static int g_have_prev;
static long g_acc_changed, g_acc_luma, g_acc_n; static double g_acc_t0;
static void motion(const uint8_t *yuy) {           // same math as usbcam -w (8x8 luma blocks)
    int step = W / 80 > 8 ? W / 80 : 8;            // at most 80x60 blocks
    int bw = W / step, bh = H / step, changed = 0; long lsum = 0;
    if (bw > 80) bw = 80; if (bh > 60) bh = 60;
    uint8_t map[80 * 60];
    for (int by = 0; by < bh; by++)
        for (int bx = 0; bx < bw; bx++) {
            int sum = 0;
            for (int y = 0; y < 8; y++) {
                const uint8_t *row = yuy + ((size_t)(by * step + y) * W + bx * step) * 2;
                for (int x = 0; x < 8; x++) sum += row[x * 2];
            }
            int v = sum / 64; map[by * bw + bx] = v; lsum += v;
            if (g_have_prev && abs(v - g_prevmap[by * bw + bx]) > 12) changed++;
        }
    memcpy(g_prevmap, map, (size_t)bw * bh);
    if (!g_have_prev) { g_have_prev = 1; g_acc_t0 = now_s(); return; }
    g_acc_changed += changed * 1000L / (bw * bh); g_acc_luma += lsum / (bw * bh); g_acc_n++;
    double t = now_s();
    if (t - g_acc_t0 >= 0.5 && g_acc_n) {
        outf("M %ld %ld", g_acc_changed / g_acc_n, g_acc_luma / g_acc_n);
        g_acc_changed = g_acc_luma = g_acc_n = 0; g_acc_t0 = t;
    }
}

static void publish(const uint8_t *yuy) {
    std::lock_guard<std::mutex> l(g_fm);
    memcpy(g_frame.data(), yuy, g_frame.size());
    g_frame_no++;
    g_fcv.notify_all();
}

// stdin from usbcam: "Y w h\n" + raw YUY2 frames (usbcam -y), or "J w h\n" + [u32 length][JPEG]
// per frame (usbcam -Y, MJPEG: far lighter on the USB bus, decoded here with libjpeg).
struct JErr { jpeg_error_mgr mgr; jmp_buf jb; };
static void jerr_exit(j_common_ptr c) { longjmp(((JErr *)c->err)->jb, 1); }   // never exit() the process

static bool decode_jpeg(const uint8_t *j, size_t n, std::vector<uint8_t> &yuy) {
    jpeg_decompress_struct d; JErr e;
    d.err = jpeg_std_error(&e.mgr);
    e.mgr.error_exit = jerr_exit;
    if (setjmp(e.jb)) { jpeg_destroy_decompress(&d); return false; }
    {
        jpeg_create_decompress(&d);
        jpeg_mem_src(&d, (unsigned char *)j, (unsigned long)n);
        jpeg_read_header(&d, TRUE);
        d.out_color_space = JCS_YCbCr; d.dct_method = JDCT_IFAST;
        jpeg_start_decompress(&d);
        if ((int)d.output_width != W || (int)d.output_height != H || d.output_components != 3) {
            jpeg_destroy_decompress(&d); return false;
        }
        std::vector<uint8_t> row((size_t)W * 3);
        while (d.output_scanline < d.output_height) {
            uint8_t *o = &yuy[(size_t)d.output_scanline * W * 2];
            JSAMPROW rp = row.data(); jpeg_read_scanlines(&d, &rp, 1);
            for (int x = 0; x < W; x += 2) {      // YCbCr pixels → YUYV pairs
                const uint8_t *a = &row[(size_t)x * 3];
                o[x * 2] = a[0]; o[x * 2 + 1] = (uint8_t)((a[1] + a[4] + 1) / 2);
                o[x * 2 + 2] = a[3]; o[x * 2 + 3] = (uint8_t)((a[2] + a[5] + 1) / 2);
            }
        }
        jpeg_finish_decompress(&d); jpeg_destroy_decompress(&d);
        return true;
    }
}

static void stdin_reader() {
    char line[64], kind = 0;
    if (!fgets(line, sizeof line, stdin) || sscanf(line, "%c %d %d", &kind, &W, &H) != 3 || (kind != 'Y' && kind != 'J')) {
        logf("no Y/J header on stdin"); g_quit = true; g_fcv.notify_all(); return;
    }
    std::vector<uint8_t> buf((size_t)W * H * 2), jpg;
    { std::lock_guard<std::mutex> l(g_fm); g_frame.assign(buf.size(), 0); }
    logf("camera %dx%d %s", W, H, kind == 'J' ? "MJPEG (decoded here)" : "YUY2");
    long bad = 0;
    while (!g_quit) {
        if (kind == 'Y') {
            if (fread(buf.data(), 1, buf.size(), stdin) != buf.size()) break;
        } else {
            uint32_t n;
            if (fread(&n, 4, 1, stdin) != 1 || n > (8u << 20)) break;
            jpg.resize(n);
            if (fread(jpg.data(), 1, n, stdin) != n) break;
            if (!decode_jpeg(jpg.data(), n, buf)) { if (++bad < 5) logf("bad JPEG frame (%u bytes)", n); continue; }
        }
        motion(buf.data());
        publish(buf.data());
    }
    logf("camera stream ended"); g_quit = true; g_fcv.notify_all();
}

static void test_source() {                        // moving bars, so the decoder has motion
    W = g_test_w; H = g_test_h;
    std::vector<uint8_t> buf((size_t)W * H * 2);
    { std::lock_guard<std::mutex> l(g_fm); g_frame.assign(buf.size(), 0); }
    for (int n = 0; !g_quit; n++) {
        for (int y = 0; y < H; y++)
            for (int x = 0; x < W; x += 2) {
                uint8_t *p = &buf[((size_t)y * W + x) * 2];
                int bar = ((x + n * 4) / 40) % 8;
                uint8_t Y = 40 + bar * 25, U = (uint8_t)(128 + (bar & 1 ? 60 : -60)), V = (uint8_t)(128 + (bar & 2 ? 60 : -60));
                if (abs(y - (n * 3) % H) < 6) { Y = 235; U = V = 128; }
                p[0] = Y; p[1] = U; p[2] = Y; p[3] = V;
            }
        publish(buf.data());
        usleep(1000000 / g_fps);
    }
}

// Keep g_jpeg_path = the newest frame as JPEG (atomic rename), at g_jpeg_fps, at normal priority.
static void jpeg_loop() {
    std::vector<uint8_t> yuy, row;
    uint64_t last_no = 0;
    while (!g_quit) {
        {
            std::unique_lock<std::mutex> l(g_fm);
            g_fcv.wait_for(l, std::chrono::milliseconds(500), [&] { return g_quit || g_frame_no != last_no; });
            if (g_quit) break;
            if (g_frame_no == last_no) continue;
            last_no = g_frame_no; yuy = g_frame;
        }
        std::string tmp = g_jpeg_path + ".tmp";
        FILE *f = fopen(tmp.c_str(), "wb");
        if (f) {
            jpeg_compress_struct c; jpeg_error_mgr e;
            c.err = jpeg_std_error(&e); jpeg_create_compress(&c); jpeg_stdio_dest(&c, f);
            c.image_width = W; c.image_height = H; c.input_components = 3; c.in_color_space = JCS_YCbCr;
            jpeg_set_defaults(&c); jpeg_set_quality(&c, 80, TRUE); jpeg_start_compress(&c, TRUE);
            row.resize((size_t)W * 3);
            while (c.next_scanline < c.image_height) {
                const uint8_t *r = &yuy[(size_t)c.next_scanline * W * 2];
                for (int x = 0; x < W; x += 2) {   // YUYV → YCbCr per pixel
                    uint8_t *o = &row[(size_t)x * 3];
                    o[0] = r[x * 2]; o[1] = r[x * 2 + 1]; o[2] = r[x * 2 + 3];
                    o[3] = r[x * 2 + 2]; o[4] = r[x * 2 + 1]; o[5] = r[x * 2 + 3];
                }
                JSAMPROW rp = row.data(); jpeg_write_scanlines(&c, &rp, 1);
            }
            jpeg_finish_compress(&c); jpeg_destroy_compress(&c); fclose(f);
            if (rename(tmp.c_str(), g_jpeg_path.c_str()) != 0) {   // /dev/shmem on QNX 8 refuses rename
                FILE *in = fopen(tmp.c_str(), "rb"), *out = in ? fopen(g_jpeg_path.c_str(), "wb") : nullptr;
                if (in && out) { char b[16384]; size_t k; while ((k = fread(b, 1, sizeof b, in)) > 0) fwrite(b, 1, k, out); }
                if (out) fclose(out);
                if (in) fclose(in);
                unlink(tmp.c_str());
            }
        }
        usleep((useconds_t)(1e6 / g_jpeg_fps));
    }
}

// ---------------------------------------------------------------- DTLS identity
static SSL_CTX *g_ssl_ctx; static std::string g_fingerprint;

static int verify_any(int, X509_STORE_CTX *) { return 1; }   // checked by fingerprint after the handshake

static std::string fp_of(X509 *x) {
    unsigned char md[EVP_MAX_MD_SIZE]; unsigned n = 0;
    X509_digest(x, EVP_sha256(), md, &n);
    std::string s; char b[4];
    for (unsigned i = 0; i < n; i++) { snprintf(b, sizeof b, i ? ":%02X" : "%02X", md[i]); s += b; }
    return s;
}

static bool make_identity() {
    EVP_PKEY *pk = nullptr;
#if OPENSSL_VERSION_NUMBER >= 0x30000000L
    pk = EVP_EC_gen("prime256v1");
#else
    EC_KEY *ec = EC_KEY_new_by_curve_name(NID_X9_62_prime256v1);
    EC_KEY_generate_key(ec); pk = EVP_PKEY_new(); EVP_PKEY_assign_EC_KEY(pk, ec);
#endif
    if (!pk) return false;
    X509 *x = X509_new();
    X509_set_version(x, 2);
    uint32_t serial; RAND_bytes((unsigned char *)&serial, sizeof serial);
    ASN1_INTEGER_set(X509_get_serialNumber(x), serial & 0x7fffffff);
    X509_gmtime_adj(X509_getm_notBefore(x), -3600);
    X509_gmtime_adj(X509_getm_notAfter(x), 30L * 24 * 3600);
    X509_set_pubkey(x, pk);
    X509_NAME *nm = X509_get_subject_name(x);
    X509_NAME_add_entry_by_txt(nm, "CN", MBSTRING_ASC, (const unsigned char *)"tsukue-sensei", -1, -1, 0);
    X509_set_issuer_name(x, nm);
    if (!X509_sign(x, pk, EVP_sha256())) return false;
    g_ssl_ctx = SSL_CTX_new(DTLS_server_method());
    SSL_CTX_use_certificate(g_ssl_ctx, x);
    SSL_CTX_use_PrivateKey(g_ssl_ctx, pk);
    SSL_CTX_set_verify(g_ssl_ctx, SSL_VERIFY_PEER | SSL_VERIFY_FAIL_IF_NO_PEER_CERT, verify_any);
    SSL_CTX_set_tlsext_use_srtp(g_ssl_ctx, "SRTP_AES128_CM_SHA1_80");
    SSL_CTX_set_options(g_ssl_ctx, SSL_OP_NO_QUERY_MTU);
    g_fingerprint = fp_of(x);
    return true;
}

// ---------------------------------------------------------------- session
struct Stream { int pt = -1; uint32_t ssrc = 0; uint16_t seq = 0; uint32_t pkts = 0, octets = 0, last_ts = 0; std::string mid; };
struct Session {
    juice_agent_t *agent = nullptr;
    std::mutex m;                                  // guards ssl / srtp
    SSL *ssl = nullptr; BIO *rbio = nullptr;
    bool dtls_done = false, srtp_ready = false;
    srtp_t tx = nullptr, rx = nullptr;
    std::string remote_fp;
    Stream v, a;                                   // video (H.264) and audio (Opus), BUNDLEd on one transport
    std::atomic<bool> want_idr{true}, dead{false};
    std::mutex gm; std::condition_variable gcv; bool gathered = false;
    double created = now_s();
    long sent_pkts = 0, sent_bytes = 0;
};
static HlsMux g_hls;                               // the same frames, packaged as HLS (fMP4) on demand
static std::mutex g_sm; static std::vector<std::shared_ptr<Session>> g_sess;   // viewers (both parents may watch)
static const size_t MAX_VIEWERS = 3;
static std::vector<std::shared_ptr<Session>> live_sessions() {
    std::lock_guard<std::mutex> l(g_sm);
    std::vector<std::shared_ptr<Session>> v;
    for (auto &s : g_sess) if (s->srtp_ready && !s->dead) v.push_back(s);
    return v;
}

// The DTLS write side: every record OpenSSL writes goes out as one UDP datagram through ICE.
static int bio_write(BIO *b, const char *in, int len) {
    Session *s = (Session *)BIO_get_data(b);
    if (s && s->agent) juice_send(s->agent, in, (size_t)len);
    return len;
}
static long bio_ctrl(BIO *, int cmd, long, void *) {
    switch (cmd) {
    case BIO_CTRL_FLUSH: return 1;
    case BIO_CTRL_DGRAM_QUERY_MTU: return 1200;
    case BIO_CTRL_WPENDING: case BIO_CTRL_PENDING: return 0;
    default: return 0;
    }
}
static int bio_create(BIO *b) { BIO_set_init(b, 1); return 1; }
static BIO_METHOD *g_bio_meth;

static void setup_srtp(Session *s) {
    unsigned char km[60];
    if (SSL_export_keying_material(s->ssl, km, sizeof km, "EXTRACTOR-dtls_srtp", 19, nullptr, 0, 0) != 1) {
        logf("keying material export failed"); s->dead = true; return;
    }
    unsigned char txk[30], rxk[30];                // we are the DTLS server: send with the server key
    memcpy(rxk, km, 16); memcpy(rxk + 16, km + 32, 14);
    memcpy(txk, km + 16, 16); memcpy(txk + 16, km + 46, 14);
    srtp_policy_t p; memset(&p, 0, sizeof p);
    srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtp);
    srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtcp);
    p.window_size = 1024; p.allow_repeat_tx = 1;
    p.ssrc.type = ssrc_any_outbound; p.key = txk;
    if (srtp_create(&s->tx, &p) != srtp_err_status_ok) { logf("srtp tx failed"); s->dead = true; return; }
    p.ssrc.type = ssrc_any_inbound; p.key = rxk;
    if (srtp_create(&s->rx, &p) != srtp_err_status_ok) { logf("srtp rx failed"); s->dead = true; return; }
    s->srtp_ready = true; s->want_idr = true;
    outf("R streaming");
    logf("DTLS-SRTP ready (%s)", SSL_get_cipher(s->ssl));
}

static void handle_rtcp(Session *s, char *data, size_t size) {
    int len = (int)size;
    if (!s->srtp_ready || srtp_unprotect_rtcp(s->rx, data, &len) != srtp_err_status_ok) return;
    const uint8_t *p = (const uint8_t *)data;
    while (len >= 4) {                             // compound packet
        int pt = p[1], fmt = p[0] & 0x1f, n = ((p[2] << 8) | p[3]) * 4 + 4;
        if ((pt == 206 && (fmt == 1 || fmt == 4)) || pt == 192) {
            if (!s->want_idr && g_verbose) logf("keyframe request (pt %d fmt %d)", pt, fmt);
            s->want_idr = true;
        }
        if (n > len) break;
        p += n; len -= n;
    }
}

static void on_recv(juice_agent_t *, const char *data, size_t size, void *user) {
    Session *s = (Session *)user;
    if (!size) return;
    uint8_t b = (uint8_t)data[0];
    std::lock_guard<std::mutex> l(s->m);
    if (b >= 20 && b <= 63) {                      // DTLS (RFC 7983 demultiplexing)
        BIO_write(s->rbio, data, (int)size);
        if (!s->dtls_done) {
            int r = SSL_do_handshake(s->ssl);
            if (r == 1) {
                s->dtls_done = true;
#if OPENSSL_VERSION_NUMBER >= 0x30000000L
                X509 *peer = SSL_get1_peer_certificate(s->ssl);
#else
                X509 *peer = SSL_get_peer_certificate(s->ssl);
#endif
                std::string fp = peer ? fp_of(peer) : "";
                if (peer) X509_free(peer);
                if (strcasecmp(fp.c_str(), s->remote_fp.c_str()) != 0) {
                    logf("peer certificate does not match the offer fingerprint — dropping");
                    s->dead = true; return;
                }
                setup_srtp(s);
            } else {
                int e = SSL_get_error(s->ssl, r);
                if (e != SSL_ERROR_WANT_READ && e != SSL_ERROR_WANT_WRITE) {
                    logf("DTLS handshake failed (%d)", e); ERR_print_errors_fp(stderr); s->dead = true;
                }
            }
        } else {
            char tmp[2048]; while (SSL_read(s->ssl, tmp, sizeof tmp) > 0) {}
        }
    } else if (b >= 128 && b <= 191 && size >= 2) {
        uint8_t pt = (uint8_t)data[1] & 0x7f;
        if (pt >= 64 && pt <= 95) {                // RTCP (rtcp-mux)
            std::vector<char> tmp(data, data + size);
            handle_rtcp(s, tmp.data(), size);
        }
    }
}

static void on_state(juice_agent_t *, juice_state_t st, void *user) {
    Session *s = (Session *)user;
    logf("ICE %s", juice_state_to_string(st));
    if (st == JUICE_STATE_CONNECTED) outf("R connected");
    if (st == JUICE_STATE_FAILED) { s->dead = true; outf("R failed"); }
}
static void on_gathered(juice_agent_t *, void *user) {
    Session *s = (Session *)user;
    std::lock_guard<std::mutex> l(s->gm); s->gathered = true; s->gcv.notify_all();
}

static void destroy(std::shared_ptr<Session> s) {
    if (!s) return;
    s->dead = true;
    if (s->agent) { juice_destroy(s->agent); s->agent = nullptr; }
    std::lock_guard<std::mutex> l(s->m);
    if (s->ssl) { SSL_free(s->ssl); s->ssl = nullptr; }
    if (s->tx) srtp_dealloc(s->tx);
    if (s->rx) srtp_dealloc(s->rx);
    s->tx = s->rx = nullptr; s->srtp_ready = false;
}

// ---------------------------------------------------------------- SDP
static std::vector<std::string> lines_of(const std::string &sdp) {
    std::vector<std::string> v; std::istringstream is(sdp); std::string l;
    while (std::getline(is, l)) { if (!l.empty() && l.back() == '\r') l.pop_back(); if (!l.empty()) v.push_back(l); }
    return v;
}
static bool starts(const std::string &s, const char *p) { return s.compare(0, strlen(p), p) == 0; }

struct MSection { std::string type, proto, fmts, mid; std::vector<std::string> attrs; };

static std::string make_answer(std::shared_ptr<Session> s, const std::string &offer, std::string &err) {
    auto L = lines_of(offer);
    std::vector<MSection> ms; std::string ufrag, pwd, fp; std::vector<std::string> cands;
    for (auto &l : L) {
        if (starts(l, "m=")) {
            MSection m; std::istringstream is(l.substr(2)); std::string port;
            is >> m.type >> port >> m.proto; std::getline(is, m.fmts);
            if (!m.fmts.empty() && m.fmts[0] == ' ') m.fmts.erase(0, 1);
            ms.push_back(m); continue;
        }
        if (starts(l, "a=ice-ufrag:")) ufrag = l.substr(12);
        else if (starts(l, "a=ice-pwd:")) pwd = l.substr(10);
        else if (starts(l, "a=fingerprint:sha-256 ")) fp = l.substr(22);
        else if (starts(l, "a=candidate:") && l.find(".local ") == std::string::npos) cands.push_back(l);
        if (!ms.empty()) { if (starts(l, "a=mid:")) ms.back().mid = l.substr(6); ms.back().attrs.push_back(l); }
    }
    if (ufrag.empty() || pwd.empty() || fp.empty()) { err = "offer lacks ICE credentials or a sha-256 fingerprint"; return ""; }
    s->remote_fp = fp;
    int vi = -1, ai = -1, vpt = -1, apt = -1, best = -1;
    for (size_t i = 0; i < ms.size(); i++) {
        if (ms[i].type == "video" && vi < 0) {        // H.264 packetization-mode=1, prefer baseline 42e01f
            for (auto &a : ms[i].attrs) {
                int p; char codec[32];
                if (sscanf(a.c_str(), "a=rtpmap:%d %31[^/]", &p, codec) != 2 || strcasecmp(codec, "H264")) continue;
                std::string fm;
                for (auto &f : ms[i].attrs) if (starts(f, ("a=fmtp:" + std::to_string(p) + " ").c_str())) fm = f;
                if (fm.find("packetization-mode=1") == std::string::npos) continue;
                int score = fm.find("profile-level-id=42e01f") != std::string::npos ? 3
                          : fm.find("profile-level-id=42") != std::string::npos ? 2 : 1;
                if (score > best) { best = score; vpt = p; }
            }
            if (vpt >= 0) vi = (int)i;
        } else if (ms[i].type == "audio" && ai < 0) {  // Opus
            for (auto &a : ms[i].attrs) {
                int p; char codec[32];
                if (sscanf(a.c_str(), "a=rtpmap:%d %31[^/]", &p, codec) == 2 && !strcasecmp(codec, "opus")) { apt = p; ai = (int)i; break; }
            }
        }
    }
    if (vi < 0 && ai < 0) { err = "neither H.264 video nor Opus audio in the offer"; return ""; }
    s->v.pt = vi >= 0 ? vpt : -1;
    s->a.pt = ai >= 0 ? apt : -1;

    std::string rsdp = "a=ice-ufrag:" + ufrag + "\r\na=ice-pwd:" + pwd + "\r\n";
    for (auto &c : cands) rsdp += c + "\r\n";
    juice_set_remote_description(s->agent, rsdp.c_str());
    juice_gather_candidates(s->agent);
    { std::unique_lock<std::mutex> l(s->gm); s->gcv.wait_for(l, std::chrono::seconds(3), [&] { return s->gathered; }); }
    char local[4096];
    if (juice_get_local_description(s->agent, local, sizeof local) < 0) { err = "ICE gathering failed"; return ""; }
    std::string ice;                                // keep only the attribute lines
    for (auto &l : lines_of(local)) if (starts(l, "a=")) ice += l + "\r\n";

    std::string group;
    for (size_t i = 0; i < ms.size(); i++)
        if ((int)i == vi || (int)i == ai) group += " " + (ms[i].mid.empty() ? std::to_string(i) : ms[i].mid);
    std::string a = "v=0\r\no=tsukue " + std::to_string((unsigned)time(nullptr)) + " 2 IN IP4 127.0.0.1\r\ns=tsukue-sensei\r\nt=0 0\r\n";
    a += "a=group:BUNDLE" + group + "\r\na=msid-semantic: WMS tsukue\r\n";
    for (size_t i = 0; i < ms.size(); i++) {
        std::string mid = ms[i].mid.empty() ? std::to_string(i) : ms[i].mid;
        if ((int)i != vi && (int)i != ai) {         // anything else (data channels, 2nd video) is rejected
            a += "m=" + ms[i].type + " 0 " + ms[i].proto + " " + ms[i].fmts + "\r\nc=IN IP4 0.0.0.0\r\n";
            if (!ms[i].mid.empty()) a += "a=mid:" + ms[i].mid + "\r\n";
            a += "a=inactive\r\n";
            continue;
        }
        bool video = (int)i == vi;
        Stream &st = video ? s->v : s->a;
        st.mid = mid;
        std::string P = std::to_string(st.pt), S = std::to_string(st.ssrc);
        a += std::string("m=") + (video ? "video" : "audio") + " 9 UDP/TLS/RTP/SAVPF " + P + "\r\nc=IN IP4 0.0.0.0\r\n";
        a += "a=mid:" + mid + "\r\na=sendonly\r\na=rtcp-mux\r\n";
        if (video) {
            a += "a=rtpmap:" + P + " H264/90000\r\n";
            a += "a=fmtp:" + P + " level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f\r\n";
            a += "a=rtcp-fb:" + P + " nack pli\r\na=rtcp-fb:" + P + " ccm fir\r\n";
        } else {
            a += "a=rtpmap:" + P + " opus/48000/2\r\n";
            a += "a=fmtp:" + P + " minptime=10;useinbandfec=1\r\n";
        }
        a += "a=setup:passive\r\na=fingerprint:sha-256 " + g_fingerprint + "\r\n";
        a += ice;
        std::string track = video ? "desk" : "mic";
        a += "a=msid:tsukue " + track + "\r\n";
        a += "a=ssrc:" + S + " cname:tsukue-sensei\r\na=ssrc:" + S + " msid:tsukue " + track + "\r\n";
    }
    return a;
}

static std::shared_ptr<Session> new_session(const std::string &offer, std::string &answer, std::string &err) {
    auto s = std::make_shared<Session>();
    for (Stream *st : { &s->v, &s->a }) { RAND_bytes((unsigned char *)&st->ssrc, 4); RAND_bytes((unsigned char *)&st->seq, 2); }
    juice_config_t cfg; memset(&cfg, 0, sizeof cfg);
    cfg.local_port_range_begin = 50000; cfg.local_port_range_end = 50099;
    cfg.cb_state_changed = on_state; cfg.cb_gathering_done = on_gathered; cfg.cb_recv = on_recv;
    cfg.user_ptr = s.get();
    s->agent = juice_create(&cfg);
    if (!s->agent) { err = "juice_create failed"; return nullptr; }
    s->ssl = SSL_new(g_ssl_ctx);
    s->rbio = BIO_new(BIO_s_mem()); BIO_set_mem_eof_return(s->rbio, -1);
    BIO *wb = BIO_new(g_bio_meth); BIO_set_data(wb, s.get());
    SSL_set_bio(s->ssl, s->rbio, wb);
    SSL_set_mtu(s->ssl, 1200); DTLS_set_link_mtu(s->ssl, 1200);
    SSL_set_accept_state(s->ssl);
    answer = make_answer(s, offer, err);
    if (answer.empty()) { destroy(s); return nullptr; }
    return s;
}

// ---------------------------------------------------------------- RTP / H.264
static void send_rtp(Session *s, Stream &st, const uint8_t *payload, size_t n, bool marker, uint32_t ts,
                     const uint8_t *pre = nullptr, size_t pren = 0) {
    uint8_t pkt[1500 + SRTP_MAX_TRAILER_LEN];
    std::lock_guard<std::mutex> l(s->m);
    if (!s->srtp_ready || s->dead || st.pt < 0) return;
    pkt[0] = 0x80; pkt[1] = (uint8_t)((marker ? 0x80 : 0) | st.pt);
    uint16_t sq = st.seq++;
    pkt[2] = sq >> 8; pkt[3] = sq & 0xff;
    pkt[4] = ts >> 24; pkt[5] = ts >> 16; pkt[6] = ts >> 8; pkt[7] = ts;
    pkt[8] = st.ssrc >> 24; pkt[9] = st.ssrc >> 16; pkt[10] = st.ssrc >> 8; pkt[11] = st.ssrc;
    size_t len = 12;
    if (pren) { memcpy(pkt + len, pre, pren); len += pren; }
    memcpy(pkt + len, payload, n); len += n;
    int plen = (int)len;
    if (srtp_protect(s->tx, pkt, &plen) != srtp_err_status_ok) return;
    juice_send(s->agent, (const char *)pkt, (size_t)plen);
    st.pkts++; st.octets += (uint32_t)(len - 12); st.last_ts = ts;
    s->sent_pkts++; s->sent_bytes += plen;
}

static void send_nal(Session *s, const uint8_t *nal, size_t n, bool last, uint32_t ts) {
    const size_t MAXP = 1150;
    if (n <= MAXP) { send_rtp(s, s->v, nal, n, last, ts); return; }
    uint8_t fu[2] = { (uint8_t)((nal[0] & 0xe0) | 28), (uint8_t)(nal[0] & 0x1f) };   // FU-A
    const uint8_t *p = nal + 1; size_t left = n - 1; bool first = true;
    while (left) {
        size_t k = left > MAXP - 2 ? MAXP - 2 : left;
        uint8_t h[2] = { fu[0], (uint8_t)(fu[1] | (first ? 0x80 : 0) | (k == left ? 0x40 : 0)) };
        send_rtp(s, s->v, p, k, last && k == left, ts, h, 2);
        p += k; left -= k; first = false;
    }
}

static void set_rt(int prio) {
    sched_param sp; memset(&sp, 0, sizeof sp); sp.sched_priority = prio;
    int r = pthread_setschedparam(pthread_self(), SCHED_RR, &sp);
    if (r) logf("could not set priority %d: %s", prio, strerror(r));
}

static void encoder_loop() {
    set_rt(g_prio);
    ISVCEncoder *enc = nullptr; int enc_w = 0, enc_h = 0;
    std::vector<uint8_t> yuy, i420;
    uint64_t last_no = 0; double t0 = g_t0, last_stat = now_s(), next_t = 0;
    long frames = 0;
    while (!g_quit) {
        {
            std::unique_lock<std::mutex> l(g_fm);
            g_fcv.wait_for(l, std::chrono::milliseconds(500), [&] { return g_quit || g_frame_no != last_no; });
            if (g_quit) break;
            if (g_frame_no == last_no) continue;
            last_no = g_frame_no; yuy = g_frame;
        }
        auto viewers = live_sessions();
        viewers.erase(std::remove_if(viewers.begin(), viewers.end(), [](auto &v) { return v->v.pt < 0; }), viewers.end());
        double t = now_s();
        bool hls = g_hls.active(t);
        if (viewers.empty() && !hls) continue;
        if (t < next_t) continue;                   // frame-rate cap
        next_t = (next_t && t - next_t < 0.5 ? next_t : t) + 1.0 / g_fps;

        if (!enc || enc_w != W || enc_h != H) {
            if (enc) { enc->Uninitialize(); WelsDestroySVCEncoder(enc); enc = nullptr; }
            if (WelsCreateSVCEncoder(&enc) || !enc) { logf("openh264 create failed"); g_quit = true; break; }
            SEncParamExt p; enc->GetDefaultParams(&p);
            p.iUsageType = CAMERA_VIDEO_REAL_TIME;
            p.iPicWidth = W; p.iPicHeight = H;
            p.iTargetBitrate = g_kbps * 1000; p.iMaxBitrate = g_kbps * 1500;
            p.iRCMode = RC_BITRATE_MODE; p.fMaxFrameRate = (float)g_fps;
            p.iSpatialLayerNum = 1; p.iTemporalLayerNum = 1;
            p.iMultipleThreadIdc = 1; p.bEnableFrameSkip = true;
            p.uiIntraPeriod = (unsigned)g_fps * 4;  // a fresh IDR every 4 s, in case a PLI is lost
            p.eSpsPpsIdStrategy = CONSTANT_ID; p.bPrefixNalAddingCtrl = false;
            p.bEnableDenoise = false; p.bEnableBackgroundDetection = true; p.bEnableAdaptiveQuant = true;
            p.bEnableLongTermReference = false; p.iEntropyCodingModeFlag = 0;
            SSpatialLayerConfig &sl = p.sSpatialLayers[0];
            sl.iVideoWidth = W; sl.iVideoHeight = H; sl.fFrameRate = (float)g_fps;
            sl.iSpatialBitrate = p.iTargetBitrate; sl.iMaxSpatialBitrate = p.iMaxBitrate;
            sl.uiProfileIdc = PRO_BASELINE;
            sl.sSliceArgument.uiSliceMode = SM_SINGLE_SLICE;
            if (enc->InitializeExt(&p) != 0) { logf("openh264 init failed (%dx%d)", W, H); g_quit = true; break; }
            int fmt = videoFormatI420; enc->SetOption(ENCODER_OPTION_DATAFORMAT, &fmt);
            enc_w = W; enc_h = H; i420.assign((size_t)W * H * 3 / 2, 0);
            logf("openh264 %dx%d %d fps %d kbps, encoder prio %d", W, H, g_fps, g_kbps, g_prio);
        }
        // YUY2 → I420 (chroma averaged over two rows)
        uint8_t *Y = i420.data(), *U = Y + W * H, *V = U + W * H / 4;
        for (int y = 0; y < H; y++) {
            const uint8_t *r = &yuy[(size_t)y * W * 2];
            for (int x = 0; x < W; x++) Y[y * W + x] = r[x * 2];
            if (y & 1) continue;
            const uint8_t *r2 = y + 1 < H ? r + W * 2 : r;
            for (int x = 0; x < W / 2; x++) {
                U[(y / 2) * (W / 2) + x] = (uint8_t)((r[x * 4 + 1] + r2[x * 4 + 1] + 1) / 2);
                V[(y / 2) * (W / 2) + x] = (uint8_t)((r[x * 4 + 3] + r2[x * 4 + 3] + 1) / 2);
            }
        }
        bool idr = false;
        for (auto &v : viewers) idr |= v->want_idr.exchange(false);   // a new viewer or a PLI: everyone gets a keyframe
        if (hls && g_hls.want_idr((uint64_t)((t - t0) * 90000.0))) idr = true;   // each HLS segment opens with an IDR
        if (idr) enc->ForceIntraFrame(true);
        SSourcePicture pic; memset(&pic, 0, sizeof pic);
        pic.iColorFormat = videoFormatI420; pic.iPicWidth = W; pic.iPicHeight = H;
        pic.iStride[0] = W; pic.iStride[1] = pic.iStride[2] = W / 2;
        pic.pData[0] = Y; pic.pData[1] = U; pic.pData[2] = V;
        pic.uiTimeStamp = (long long)((t - t0) * 1000);
        SFrameBSInfo info; memset(&info, 0, sizeof info);
        if (enc->EncodeFrame(&pic, &info) != cmResultSuccess || info.eFrameType == videoFrameTypeSkip) continue;
        uint32_t ts = (uint32_t)((t - t0) * 90000.0);
        std::vector<std::pair<const uint8_t *, size_t>> nals;
        for (int i = 0; i < info.iLayerNum; i++) {
            SLayerBSInfo &L = info.sLayerInfo[i];
            const uint8_t *p = L.pBsBuf;
            for (int j = 0; j < L.iNalCount; j++) {
                size_t len = (size_t)L.pNalLengthInByte[j]; const uint8_t *n = p;
                size_t sc = (len > 4 && !n[0] && !n[1] && !n[2] && n[3] == 1) ? 4 : (len > 3 && !n[0] && !n[1] && n[2] == 1) ? 3 : 0;
                nals.push_back({ n + sc, len - sc });
                p += len;
            }
        }
        for (auto &v : viewers)
            for (size_t k = 0; k < nals.size(); k++) send_nal(v.get(), nals[k].first, nals[k].second, k + 1 == nals.size(), ts);
        if (hls) g_hls.video(nals, ts, info.eFrameType == videoFrameTypeIDR, W, H);
        frames++;
        if (t - last_stat >= 10) {
            if (!viewers.empty())
                logf("sent %ld frames to %zu viewer(s), %.0f kbps each%s", frames, viewers.size(),
                     viewers[0]->sent_bytes * 8 / 1000.0 / (t - last_stat), hls ? " + HLS" : "");
            else logf("encoded %ld frames for HLS", frames);
            for (auto &v : viewers) v->sent_bytes = 0;
            last_stat = t;
        }
    }
    if (enc) { enc->Uninitialize(); WelsDestroySVCEncoder(enc); }
}

// Audio: the desk microphone (ear.py forwards its 16 kHz capture) → Opus 20 ms frames → RTP.
// Runs one priority above the video encoder: a late video frame is fine, a gap in the voice is not.
static void audio_loop() {
    set_rt(g_audio_prio);
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    sockaddr_in sa; memset(&sa, 0, sizeof sa);
    sa.sin_family = AF_INET; sa.sin_port = htons(g_audio_port); inet_pton(AF_INET, "127.0.0.1", &sa.sin_addr);
    if (bind(fd, (sockaddr *)&sa, sizeof sa)) { logf("audio: cannot bind 127.0.0.1:%d", g_audio_port); return; }
    timeval tv{0, 300000}; setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    int e = 0;
    OpusEncoder *enc = opus_encoder_create(16000, 1, OPUS_APPLICATION_VOIP, &e);
    if (!enc) { logf("opus: %s", opus_strerror(e)); return; }
    opus_encoder_ctl(enc, OPUS_SET_BITRATE(24000));
    opus_encoder_ctl(enc, OPUS_SET_COMPLEXITY(5));
    opus_encoder_ctl(enc, OPUS_SET_INBAND_FEC(1));
    opus_encoder_ctl(enc, OPUS_SET_PACKET_LOSS_PERC(5));
    logf("audio: Opus 16 kHz mono 24 kbps from 127.0.0.1:%d, prio %d", g_audio_port, g_audio_prio);
    std::vector<int16_t> pcm; uint32_t ts = 0; double last_sent = 0, last_log = 0; bool marker = true;
    float gain = 4, env = 0; int peak_in = 0, peak_out = 0;
    int16_t buf[8192];
    while (!g_quit) {
        ssize_t n = recv(fd, buf, sizeof buf, 0);
        if (n <= 0) continue;
        auto viewers = live_sessions();
        viewers.erase(std::remove_if(viewers.begin(), viewers.end(), [](auto &v) { return v->a.pt < 0; }), viewers.end());
        bool hls = g_hls.active(now_s());
        if (viewers.empty() && !hls) { pcm.clear(); continue; }
        // AGC: the desk mic is quiet (peaks of a few hundred). Track the loudness and lift it toward
        // ~1/3 of full scale, at most x24, never clipping.
        for (ssize_t i = 0; i < n / 2; i++) {
            float x = buf[i], a = fabsf(x);
            env = a > env ? a : env * 0.9995f;      // fast attack, ~0.1 s release at 16 kHz
            float want = env > 30 ? 10000.0f / env : 24.0f;
            if (want > 24) want = 24;
            gain += (want - gain) * (want < gain ? 0.01f : 0.0005f);
            float y = x * gain;
            if (y > 32000) y = 32000; if (y < -32000) y = -32000;
            if (a > peak_in) peak_in = (int)a;
            if (fabsf(y) > peak_out) peak_out = (int)fabsf(y);
            buf[i] = (int16_t)y;
        }
        if (now_s() - last_log > 10) {
            if (g_verbose) logf("audio: peak in %d out %d, gain %.1f", peak_in, peak_out, gain);
            last_log = now_s(); peak_in = peak_out = 0;
        }
        pcm.insert(pcm.end(), buf, buf + n / 2);
        while (pcm.size() >= 320) {                // 20 ms at 16 kHz
            double t = now_s();
            uint32_t wall = (uint32_t)((t - g_t0) * 48000.0);
            if (t - last_sent > 0.3 || (int32_t)(wall - ts) > 48000 / 5 || (int32_t)(ts - wall) > 48000 / 5) {
                ts = wall - wall % 960; marker = true;   // after a gap: realign with the video clock
            }
            uint8_t out[400];
            int k = opus_encode(enc, pcm.data(), 320, out, sizeof out);
            pcm.erase(pcm.begin(), pcm.begin() + 320);
            if (k > 0) for (auto &v : viewers) send_rtp(v.get(), v->a, out, (size_t)k, marker, ts);
            if (k > 0 && hls) g_hls.audio(out, (size_t)k, ts);
            marker = false; ts += 960; last_sent = t;      // RTP clock for Opus is always 48 kHz
        }
    }
    opus_encoder_destroy(enc); close(fd);
}

// RTCP sender reports: map each RTP clock to wall time so the browser can line up voice and picture.
static void send_sr(Session *s, Stream &st, double clock) {
    if (st.pt < 0 || !st.pkts) return;
    uint8_t p[28 + SRTP_MAX_SRTCP_TRAILER_LEN];
    timespec rt; clock_gettime(CLOCK_REALTIME, &rt);
    uint32_t ntp_s = (uint32_t)(rt.tv_sec + 2208988800UL), ntp_f = (uint32_t)((double)rt.tv_nsec / 1e9 * 4294967296.0);
    uint32_t rtp = (uint32_t)((now_s() - g_t0) * clock);
    uint32_t w[7] = { st.ssrc, ntp_s, ntp_f, rtp, st.pkts, st.octets, 0 };
    p[0] = 0x80; p[1] = 200; p[2] = 0; p[3] = 6;
    for (int i = 0; i < 6; i++) { p[4 + i * 4] = w[i] >> 24; p[5 + i * 4] = w[i] >> 16; p[6 + i * 4] = w[i] >> 8; p[7 + i * 4] = w[i]; }
    int len = 28;
    std::lock_guard<std::mutex> l(s->m);
    if (!s->srtp_ready || s->dead) return;
    if (srtp_protect_rtcp(s->tx, p, &len) == srtp_err_status_ok) juice_send(s->agent, (const char *)p, (size_t)len);
}

// DTLS retransmission timer and session housekeeping.
static void timer_loop() {
    double last_sr = 0;
    while (!g_quit) {
        usleep(50000);
        std::vector<std::shared_ptr<Session>> all;
        { std::lock_guard<std::mutex> l(g_sm); all = g_sess; }
        bool sr = now_s() - last_sr >= 1.0;
        if (sr) last_sr = now_s();
        for (auto &s : all) {
        {
            std::lock_guard<std::mutex> l(s->m);
            if (s->ssl && !s->dtls_done && !s->dead) DTLSv1_handle_timeout(s->ssl);
        }
        if (s->srtp_ready && sr) { send_sr(s.get(), s->v, 90000.0); send_sr(s.get(), s->a, 48000.0); }
        if (s->dead || (!s->srtp_ready && now_s() - s->created > 30)) {
            logf("viewer closed");
            outf("R closed");
            { std::lock_guard<std::mutex> l(g_sm); g_sess.erase(std::remove(g_sess.begin(), g_sess.end(), s), g_sess.end()); }
            destroy(s);
        }
        }
    }
}

// ---------------------------------------------------------------- HTTP (WHEP)
static const char *TEST_PAGE =
    "<!doctype html><meta name=viewport content='width=device-width'><title>tsukue_rtc</title>"
    "<body style='margin:0;background:#111;color:#ccc;font:14px sans-serif'>"
    "<video id=v autoplay playsinline muted controls style='width:100%;background:#000'></video>"
    "<pre id=log style='padding:8px'></pre><script>"
    "const log=m=>document.getElementById('log').textContent+=m+'\\n';"
    "(async()=>{const pc=new RTCPeerConnection();pc.addTransceiver('video',{direction:'recvonly'});pc.addTransceiver('audio',{direction:'recvonly'});"
    "pc.ontrack=e=>{v.srcObject=e.streams[0]||new MediaStream([e.track]);log('track')};"
    "pc.oniceconnectionstatechange=()=>log('ice '+pc.iceConnectionState);"
    "pc.onconnectionstatechange=()=>log('pc '+pc.connectionState);"
    "await pc.setLocalDescription(await pc.createOffer());"
    "await new Promise(r=>{if(pc.iceGatheringState=='complete')return r();"
    "pc.onicegatheringstatechange=()=>pc.iceGatheringState=='complete'&&r();setTimeout(r,1500)});"
    "const t0=performance.now();const res=await fetch('whep',{method:'POST',headers:{'Content-Type':'application/sdp'},body:pc.localDescription.sdp});"
    "if(!res.ok){log('whep '+res.status+' '+await res.text());return}"
    "await pc.setRemoteDescription({type:'answer',sdp:await res.text()});log('answer in '+Math.round(performance.now()-t0)+' ms');"
    "setInterval(async()=>{(await pc.getStats()).forEach(s=>{if(s.type=='inbound-rtp'&&s.kind=='video')"
    "document.title=s.framesDecoded+' frames, '+(s.framesPerSecond||0)+' fps'})},1000)})();"
    "</script>";

static void reply(int fd, const char *status, const char *ctype, const std::string &body, const char *extra = "") {
    std::string h = std::string("HTTP/1.1 ") + status + "\r\nContent-Type: " + ctype +
                    "\r\nContent-Length: " + std::to_string(body.size()) + "\r\nCache-Control: no-store\r\n" + extra +
                    "Connection: close\r\n\r\n";
    h += body;
    for (size_t off = 0; off < h.size();) { ssize_t k = write(fd, h.data() + off, h.size() - off); if (k <= 0) break; off += k; }
}

static void http_client(int fd) {
    std::string req; char buf[4096]; size_t hend = std::string::npos; size_t clen = 0;
    timeval tv{5, 0}; setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    while (true) {
        ssize_t k = read(fd, buf, sizeof buf);
        if (k <= 0) break;
        req.append(buf, k);
        if (hend == std::string::npos && (hend = req.find("\r\n\r\n")) != std::string::npos) {
            std::string lower = req.substr(0, hend);
            for (auto &c : lower) c = (char)tolower(c);
            size_t p = lower.find("content-length:");
            if (p != std::string::npos) clen = strtoul(lower.c_str() + p + 15, nullptr, 10);
        }
        if (hend != std::string::npos && req.size() >= hend + 4 + clen) break;
        if (req.size() > 65536) break;
    }
    if (hend == std::string::npos) { close(fd); return; }
    std::string method = req.substr(0, req.find(' '));
    size_t ps = req.find(' ') + 1; std::string path = req.substr(ps, req.find(' ', ps) - ps);
    std::string body = req.substr(hend + 4);
    if (method == "GET" && path == "/" && g_test_page) reply(fd, "200 OK", "text/html; charset=utf-8", TEST_PAGE);
    else if (method == "GET" && path.compare(0, 5, "/hls/") == 0) {   // HLS: playlist, init segment, media segments
        g_hls.touch(now_s());
        std::string name = path.substr(5), out, ctype;
        if (name.find('?') != std::string::npos) name = name.substr(0, name.find('?'));
        if (g_hls.get(name, out, ctype)) reply(fd, "200 OK", ctype.c_str(), out);
        else reply(fd, "404 Not Found", "text/plain", "not yet\n");
    }
    else if (method == "POST" && path == "/whep") {
        if (!W) { reply(fd, "503 Service Unavailable", "text/plain", "no camera frames yet\n"); close(fd); return; }
        std::shared_ptr<Session> old;
        {
            std::lock_guard<std::mutex> l(g_sm);         // full: the oldest viewer makes room
            if (g_sess.size() >= MAX_VIEWERS) { old = g_sess.front(); g_sess.erase(g_sess.begin()); }
        }
        destroy(old);
        std::string answer, err;
        auto s = new_session(body, answer, err);
        if (!s) { logf("offer rejected: %s", err.c_str()); reply(fd, "400 Bad Request", "text/plain", err + "\n"); close(fd); return; }
        size_t nv;
        { std::lock_guard<std::mutex> l(g_sm); g_sess.push_back(s); nv = g_sess.size(); }
        outf("R offer"); logf("viewer %zu of %zu", nv, MAX_VIEWERS);
        reply(fd, "201 Created", "application/sdp", answer, "Location: whep/session\r\n");
    } else if (method == "DELETE") {
        std::vector<std::shared_ptr<Session>> all;
        { std::lock_guard<std::mutex> l(g_sm); all.swap(g_sess); }
        for (auto &o : all) destroy(o);
        outf("R closed");
        reply(fd, "200 OK", "text/plain", "bye\n");
    } else reply(fd, "404 Not Found", "text/plain", "not found\n");
    close(fd);
}

static void on_signal(int) { g_quit = true; }

int main(int argc, char **argv) {
    int c;
    while ((c = getopt(argc, argv, "p:l:r:b:P:T:HvJ:j:a:")) != -1) {
        switch (c) {
        case 'p': g_port = atoi(optarg); break;
        case 'l': g_bind = optarg; break;
        case 'r': g_fps = atoi(optarg); if (g_fps < 1) g_fps = 1; if (g_fps > 30) g_fps = 30; break;
        case 'b': g_kbps = atoi(optarg); break;
        case 'P': g_prio = atoi(optarg); break;
        case 'T': if (sscanf(optarg, "%dx%d", &g_test_w, &g_test_h) != 2) g_test_w = 0; break;
        case 'H': g_test_page = 1; break;
        case 'v': g_verbose++; break;
        case 'J': g_jpeg_path = optarg; break;
        case 'a': g_audio_port = atoi(optarg); break;
        case 'j': g_jpeg_fps = atof(optarg); if (g_jpeg_fps <= 0) g_jpeg_fps = 1; break;
        default:
            fprintf(stderr, "usage: usbcam -y | tsukue_rtc [-p port] [-l bind] [-r fps] [-b kbps] [-P prio] [-T WxH] [-H] [-J jpeg -j fps] [-a audio_port] [-v]\n");
            return 1;
        }
    }
    signal(SIGPIPE, SIG_IGN); signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    juice_set_log_level(g_verbose > 1 ? JUICE_LOG_LEVEL_DEBUG : JUICE_LOG_LEVEL_WARN);
    if (srtp_init() != srtp_err_status_ok) { logf("srtp_init failed"); return 1; }
    g_bio_meth = BIO_meth_new(BIO_TYPE_SOURCE_SINK | BIO_get_new_index(), "juice-dgram");
    BIO_meth_set_write(g_bio_meth, bio_write); BIO_meth_set_ctrl(g_bio_meth, bio_ctrl); BIO_meth_set_create(g_bio_meth, bio_create);
    if (!make_identity()) { logf("could not create the DTLS certificate"); return 1; }

    int ls = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    sockaddr_in sa; memset(&sa, 0, sizeof sa);
    sa.sin_family = AF_INET; sa.sin_port = htons(g_port); inet_pton(AF_INET, g_bind.c_str(), &sa.sin_addr);
    if (bind(ls, (sockaddr *)&sa, sizeof sa) || listen(ls, 8)) { logf("cannot listen on %s:%d: %s", g_bind.c_str(), g_port, strerror(errno)); return 1; }
    logf("WHEP on http://%s:%d/whep  (fingerprint %.23s…)", g_bind.c_str(), g_port, g_fingerprint.c_str());

    std::thread src(g_test_w ? test_source : stdin_reader);
    std::thread enc(encoder_loop), tim(timer_loop), aud(audio_loop);
    std::thread jpg;
    if (!g_jpeg_path.empty()) jpg = std::thread(jpeg_loop);
    while (!g_quit) {
        fd_set rf; FD_ZERO(&rf); FD_SET(ls, &rf);
        timeval tv{0, 300000};
        if (select(ls + 1, &rf, nullptr, nullptr, &tv) <= 0) continue;
        int fd = accept(ls, nullptr, nullptr);
        if (fd >= 0) http_client(fd);
    }
    g_fcv.notify_all();
    { std::vector<std::shared_ptr<Session>> all; { std::lock_guard<std::mutex> l(g_sm); all.swap(g_sess); } for (auto &o : all) destroy(o); }
    enc.join(); tim.join(); aud.join();
    if (jpg.joinable()) jpg.join();
    src.detach();                                    // may be blocked in fread on stdin
    return 0;
}
