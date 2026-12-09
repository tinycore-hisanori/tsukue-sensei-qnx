/* usbcam: grab a JPEG still from a USB Video Class (UVC) webcam on QNX 8 with libusbdi.
 *
 * The camera streams Motion-JPEG over an isochronous endpoint. We negotiate the format with
 * PROBE/COMMIT, turn on the streaming alternate, collect the payloads of one frame and write
 * it as a .jpg (the standard Huffman tables are added when the camera leaves them out).
 *
 *   usbcam -d                       dump the video formats and frame sizes
 *   usbcam [-f FRAME] [-s SKIP] -o FILE
 *                                   save one frame (after SKIP frames, so exposure can settle)
 *   usbcam -w [-W THR]               watch mode: stream 320x240 YUYV and print one motion line per
 *                                   0.5 s to stdout: "M <changed per-mille> <mean brightness>"
 *   usbcam -m FILE [-r FPS] [-f FRAME]  live mode: keep FILE = the newest JPEG (atomic rename) FPS times a
 *                                   second and print "J <bytes>" per frame (for a live view)
 *   usbcam -y [-r FPS] [-f FRAME]  raw mode: stream YUY2 frames to stdout for an encoder: one text line
 *                                   "Y <w> <h>\n", then w*h*2 bytes per frame (newest frame wins)
 *   usbcam -Y [-r FPS] [-f FRAME]  MJPEG to stdout: "J <w> <h>\n", then per frame a 4-byte little-endian
 *                                   length and the JPEG (Huffman tables added); light on the USB bus
 *   options: -v VID -p PID (hex, default 1224 2a25)  -V verbose
 *            -f frame index of the MJPEG format (see -d; default: 640x480 if offered)
 *            -s frames to skip first (default 20)  -n count: save COUNT frames as FILE-1.jpg ...
 *
 * Build: qcc -Vgcc_ntoaarch64le -O2 -Wall -o usbcam usbcam.c -lusbdi
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <errno.h>
#include <signal.h>
#include <pthread.h>
#include <time.h>
#include <fcntl.h>
#include <sys/usbdi.h>

static uint32_t vid = 0x1224, pid = 0x2a25;     /* -v/-p: the desk camera (Jieli UVC) */
static volatile const char *stage = "start";
static struct usbd_connection *conn;
static struct usbd_device *dev;
static usbd_device_instance_t inst;
static int have_dev, verbose;
static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
static volatile sig_atomic_t stop;

static void insertion(struct usbd_connection *c, usbd_device_instance_t *in)
{
    (void)c;
    pthread_mutex_lock(&mtx);
    /* with wildcards we see every device: keep the first one that has a video interface (checked later) */
    if (!have_dev) { inst = *in; have_dev = 1; pthread_cond_signal(&cv); }
    pthread_mutex_unlock(&mtx);
}
static void removal(struct usbd_connection *c, usbd_device_instance_t *in) { (void)c; (void)in; stop = 1; }
static void on_sig(int s) { (void)s; stop = 1; }
static void on_alarm(int s)
{
    (void)s;
    char m[160];
    int n = snprintf(m, sizeof m, "usbcam: timed out at stage '%s'\n", (const char *)stage);
    write(2, m, n);
    _exit(4);
}

/* ---------- descriptors ---------- */
static uint8_t cfgbuf[8192];
static int cfglen;
static int bcd_uvc = 0x0100;
static int vc_if = -1, vs_if = -1;
static int mjpeg_fmt = -1, yuy_fmt = -1;        /* bFormatIndex of MJPEG / uncompressed YUY2 */
typedef struct { int fmt, idx, w, h; uint32_t interval; int nival; uint32_t ival[12]; } frame_t;
static frame_t frames[16];
static int nframes;
typedef struct { int alt, ep, maxp; } salt_t; /* streaming alternates with an iso IN endpoint */
static salt_t salts[16];
static int nsalts;

static int read_config(void)
{
    int rt = USB_DIRECTION_HOST | USB_TYPE_STANDARD | USB_RECIPIENT_DEVICE;
    int r = usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, 9);
    if (r != EOK) { fprintf(stderr, "usbcam: get config header: %s\n", strerror(r)); return -1; }
    cfglen = cfgbuf[2] | (cfgbuf[3] << 8);
    if (cfglen > (int)sizeof cfgbuf) cfglen = sizeof cfgbuf;
    r = usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, cfglen);
    if (r != EOK) { fprintf(stderr, "usbcam: get config: %s\n", strerror(r)); return -1; }
    return 0;
}

static void parse_config(int print)
{
    int cur_if = -1, cur_alt = 0, cls = 0, sub = 0, in_mjpeg = 0;
    for (int o = 0; o + 2 <= cfglen && cfgbuf[o] >= 2; o += cfgbuf[o]) {
        uint8_t *d = cfgbuf + o, len = d[0], type = d[1];
        if (type == USB_DESC_INTERFACE) {
            cur_if = d[2]; cur_alt = d[3]; cls = d[5]; sub = d[6];
            if (cls == 14 && sub == 1 && vc_if < 0) vc_if = cur_if;
            if (cls == 14 && sub == 2 && vs_if < 0) vs_if = cur_if;
            if (print && cls == 14) printf("Interface %d alt %d  %s\n", cur_if, cur_alt, sub == 1 ? "video control" : "video streaming");
        } else if (type == USB_DESC_ENDPOINT && cls == 14 && sub == 2 && cur_if == vs_if) {
            int addr = d[2], attr = d[3], w = d[4] | (d[5] << 8);
            int maxp = (w & 0x7ff) * (1 + ((w >> 11) & 3));
            if ((addr & 0x80) && (attr & 3) == 1 && nsalts < 16) {
                salts[nsalts].alt = cur_alt; salts[nsalts].ep = addr; salts[nsalts].maxp = maxp; nsalts++;
                if (print) printf("  alt %d: iso IN 0x%02x, %d bytes per microframe\n", cur_alt, addr, maxp);
            }
        } else if (type == 0x24 && cls == 14) {
            if (sub == 1 && d[2] == 0x01 && len >= 5) bcd_uvc = d[3] | (d[4] << 8);
            if (sub != 2) continue;
            if (d[2] == 0x06 && len >= 11) {          /* VS_FORMAT_MJPEG */
                in_mjpeg = 1; mjpeg_fmt = d[3];
                if (print) printf("  format %d: MJPEG, %d frame sizes\n", d[3], d[4]);
            } else if (d[2] == 0x04 || d[2] == 0x10) { /* uncompressed (YUY2 for watch mode) / frame-based */
                in_mjpeg = d[2] == 0x04 ? 2 : 0;
                if (d[2] == 0x04 && yuy_fmt < 0) yuy_fmt = d[3];
                if (print) printf("  format %d: %s\n", d[3], d[2] == 0x04 ? "uncompressed YUY2 (watch mode)" : "frame based (not used)");
            } else if ((d[2] == 0x07 && in_mjpeg == 1) || (d[2] == 0x05 && in_mjpeg == 2)) {
                if (len < 26 || nframes >= 16) continue;
                frame_t *f = &frames[nframes++];
                f->fmt = in_mjpeg == 1 ? mjpeg_fmt : yuy_fmt;
                f->idx = d[3]; f->w = d[5] | d[6] << 8; f->h = d[7] | d[8] << 8;
                f->interval = d[21] | d[22] << 8 | d[23] << 16 | (uint32_t)d[24] << 24;
                f->nival = 0;
                for (int k = 0; k < d[25] && k < 12 && 26 + 4 * k + 3 < len; k++)   /* discrete frame intervals */
                    f->ival[f->nival++] = d[26 + 4 * k] | d[27 + 4 * k] << 8 | d[28 + 4 * k] << 16 | (uint32_t)d[29 + 4 * k] << 24;
                if (print) {
                    printf("    frame %d: %dx%d, %.0f fps", f->idx, f->w, f->h, f->interval ? 1e7 / f->interval : 0);
                    for (int k = 0; k < f->nival; k++) printf("%s%.0f", k ? "/" : " (", 1e7 / f->ival[k]);
                    printf("%s\n", f->nival ? " fps)" : "");
                }
            }
        }
    }
}

/* ---------- class requests on the streaming interface ---------- */
static struct usbd_pipe *ctrl;

static int vs_req(int dir_in, int req, int sel, uint8_t *data, int len)
{
    struct usbd_urb *urb = usbd_alloc_urb(NULL);
    uint8_t *b = usbd_alloc(len);
    if (!dir_in) memcpy(b, data, len); else memset(b, 0, len);
    usbd_setup_vendor(urb, dir_in ? URB_DIR_IN : URB_DIR_OUT, req, USB_TYPE_CLASS | USB_RECIPIENT_INTERFACE,
                      sel << 8, vs_if, b, len);
    int r = usbd_io(urb, ctrl, NULL, NULL, 1000);
    if (dir_in && r == EOK) memcpy(data, b, len);
    usbd_free(b); usbd_free_urb(urb);
    return r;
}

/* ---------- JPEG helpers ---------- */
/* Standard Huffman tables (ITU T.81 Annex K.3), as one DHT segment. MJPEG cameras often omit it. */
static const uint8_t dc_l_bits[16] = {0,1,5,1,1,1,1,1,1,0,0,0,0,0,0,0};
static const uint8_t dc_c_bits[16] = {0,3,1,1,1,1,1,1,1,1,1,0,0,0,0,0};
static const uint8_t ac_l_bits[16] = {0,2,1,3,3,2,4,3,5,5,4,4,0,0,1,0x7d};
static const uint8_t ac_c_bits[16] = {0,2,1,2,4,4,3,4,7,5,4,4,0,1,2,0x77};
static const uint8_t ac_l_val[162] = {
  0x01,0x02,0x03,0x00,0x04,0x11,0x05,0x12,0x21,0x31,0x41,0x06,0x13,0x51,0x61,0x07,
  0x22,0x71,0x14,0x32,0x81,0x91,0xa1,0x08,0x23,0x42,0xb1,0xc1,0x15,0x52,0xd1,0xf0,
  0x24,0x33,0x62,0x72,0x82,0x09,0x0a,0x16,0x17,0x18,0x19,0x1a,0x25,0x26,0x27,0x28,
  0x29,0x2a,0x34,0x35,0x36,0x37,0x38,0x39,0x3a,0x43,0x44,0x45,0x46,0x47,0x48,0x49,
  0x4a,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5a,0x63,0x64,0x65,0x66,0x67,0x68,0x69,
  0x6a,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7a,0x83,0x84,0x85,0x86,0x87,0x88,0x89,
  0x8a,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9a,0xa2,0xa3,0xa4,0xa5,0xa6,0xa7,
  0xa8,0xa9,0xaa,0xb2,0xb3,0xb4,0xb5,0xb6,0xb7,0xb8,0xb9,0xba,0xc2,0xc3,0xc4,0xc5,
  0xc6,0xc7,0xc8,0xc9,0xca,0xd2,0xd3,0xd4,0xd5,0xd6,0xd7,0xd8,0xd9,0xda,0xe1,0xe2,
  0xe3,0xe4,0xe5,0xe6,0xe7,0xe8,0xe9,0xea,0xf1,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,
  0xf9,0xfa };
static const uint8_t ac_c_val[162] = {
  0x00,0x01,0x02,0x03,0x11,0x04,0x05,0x21,0x31,0x06,0x12,0x41,0x51,0x07,0x61,0x71,
  0x13,0x22,0x32,0x81,0x08,0x14,0x42,0x91,0xa1,0xb1,0xc1,0x09,0x23,0x33,0x52,0xf0,
  0x15,0x62,0x72,0xd1,0x0a,0x16,0x24,0x34,0xe1,0x25,0xf1,0x17,0x18,0x19,0x1a,0x26,
  0x27,0x28,0x29,0x2a,0x35,0x36,0x37,0x38,0x39,0x3a,0x43,0x44,0x45,0x46,0x47,0x48,
  0x49,0x4a,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5a,0x63,0x64,0x65,0x66,0x67,0x68,
  0x69,0x6a,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7a,0x82,0x83,0x84,0x85,0x86,0x87,
  0x88,0x89,0x8a,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9a,0xa2,0xa3,0xa4,0xa5,
  0xa6,0xa7,0xa8,0xa9,0xaa,0xb2,0xb3,0xb4,0xb5,0xb6,0xb7,0xb8,0xb9,0xba,0xc2,0xc3,
  0xc4,0xc5,0xc6,0xc7,0xc8,0xc9,0xca,0xd2,0xd3,0xd4,0xd5,0xd6,0xd7,0xd8,0xd9,0xda,
  0xe2,0xe3,0xe4,0xe5,0xe6,0xe7,0xe8,0xe9,0xea,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,
  0xf9,0xfa };

static int put_table(uint8_t *o, int cls_id, const uint8_t *bits, const uint8_t *val)
{
    int n = 0, cnt = 0;
    o[n++] = cls_id;
    for (int i = 0; i < 16; i++) { o[n++] = bits[i]; cnt += bits[i]; }
    for (int i = 0; i < cnt; i++) o[n++] = val ? val[i] : (uint8_t)i;
    return n;
}

/* Copy a camera MJPEG frame into out, adding the standard Huffman tables if the camera left them
 * out (as UVC cameras do). Returns the new length, 0 if it does not fit. */
static size_t fix_jpeg(const uint8_t *f, size_t n, uint8_t *out, size_t cap)
{
    size_t sos = 0; int has_dht = 0;
    for (size_t i = 2; i + 4 < n; ) {
        if (f[i] != 0xff) { i++; continue; }
        uint8_t m = f[i + 1];
        if (m == 0xc4) has_dht = 1;
        if (m == 0xda) { sos = i; break; }
        if (m == 0xd8 || m == 0x01 || (m >= 0xd0 && m <= 0xd7) || m == 0xff) { i += 2; continue; }
        i += 2 + (f[i + 2] << 8 | f[i + 3]);
    }
    if (has_dht || !sos) { if (n > cap) return 0; memcpy(out, f, n); return n; }
    uint8_t seg[600]; int k = 4;
    k += put_table(seg + k, 0x00, dc_l_bits, NULL);
    k += put_table(seg + k, 0x10, ac_l_bits, ac_l_val);
    k += put_table(seg + k, 0x01, dc_c_bits, NULL);
    k += put_table(seg + k, 0x11, ac_c_bits, ac_c_val);
    seg[0] = 0xff; seg[1] = 0xc4; seg[2] = (k - 2) >> 8; seg[3] = (k - 2) & 0xff;
    if (n + k > cap) return 0;
    memcpy(out, f, sos); memcpy(out + sos, seg, k); memcpy(out + sos + k, f + sos, n - sos);
    return n + k;
}

static int write_jpeg(const char *path, const uint8_t *f, size_t n)
{
    /* is there a DHT before the scan? */
    size_t sos = 0; int has_dht = 0;
    for (size_t i = 2; i + 4 < n; ) {
        if (f[i] != 0xff) { i++; continue; }
        uint8_t m = f[i + 1];
        if (m == 0xc4) has_dht = 1;
        if (m == 0xda) { sos = i; break; }
        if (m == 0xd8 || m == 0x01 || (m >= 0xd0 && m <= 0xd7) || m == 0xff) { i += 2; continue; }
        i += 2 + (f[i + 2] << 8 | f[i + 3]);
    }
    char tmp[512];
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    FILE *fo = fopen(tmp, "wb");
    if (!fo) { perror(tmp); return -1; }
    if (!has_dht && sos) {
        uint8_t seg[600]; int k = 4;
        k += put_table(seg + k, 0x00, dc_l_bits, NULL);
        k += put_table(seg + k, 0x10, ac_l_bits, ac_l_val);
        k += put_table(seg + k, 0x01, dc_c_bits, NULL);
        k += put_table(seg + k, 0x11, ac_c_bits, ac_c_val);
        seg[0] = 0xff; seg[1] = 0xc4; seg[2] = (k - 2) >> 8; seg[3] = (k - 2) & 0xff;
        fwrite(f, 1, sos, fo); fwrite(seg, 1, k, fo); fwrite(f + sos, 1, n - sos, fo);
    } else fwrite(f, 1, n, fo);
    fclose(fo);
    if (rename(tmp, path) != 0) { perror(path); return -1; }
    if (verbose) fprintf(stderr, "usbcam: wrote %s (%zu bytes%s)\n", path, n, has_dht ? "" : ", added DHT");
    return 0;
}

/* ---------- streaming ---------- */
#define MAXURB 8
static int NURB = 4;                           /* -u: URBs in flight (the xHCI ring is small) */
static int NPK = 32;                           /* -k: packets (microframes) per URB */
static struct usbd_pipe *iso;
static int maxp;
typedef struct { struct usbd_urb *urb; uint8_t *buf; usbd_isoch_frame_request_t *fl; } slot_t;
static slot_t slots[MAXURB];
static uint8_t *frame; static size_t flen, fcap;
static int fid = -1, ferr;
static int got, skip = 20, want = 1;
static const char *out;
static long pk_ok, pk_bad, frames_seen;
static FILE *rawf;                             /* -R: dump raw URB buffers for analysis */

static int watch, watch_w, watch_h, yraw;     /* yraw: -y raw YUY2 to stdout */
static int mjraw;                              /* -Y: MJPEG frames to stdout (4-byte length + JPEG) */
#define MJCAP (2u << 20)
static uint8_t *ybuf; static int ypending; static size_t ylen;
static const char *live;                       /* -m: live view file */
static double live_fps = 6; static struct timespec live_t;
static uint8_t prevmap[80 * 60]; static int have_prev;
static int wthr = 12;                          /* -W: luma change that counts as "moved" */
static long acc_changed, acc_n, acc_luma; static struct timespec acc_t0;

/* Watch mode: 8x8 luma blocks, compare with the previous frame, report every 0.5 s. */
static void watch_frame(void)
{
    int bw = watch_w / 8, bh = watch_h / 8, changed = 0; long lsum = 0;
    if (bw > 80) bw = 80; if (bh > 60) bh = 60;
    uint8_t map[80 * 60];
    for (int by = 0; by < bh; by++)
        for (int bx = 0; bx < bw; bx++) {
            int sum = 0;
            for (int y = 0; y < 8; y++) {
                const uint8_t *row = frame + ((size_t)(by * 8 + y) * watch_w + bx * 8) * 2;
                for (int x = 0; x < 8; x++) sum += row[x * 2];          /* YUYV: luma at even bytes */
            }
            int v = sum / 64; map[by * bw + bx] = v; lsum += v;
            if (have_prev && abs(v - prevmap[by * bw + bx]) > wthr) changed++;
        }
    memcpy(prevmap, map, (size_t)bw * bh);
    if (!have_prev) { have_prev = 1; clock_gettime(CLOCK_MONOTONIC, &acc_t0); return; }
    acc_changed += changed * 1000L / (bw * bh); acc_luma += lsum / (bw * bh); acc_n++;
    struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
    if ((now.tv_sec - acc_t0.tv_sec) * 1000 + (now.tv_nsec - acc_t0.tv_nsec) / 1000000 >= 500 && acc_n) {
        printf("M %ld %ld\n", acc_changed / acc_n, acc_luma / acc_n);
        fflush(stdout);
        acc_changed = acc_luma = acc_n = 0; acc_t0 = now;
    }
}

static void finish_frame(void)
{
    if (mjraw) {                               /* hand the newest complete JPEG to the writer */
        if (flen > 4 && frame[0] == 0xff && frame[1] == 0xd8 && !ferr && ++frames_seen > 3 && !ypending) {
            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
            double dt = (now.tv_sec - live_t.tv_sec) + (now.tv_nsec - live_t.tv_nsec) / 1e9;
            if (dt >= 1.0 / live_fps && (ylen = fix_jpeg(frame, flen, ybuf + 4, MJCAP - 4)) > 0) {
                live_t = now;
                uint32_t l = (uint32_t)ylen; memcpy(ybuf, &l, 4); ylen += 4;
                ypending = 1; pthread_cond_signal(&cv);
            }
        }
        flen = 0; ferr = 0; return;
    }
    if (live) {
        if (flen > 4 && frame[0] == 0xff && frame[1] == 0xd8 && !ferr && ++frames_seen > 3) {
            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
            double dt = (now.tv_sec - live_t.tv_sec) + (now.tv_nsec - live_t.tv_nsec) / 1e9;
            if (dt >= 1.0 / live_fps && write_jpeg(live, frame, flen) == 0) {
                live_t = now;
                printf("J %zu\n", flen); fflush(stdout);
            }
        }
        flen = 0; ferr = 0; return;
    }
    if (yraw) {                                /* hand the newest complete frame to the writer */
        if (flen == (size_t)watch_w * watch_h * 2 && !ferr) frames_seen++;
        else if (verbose) { static int shown; if (shown++ < 8) fprintf(stderr, "usbcam: YUY2 frame %zu bytes (want %d), err %d\n", flen, watch_w * watch_h * 2, ferr); }
        if (flen == (size_t)watch_w * watch_h * 2 && !ferr && !ypending) {
            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
            double dt = (now.tv_sec - live_t.tv_sec) + (now.tv_nsec - live_t.tv_nsec) / 1e9;
            if (dt >= 1.0 / live_fps) { live_t = now; memcpy(ybuf, frame, flen); ylen = flen; ypending = 1; pthread_cond_signal(&cv); }
        }
        flen = 0; ferr = 0; return;
    }
    if (watch) {
        if (flen == (size_t)watch_w * watch_h * 2 && !ferr) { frames_seen++; watch_frame(); }
        flen = 0; ferr = 0; return;
    }
    if (flen > 4 && frame[0] == 0xff && frame[1] == 0xd8 && !ferr) {
        frames_seen++;
        if (frames_seen > skip && got < want) {
            char path[512];
            if (want == 1) snprintf(path, sizeof path, "%s", out);
            else {
                const char *dot = strrchr(out, '.');
                int bl = dot ? (int)(dot - out) : (int)strlen(out);
                snprintf(path, sizeof path, "%.*s-%d%s", bl, out, got + 1, dot ? dot : ".jpg");
            }
            if (write_jpeg(path, frame, flen) == 0) got++;
            if (got >= want) stop = 1;
        }
    } else if (verbose && flen) fprintf(stderr, "usbcam: dropped frame (%zu bytes, err %d)\n", flen, ferr);
    flen = 0; ferr = 0;
}

static void add_packet(const uint8_t *p, uint32_t n)
{
    if (n < 2) return;
    uint32_t hl = p[0];
    if (hl < 2 || hl > n) return;
    uint8_t fl = p[1];
    int this_fid = fl & 1;
    if (fid >= 0 && this_fid != fid && flen) finish_frame();      /* new frame started */
    fid = this_fid;
    if (fl & 0x40) ferr = 1;
    uint32_t dl = n - hl;
    if (dl) {
        if (flen + dl > fcap) { fcap = (flen + dl) * 2; frame = realloc(frame, fcap); }
        memcpy(frame + flen, p + hl, dl); flen += dl;
    }
    if (fl & 0x02) finish_frame();                                 /* end of frame */
}

static void submit(int i);
static void iso_done(struct usbd_urb *urb, struct usbd_pipe *p, void *h)
{
    (void)p;
    int i = (int)(intptr_t)h;
    uint32_t st = 0, len = 0;
    usbd_urb_status(urb, &st, &len);
    pthread_mutex_lock(&mtx);
    if (rawf) {
        uint32_t hdr[2 + 2 * 64]; hdr[0] = st; hdr[1] = len;
        for (int k = 0; k < NPK; k++) { hdr[2 + 2 * k] = slots[i].fl[k].frame_len; hdr[3 + 2 * k] = slots[i].fl[k].frame_status; }
        fwrite(hdr, 4, 2 + 2 * NPK, rawf); fwrite(slots[i].buf, 1, NPK * maxp, rawf);
    }
    static int shown;
    if (verbose > 2 && shown < 6) {
        shown++;
        fprintf(stderr, "usbcam: urb %d status 0x%x len %u:", i, st, len);
        for (int k = 0; k < NPK && k < 12; k++) {
            uint8_t *b = slots[i].buf + k * maxp;
            fprintf(stderr, " [%u/0x%x %02x %02x]", slots[i].fl[k].frame_len, slots[i].fl[k].frame_status, b[0], b[1]);
        }
        fprintf(stderr, "\n");
    }
    for (int k = 0; k < NPK; k++) {
        uint32_t n = slots[i].fl[k].frame_len;
        if (n > (uint32_t)maxp) n = maxp;
        if (slots[i].fl[k].frame_status != 0 && n == 0) { pk_bad++; continue; }
        pk_ok++;
        add_packet(slots[i].buf + k * maxp, n);
    }
    pthread_cond_signal(&cv);
    pthread_mutex_unlock(&mtx);
    if (!stop) submit(i);
}

static void submit(int i)
{
    for (int k = 0; k < NPK; k++) { slots[i].fl[k].frame_len = maxp; slots[i].fl[k].frame_status = 0; }
    usbd_setup_isochronous_stream(slots[i].urb, URB_DIR_IN | URB_ISOCH_ASAP, 0, slots[i].buf, NPK * maxp, slots[i].fl, NPK);
    int r = usbd_io(slots[i].urb, iso, iso_done, (void *)(intptr_t)i, USBD_TIME_INFINITY);
    if (r != EOK) { fprintf(stderr, "usbcam: usbd_io: %s\n", strerror(r)); stop = 1; }
}

int main(int argc, char **argv)
{
    int dump = 0, want_frame = -1, c, timeout = 10;
    while ((c = getopt(argc, argv, "dVv:p:f:s:n:o:t:u:k:R:wW:m:r:yY")) != -1) {
        switch (c) {
        case 'd': dump = 1; break;
        case 'V': verbose++; break;
        case 'v': vid = strtoul(optarg, NULL, 16); break;
        case 'p': pid = strtoul(optarg, NULL, 16); break;
        case 'f': want_frame = atoi(optarg); break;
        case 's': skip = atoi(optarg); break;
        case 'n': want = atoi(optarg); if (want < 1) want = 1; break;
        case 'o': out = optarg; break;
        case 't': timeout = atoi(optarg); break;
        case 'w': watch = 1; break;
        case 'y': watch = 1; yraw = 1; break;   /* YUY2 like watch mode, frames go to stdout */
        case 'Y': mjraw = 1; break;             /* MJPEG frames to stdout */
        case 'm': live = optarg; break;
        case 'r': live_fps = atof(optarg); if (live_fps <= 0) live_fps = 1; break;
        case 'W': wthr = atoi(optarg); break;
        case 'R': rawf = fopen(optarg, "wb"); break;
        case 'u': NURB = atoi(optarg); if (NURB < 1) NURB = 1; if (NURB > MAXURB) NURB = MAXURB; break;
        case 'k': NPK = atoi(optarg); if (NPK < 1) NPK = 1; if (NPK > 64) NPK = 64; break;
        default: fprintf(stderr, "usage: usbcam -d | [-f FRAME] [-s SKIP] [-n COUNT] -o FILE.jpg\n"); return 1;
        }
    }
    if (!dump && !out && !watch && !live && !mjraw) { fprintf(stderr, "usbcam: give -d, -w, -m FILE or -o FILE\n"); return 1; }
    signal(SIGINT, on_sig); signal(SIGTERM, on_sig);
    signal(SIGALRM, on_alarm);
    if (!dump) {   /* one usbcam at a time: two clients streaming from the same camera took down io-usb-otg */
        int lk = open("/tmp/usbcam.lock", O_CREAT | O_RDWR, 0666);
        struct flock fl; memset(&fl, 0, sizeof fl); fl.l_type = F_WRLCK; fl.l_whence = SEEK_SET;
        int waited = 0;
        while (lk >= 0 && fcntl(lk, F_SETLK, &fl) != 0 && waited < 150) { usleep(100000); waited++; }
        if (waited >= 150) { fprintf(stderr, "usbcam: camera still busy (another usbcam)\n"); return 2; }
        if (waited && verbose) fprintf(stderr, "usbcam: waited %.1f s for the camera\n", waited / 10.0);
    }
    if (watch || live || mjraw) { signal(SIGPIPE, on_sig); alarm(20); }   /* watch: only guard the start-up */
    else alarm(timeout + 5);                  /* watchdog: never hang the caller */

    /* match by USB class 14 (video) when no VID/PID is given */
    usbd_device_ident_t ident = { vid, pid, USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD };
    usbd_funcs_t funcs = { _USBDI_NFUNCS, insertion, removal, NULL };
    usbd_connect_parm_t parm;
    memset(&parm, 0, sizeof parm);
    parm.vusb = USB_VERSION; parm.vusbd = USBD_VERSION;
    parm.ident = &ident; parm.funcs = &funcs; parm.connect_wait = USBD_CONNECT_WAIT;
    parm.argc = argc; parm.argv = argv;
    parm.evtbufsz = 4096; parm.evtprio = 21;
    stage = "connect";
    int r = usbd_connect(&parm, &conn);
    if (r != EOK) { fprintf(stderr, "usbcam: usbd_connect: %s\n", strerror(r)); return 1; }

    stage = "wait for camera";
    struct timespec to; clock_gettime(CLOCK_REALTIME, &to); to.tv_sec += 5;
    pthread_mutex_lock(&mtx);
    while (!have_dev && pthread_cond_timedwait(&cv, &mtx, &to) != ETIMEDOUT) {}
    pthread_mutex_unlock(&mtx);
    if (!have_dev) { fprintf(stderr, "usbcam: no camera found\n"); usbd_disconnect(conn); return 2; }
    stage = "attach";
    r = usbd_attach(conn, &inst, 0, &dev);
    if (r != EOK) {
        fprintf(stderr, "usbcam: usbd_attach: %s%s\n", strerror(r), r == EBUSY ? " (is the QNX 'sensor' service holding the camera? slay sensor)" : "");
        usbd_disconnect(conn); return 2;
    }
    stage = "read descriptors";
    if (read_config()) {
        fprintf(stderr, "usbcam: device busy (an earlier run was killed?) - resetting it\n");
        usbd_reset_device(dev); sleep(1);
        if (read_config()) { usbd_detach(dev); usbd_disconnect(conn); return 2; }
    }
    parse_config(dump);
    if (dump) {
        printf("UVC %x.%02x, control iface %d, streaming iface %d\n", bcd_uvc >> 8, bcd_uvc & 0xff, vc_if, vs_if);
        usbd_detach(dev); usbd_disconnect(conn); return 0;
    }
    int use_fmt = watch ? yuy_fmt : mjpeg_fmt;
    if (vs_if < 0 || use_fmt < 0 || !nframes || !nsalts) {
        fprintf(stderr, "usbcam: no %s video stream on this device\n", watch ? "YUY2" : "MJPEG"); usbd_detach(dev); usbd_disconnect(conn); return 2;
    }
    frame_t *fr = NULL;
    for (int i = 0; i < nframes; i++) {
        if (frames[i].fmt != use_fmt) continue;
        if (want_frame >= 0 ? frames[i].idx == want_frame
                            : watch ? (!fr || frames[i].w < fr->w) : (frames[i].w == 640 && frames[i].h == 480)) fr = &frames[i];
    }
    if (!fr) for (int i = 0; i < nframes; i++) if (frames[i].fmt == use_fmt) { fr = &frames[i]; break; }
    if (!fr) { fprintf(stderr, "usbcam: no frame size\n"); return 2; }
    watch_w = fr->w; watch_h = fr->h;
    if (yraw || mjraw) {
        ybuf = malloc(mjraw ? MJCAP : (size_t)watch_w * watch_h * 2);
        if (!ybuf) return 1;
        printf("%c %d %d\n", mjraw ? 'J' : 'Y', watch_w, watch_h); fflush(stdout);
    }

    if (inst.iface != (uint32_t)vs_if) {        /* attach owns one interface: take the streaming one */
        usbd_detach(dev);
        inst.iface = vs_if; inst.alternate = 0;
        r = usbd_attach(conn, &inst, 0, &dev);
        if (r != EOK) { fprintf(stderr, "usbcam: attach iface %d: %s\n", vs_if, strerror(r)); return 2; }
    }
    struct usbd_desc_node *node;
    usbd_device_descriptor_t *dd = usbd_device_descriptor(dev, &node);
    if (!dd || usbd_open_pipe(dev, (usbd_descriptors_t *)dd, &ctrl) != EOK) { fprintf(stderr, "usbcam: no control pipe\n"); return 2; }

    stage = "probe/commit";
    /* PROBE / COMMIT: MJPEG, chosen size, its default frame rate */
    int plen = bcd_uvc >= 0x0110 ? 34 : 26;
    uint8_t pr[48]; memset(pr, 0, sizeof pr);
    pr[0] = 1;                                 /* bmHint: keep dwFrameInterval */
    pr[2] = use_fmt; pr[3] = fr->idx;
    uint32_t ival = fr->interval;
    if (yraw && fr->nival) {                   /* raw YUY2 is ~15 MB/s at 640x480/25: ask for the slowest rate */
        for (int k = 0; k < fr->nival; k++)    /* that still gives at least -r FPS, so the iso stream keeps up */
            if (1e7 / fr->ival[k] >= live_fps - 0.5 && fr->ival[k] > ival) ival = fr->ival[k];
        if (verbose) fprintf(stderr, "usbcam: frame interval %.0f fps\n", 1e7 / ival);
    }
    memcpy(pr + 4, &ival, 4);
    if ((r = vs_req(0, 0x01, 0x01, pr, plen)) != EOK) fprintf(stderr, "usbcam: probe set: %s\n", strerror(r));
    if ((r = vs_req(1, 0x81, 0x01, pr, plen)) != EOK) fprintf(stderr, "usbcam: probe get: %s\n", strerror(r));
    uint32_t maxframe = pr[18] | pr[19] << 8 | pr[20] << 16 | (uint32_t)pr[21] << 24;
    uint32_t maxpay = pr[22] | pr[23] << 8 | pr[24] << 16 | (uint32_t)pr[25] << 24;
    if ((r = vs_req(0, 0x01, 0x02, pr, plen)) != EOK) fprintf(stderr, "usbcam: commit: %s\n", strerror(r));
    if (verbose) fprintf(stderr, "usbcam: %dx%d %s, max frame %u, max payload %u\n", fr->w, fr->h, watch ? "YUY2" : "MJPEG", maxframe, maxpay);

    /* smallest alternate that carries the payload */
    salt_t *sa = NULL;
    for (int i = 0; i < nsalts; i++)
        if ((uint32_t)salts[i].maxp >= maxpay && (!sa || salts[i].maxp < sa->maxp)) sa = &salts[i];
    if (!sa) for (int i = 0; i < nsalts; i++) if (!sa || salts[i].maxp > sa->maxp) sa = &salts[i];
    maxp = sa->maxp;
    if ((r = usbd_select_interface(dev, vs_if, sa->alt)) != EOK) { fprintf(stderr, "usbcam: select alt %d: %s\n", sa->alt, strerror(r)); return 2; }
    struct usbd_desc_node *ifn, *epn;
    if (!usbd_interface_descriptor(dev, 1, vs_if, sa->alt, &ifn)) { fprintf(stderr, "usbcam: no interface descriptor\n"); return 2; }
    usbd_descriptors_t *epd = NULL;
    for (int k = 0; k < 8; k++) {           /* QNX lists endpoint 0 first: match by address */
        usbd_descriptors_t *d = usbd_parse_descriptors(dev, ifn, USB_DESC_ENDPOINT, k, &epn);
        if (!d) break;
        if (d->endpoint.bEndpointAddress == sa->ep) { epd = d; break; }
    }
    if (!epd || usbd_open_pipe(dev, epd, &iso) != EOK) { fprintf(stderr, "usbcam: open iso pipe failed\n"); return 2; }
    if (verbose) fprintf(stderr, "usbcam: alt %d ep 0x%02x maxp %d\n", sa->alt, sa->ep, maxp);

    for (int i = 0; i < NURB; i++) {
        slots[i].urb = usbd_alloc_urb(NULL);
        slots[i].buf = usbd_alloc(NPK * maxp);
        usbd_alloc_isochronous_frame_list(NPK, &slots[i].fl);
        if (!slots[i].urb || !slots[i].buf || !slots[i].fl) { fprintf(stderr, "usbcam: out of memory\n"); return 1; }
    }
    stage = "streaming";
    for (int i = 0; i < NURB; i++) submit(i);

    time_t t0 = time(NULL);
    pthread_mutex_lock(&mtx);
    if (watch || live || mjraw) alarm(0);
    while (!stop && (watch || live || mjraw || time(NULL) - t0 < timeout)) {
        struct timespec w; clock_gettime(CLOCK_REALTIME, &w); w.tv_sec += 1;
        pthread_cond_timedwait(&cv, &mtx, &w);
        if ((yraw || mjraw) && ypending) {     /* write outside the lock: the USB callbacks keep running */
            pthread_mutex_unlock(&mtx);
            size_t n = ylen, off = 0;
            while (off < n) { ssize_t k = write(1, ybuf + off, n - off); if (k <= 0) { stop = 1; break; } off += (size_t)k; }
            pthread_mutex_lock(&mtx);
            ypending = 0;
        }
        if (verbose == 2) fprintf(stderr, "usbcam: packets ok %ld bad %ld frames %ld\n", pk_ok, pk_bad, frames_seen);
    }
    pthread_mutex_unlock(&mtx);
    stop = 1;
    stage = "close";
    if (rawf) { pthread_mutex_lock(&mtx); fclose(rawf); rawf = NULL; pthread_mutex_unlock(&mtx); }
    usbd_abort_pipe(iso);
    usleep(50000);
    usbd_close_pipe(iso);
    usbd_select_interface(dev, vs_if, 0);
    usbd_close_pipe(ctrl);
    usbd_detach(dev);
    usbd_disconnect(conn);
    if (!watch && !live && got < want) { fprintf(stderr, "usbcam: got %d of %d frames (packets ok %ld bad %ld, frames %ld)\n", got, want, pk_ok, pk_bad, frames_seen); return 3; }
    return 0;
}
