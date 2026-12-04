/* usbmic: record from a USB Audio Class 1 microphone on QNX 8 without io-snd.
 *
 * QNX's io-snd USB driver rejects some mics (e.g. 0a67:d034 "USB FS AUDIO": it reports a sample
 * rate of 0 and the driver gives up). This tool talks to the mic directly with libusbdi.
 *
 *   usbmic -d                         dump the mic's audio descriptors (formats per alternate)
 *   usbmic -a ALT [-r RATE] [-t SEC] [-o FILE]
 *                                     record from streaming interface alternate ALT and write
 *                                     16 kHz / 16-bit / mono raw PCM to FILE (or stdout)
 *   options: -v VID -p PID (hex, default 0a67 d034)  -i IFACE (default: auto)
 *            -P use plain isochronous transfers (no per-frame list)  -V verbose (-VV per URB)
 *            -n URBs in flight (1-16, default 6)  -T usbd_io timeout in ms (default infinite)
 *            -f frames (packets) per URB (default 8)  -F flags = URB_ISOCH_ASAP only
 *
 * Build: qcc -Vgcc_ntoaarch64le -O2 -Wall -o usbmic usbmic.c -lusbdi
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
#include <sys/usbdi.h>

static int NURB = 6;           /* URBs in flight (-n) */
static uint32_t io_timeout = USBD_TIME_INFINITY;   /* -T ms */
static int NFR = 8;            /* 1 ms frames per URB (-f) */
static int iso_flags_mode;     /* -F: 0 = DIR_IN|ASAP, 1 = ASAP only (as the OpenQNX webcam example) */

static uint32_t vid = 0x0a67, pid = 0xd034;
static struct usbd_connection *conn;
static struct usbd_device *dev;
static usbd_device_instance_t inst;
static int have_dev;
static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
static volatile sig_atomic_t stop;

static void insertion(struct usbd_connection *c, usbd_device_instance_t *in)
{
    (void)c;
    pthread_mutex_lock(&mtx);
    if (!have_dev) { inst = *in; have_dev = 1; pthread_cond_signal(&cv); }
    pthread_mutex_unlock(&mtx);
}
static void removal(struct usbd_connection *c, usbd_device_instance_t *in) { (void)c; (void)in; stop = 1; }
static void on_sig(int s) { (void)s; stop = 1; }

/* ---------- descriptors ---------- */
static uint8_t cfgbuf[4096];
static int cfglen;

static int read_config(void)
{
    int rt = USB_DIRECTION_HOST | USB_TYPE_STANDARD | USB_RECIPIENT_DEVICE;
    int r = usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, 9);
    if (r != EOK) { fprintf(stderr, "usbmic: get config header: %s\n", strerror(r)); return -1; }
    cfglen = cfgbuf[2] | (cfgbuf[3] << 8);
    if (cfglen > (int)sizeof cfgbuf) cfglen = sizeof cfgbuf;
    r = usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, cfglen);
    if (r != EOK) { fprintf(stderr, "usbmic: get config: %s\n", strerror(r)); return -1; }
    return 0;
}

typedef struct { int iface, alt, ep, maxp, ch, subframe, bits; uint32_t rates[8]; int nrates; } alt_info_t;
static alt_info_t alts[32];
static int nalts;

/* Walk the configuration: find audio streaming alternates with an isochronous IN endpoint. */
static void parse_config(int print)
{
    int cur_if = -1, cur_alt = 0, cur_sub = 0;
    alt_info_t *a = NULL;
    for (int o = 0; o + 2 <= cfglen && cfgbuf[o] >= 2; o += cfgbuf[o]) {
        uint8_t *d = cfgbuf + o, len = d[0], type = d[1];
        if (type == USB_DESC_INTERFACE) {
            cur_if = d[2]; cur_alt = d[3]; cur_sub = d[6];
            a = NULL;
            if (d[5] == 1 && cur_sub == 2 && d[4] > 0 && nalts < 32) {
                a = &alts[nalts++];
                memset(a, 0, sizeof *a);
                a->iface = cur_if; a->alt = cur_alt;
            }
            if (print) printf("Interface %d alt %d  class %d sub %d  endpoints %d\n", cur_if, cur_alt, d[5], cur_sub, d[4]);
        } else if (type == USB_DESC_ENDPOINT) {
            int addr = d[2], attr = d[3], maxp = (d[4] | (d[5] << 8)) & 0x7ff;
            if (print) printf("  endpoint 0x%02x attr 0x%02x maxpacket %d interval %d\n", addr, attr, maxp, d[6]);
            if (a && (addr & 0x80) && (attr & 3) == 1) { a->ep = addr; a->maxp = maxp; }
        } else if (type == 0x24 && cur_sub == 2 && len >= 8 && d[2] == 0x02) {   /* CS_INTERFACE FORMAT_TYPE */
            int n = d[7];
            if (a) { a->ch = d[4]; a->subframe = d[5]; a->bits = d[6]; }
            if (print) printf("  format type %d: %d ch, %d bytes/sample, %d bits, rates:", d[3], d[4], d[5], d[6]);
            if (n == 0 && len >= 14) {      /* continuous range */
                uint32_t lo = d[8] | d[9] << 8 | d[10] << 16, hi = d[11] | d[12] << 8 | d[13] << 16;
                if (print) printf(" %u-%u (continuous)", lo, hi);
                if (a) { a->rates[0] = lo; a->rates[1] = hi; a->nrates = 2; }
            }
            for (int i = 0; i < n && 8 + 3 * i + 2 < len; i++) {
                uint32_t r = d[8 + 3 * i] | d[9 + 3 * i] << 8 | d[10 + 3 * i] << 16;
                if (print) printf(" %u", r);
                if (a && a->nrates < 8) a->rates[a->nrates++] = r;
            }
            if (print) printf("\n");
        } else if (type == 0x24 && print) {
            printf("  class-specific subtype 0x%02x (%d bytes):", d[2], len);
            for (int i = 0; i < len; i++) printf(" %02x", d[i]);
            printf("\n");
        }
    }
}

/* ---------- capture ---------- */
static uint8_t ring[1 << 20];          /* raw bytes from the mic */
static size_t rhead, rtail;
static struct usbd_pipe *iso;
static int maxp;
typedef struct { struct usbd_urb *urb; uint8_t *buf; usbd_isoch_frame_request_t *fl; } slot_t;
static slot_t slots[16];
static long frames_ok, frames_bad;
static int plain_iso, verbose;
static uint32_t evtbufsz = 4096; static int evtprio = 21;
static int sync_mode;
static int skip_ms = 150;      /* -k: drop the first ms of sound (the mic clicks when it starts) */          /* -S: synchronous usbd_io (no callbacks) in a reader thread */

static void submit(int i);

static void iso_done(struct usbd_urb *urb, struct usbd_pipe *p, void *h)
{
    (void)p;
    int i = (int)(intptr_t)h;
    uint32_t st = 0, len = 0;
    usbd_urb_status(urb, &st, &len);
    if (verbose > 1) fprintf(stderr, "usbmic: done urb %d status 0x%x len %u\n", i, st, len);
    pthread_mutex_lock(&mtx);
    if (plain_iso) {
        if (len > (uint32_t)(NFR * maxp)) len = NFR * maxp;
        for (uint32_t k = 0; k < len; k++) { ring[rhead] = slots[i].buf[k]; rhead = (rhead + 1) % sizeof ring; }
        frames_ok += NFR;
    } else
    for (int f = 0; f < NFR; f++) {
        uint32_t n = slots[i].fl[f].frame_len;
        if (n > (uint32_t)maxp) n = maxp;
        if (slots[i].fl[f].frame_status != 0 && n == 0) { frames_bad++; continue; }
        frames_ok++;
        for (uint32_t k = 0; k < n; k++) {
            ring[rhead] = slots[i].buf[f * maxp + k];
            rhead = (rhead + 1) % sizeof ring;
        }
    }
    pthread_cond_signal(&cv);
    pthread_mutex_unlock(&mtx);
    if (!stop) submit(i);
}

static void submit(int i)
{
    for (int f = 0; f < NFR; f++) { slots[i].fl[f].frame_len = maxp; slots[i].fl[f].frame_status = 0; }
    int r;
    uint32_t fl = iso_flags_mode ? URB_ISOCH_ASAP : (URB_DIR_IN | URB_ISOCH_ASAP | URB_SHORT_XFER_OK);
    if (plain_iso)
        r = usbd_setup_isochronous(slots[i].urb, fl, 0, slots[i].buf, NFR * maxp);
    else
        r = usbd_setup_isochronous_stream(slots[i].urb, URB_DIR_IN | URB_ISOCH_ASAP, 0, slots[i].buf, NFR * maxp, slots[i].fl, NFR);
    if (verbose) fprintf(stderr, "usbmic: setup urb %d -> %d\n", i, r);
    r = usbd_io(slots[i].urb, iso, iso_done, (void *)(intptr_t)i, io_timeout);
    if (verbose) fprintf(stderr, "usbmic: io urb %d -> %d\n", i, r);
    if (r != EOK) { fprintf(stderr, "usbmic: usbd_io: %s\n", strerror(r)); stop = 1; }
}

static volatile int async_hits;
static void async_cb(struct usbd_urb *urb, struct usbd_pipe *p, void *h)
{
    (void)p; (void)h;
    uint32_t st = 0, len = 0;
    usbd_urb_status(urb, &st, &len);
    fprintf(stderr, "usbmic: async callback fired: status 0x%x len %u\n", st, len);
    async_hits++;
}

/* Does the stack deliver completion callbacks to us at all? Try an async GET_DESCRIPTOR(device). */
static void async_selftest(void)
{
    struct usbd_desc_node *node;
    usbd_device_descriptor_t *dd = usbd_device_descriptor(dev, &node);
    struct usbd_pipe *ctrl;
    if (!dd || usbd_open_pipe(dev, (usbd_descriptors_t *)dd, &ctrl) != EOK) { fprintf(stderr, "usbmic: selftest: no control pipe\n"); return; }
    struct usbd_urb *urb = usbd_alloc_urb(NULL);
    uint8_t *b = usbd_alloc(18);
    usbd_setup_vendor(urb, URB_DIR_IN, 0x06 /* GET_DESCRIPTOR */, USB_TYPE_STANDARD | USB_RECIPIENT_DEVICE, 0x0100, 0, b, 18);
    int r = usbd_io(urb, ctrl, async_cb, NULL, 1000);
    fprintf(stderr, "usbmic: selftest usbd_io -> %d\n", r);
    for (int i = 0; i < 20 && !async_hits; i++) usleep(50000);
    fprintf(stderr, "usbmic: selftest: %s\n", async_hits ? "callbacks work" : "NO callback within 1 s");
    usbd_free(b); usbd_free_urb(urb); usbd_close_pipe(ctrl);
}

/* Async test on an interrupt IN endpoint (the mic's HID interface): a timeout must still call us back. */
static void intr_selftest(int iface)
{
    if (inst.iface != (uint32_t)iface) {
        usbd_detach(dev); inst.iface = iface; inst.alternate = 0;
        if (usbd_attach(conn, &inst, 0, &dev) != EOK) { fprintf(stderr, "usbmic: intr: attach iface %d failed\n", iface); return; }
    }
    struct usbd_desc_node *ifn, *epn;
    if (!usbd_interface_descriptor(dev, 1, iface, 0, &ifn)) { fprintf(stderr, "usbmic: intr: no iface\n"); return; }
    usbd_descriptors_t *epd = NULL;
    for (int k = 0; k < 8; k++) {
        usbd_descriptors_t *d = usbd_parse_descriptors(dev, ifn, USB_DESC_ENDPOINT, k, &epn);
        if (!d) break;
        if (d->endpoint.bEndpointAddress & 0x0f) { epd = d; break; }     /* skip endpoint 0 */
    }
    struct usbd_pipe *pp;
    if (!epd || usbd_open_pipe(dev, epd, &pp) != EOK) { fprintf(stderr, "usbmic: intr: open pipe failed\n"); return; }
    fprintf(stderr, "usbmic: intr: endpoint 0x%02x\n", epd->endpoint.bEndpointAddress);
    struct usbd_urb *urb = usbd_alloc_urb(NULL);
    uint8_t *b = usbd_alloc(64);
    usbd_setup_interrupt(urb, URB_DIR_IN | URB_SHORT_XFER_OK, b, 64);
    int r = usbd_io(urb, pp, async_cb, NULL, 500);
    fprintf(stderr, "usbmic: intr usbd_io -> %d (press a button on the mic now)\n", r);
    for (int i = 0; i < 60 && !async_hits; i++) usleep(50000);
    fprintf(stderr, "usbmic: intr: %s\n", async_hits ? "callback fired" : "NO callback within 3 s (timeout was 0.5 s)");
    usbd_abort_pipe(pp); usbd_close_pipe(pp);
}

static void *sync_reader(void *arg)
{
    (void)arg;
    slot_t *sl = &slots[0];
    while (!stop) {
        for (int f = 0; f < NFR; f++) { sl->fl[f].frame_len = maxp; sl->fl[f].frame_status = 0; }
        uint32_t fl = iso_flags_mode ? URB_ISOCH_ASAP : (URB_DIR_IN | URB_ISOCH_ASAP | URB_SHORT_XFER_OK);
        if (plain_iso) usbd_setup_isochronous(sl->urb, fl, 0, sl->buf, NFR * maxp);
        else usbd_setup_isochronous_stream(sl->urb, fl, 0, sl->buf, NFR * maxp, sl->fl, NFR);
        int r = usbd_io(sl->urb, iso, NULL, NULL, 1000);
        uint32_t st = 0, len = 0;
        usbd_urb_status(sl->urb, &st, &len);
        if (verbose > 1) {
            static int shown;
            if (shown++ < 4) {
                fprintf(stderr, "usbmic: sync io -> %d status 0x%x len %u  frames:", r, st, len);
                for (int f = 0; f < NFR; f++) fprintf(stderr, " [%u/0x%x]", sl->fl[f].frame_len, sl->fl[f].frame_status);
                fprintf(stderr, "  bytes:");
                for (int k = 0; k < 16; k++) fprintf(stderr, " %02x", sl->buf[k]);
                fprintf(stderr, "\n");
            }
        }
        if (r != EOK && !len) { usleep(1000); continue; }
        pthread_mutex_lock(&mtx);
        if (plain_iso || !len) {
            if (len > (uint32_t)(NFR * maxp)) len = NFR * maxp;
            for (uint32_t k = 0; k < len; k++) { ring[rhead] = sl->buf[k]; rhead = (rhead + 1) % sizeof ring; }
        } else {
            for (int f = 0; f < NFR; f++) {
                uint32_t n = sl->fl[f].frame_len; if (n > (uint32_t)maxp) n = maxp;
                for (uint32_t k = 0; k < n; k++) { ring[rhead] = sl->buf[f * maxp + k]; rhead = (rhead + 1) % sizeof ring; }
            }
        }
        frames_ok += NFR;
        pthread_cond_signal(&cv);
        pthread_mutex_unlock(&mtx);
    }
    return NULL;
}

static int set_rate(int ep, uint32_t rate)
{
    struct usbd_desc_node *node;
    usbd_device_descriptor_t *dd = usbd_device_descriptor(dev, &node);
    struct usbd_pipe *ctrl;
    if (!dd || usbd_open_pipe(dev, (usbd_descriptors_t *)dd, &ctrl) != EOK) return -1;
    struct usbd_urb *urb = usbd_alloc_urb(NULL);
    uint8_t *b = usbd_alloc(3);
    b[0] = rate & 0xff; b[1] = (rate >> 8) & 0xff; b[2] = (rate >> 16) & 0xff;
    usbd_setup_vendor(urb, URB_DIR_OUT, 0x01 /* SET_CUR */, USB_TYPE_CLASS | USB_RECIPIENT_ENDPOINT,
                      0x0100 /* SAMPLING_FREQ_CONTROL */, ep, b, 3);
    int r = usbd_io(urb, ctrl, NULL, NULL, 1000);
    usbd_free(b); usbd_free_urb(urb); usbd_close_pipe(ctrl);
    return r;
}

int main(int argc, char **argv)
{
    int dump = 0, want_alt = -1, want_if = -1, secs = 0;
    uint32_t want_rate = 0;
    const char *out = NULL;
    int c;
    while ((c = getopt(argc, argv, "da:i:r:t:o:v:p:PVn:T:f:FAE:Q:HSk:")) != -1) {
        switch (c) {
        case 'd': dump = 1; break;
        case 'P': plain_iso = 1; break;
        case 'f': NFR = atoi(optarg); if (NFR < 1) NFR = 1; if (NFR > 64) NFR = 64; break;
        case 'F': iso_flags_mode = 1; break;
        case 'A': dump = 2; break;
        case 'H': dump = 3; break;
        case 'S': sync_mode = 1; break;
        case 'k': skip_ms = atoi(optarg); break;
        case 'E': evtbufsz = strtoul(optarg, NULL, 10); break;
        case 'Q': evtprio = atoi(optarg); break;
        case 'n': NURB = atoi(optarg); if (NURB < 1) NURB = 1; if (NURB > 16) NURB = 16; break;
        case 'T': io_timeout = strtoul(optarg, NULL, 10); break;
        case 'V': verbose++; break;
        case 'a': want_alt = atoi(optarg); break;
        case 'i': want_if = atoi(optarg); break;
        case 'r': want_rate = strtoul(optarg, NULL, 10); break;
        case 't': secs = atoi(optarg); break;
        case 'o': out = optarg; break;
        case 'v': vid = strtoul(optarg, NULL, 16); break;
        case 'p': pid = strtoul(optarg, NULL, 16); break;
        default: fprintf(stderr, "usage: usbmic -d | -a ALT [-r RATE] [-t SEC] [-o FILE]\n"); return 1;
        }
    }
    if (!dump && want_alt < 0) { fprintf(stderr, "usbmic: give -d or -a ALT\n"); return 1; }
    signal(SIGINT, on_sig); signal(SIGTERM, on_sig); signal(SIGPIPE, on_sig);
    if (secs) alarm(secs + 8);            /* watchdog: default SIGALRM ends us if the USB stack hangs */

    usbd_device_ident_t ident = { vid, pid, USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD };
    usbd_funcs_t funcs = { _USBDI_NFUNCS, insertion, removal, NULL };
    usbd_connect_parm_t parm;
    memset(&parm, 0, sizeof parm);
    parm.vusb = USB_VERSION; parm.vusbd = USBD_VERSION;
    parm.ident = &ident; parm.funcs = &funcs; parm.connect_wait = USBD_CONNECT_WAIT;
    parm.argc = argc; parm.argv = argv;
    parm.evtbufsz = evtbufsz;          /* room for completion events (-E) */
    parm.evtprio = (uint8_t)evtprio;   /* priority of the event thread (-Q) */
    int r = usbd_connect(&parm, &conn);
    if (r != EOK) { fprintf(stderr, "usbmic: usbd_connect: %s\n", strerror(r)); return 1; }

    struct timespec to; clock_gettime(CLOCK_REALTIME, &to); to.tv_sec += 5;
    pthread_mutex_lock(&mtx);
    while (!have_dev && pthread_cond_timedwait(&cv, &mtx, &to) != ETIMEDOUT) {}
    pthread_mutex_unlock(&mtx);
    if (!have_dev) { fprintf(stderr, "usbmic: mic %04x:%04x not found\n", vid, pid); usbd_disconnect(conn); return 2; }
    r = usbd_attach(conn, &inst, 0, &dev);
    if (r != EOK) { fprintf(stderr, "usbmic: usbd_attach: %s\n", strerror(r)); usbd_disconnect(conn); return 2; }
    if (read_config()) {
        fprintf(stderr, "usbmic: device busy (an earlier run was killed?) - resetting it\n");
        usbd_reset_device(dev);
        sleep(1);
        if (read_config()) { usbd_detach(dev); usbd_disconnect(conn); return 2; }
    }
    if (dump == 2) { async_selftest(); usbd_detach(dev); usbd_disconnect(conn); return 0; }
    if (dump == 3) { intr_selftest(want_if >= 0 ? want_if : 3); usbd_detach(dev); usbd_disconnect(conn); return 0; }
    parse_config(dump);
    if (dump) {
        printf("\n(attached instance: config %u iface %u alt %u)\ncapture alternates:\n", inst.config, inst.iface, inst.alternate);
        for (int i = 0; i < nalts; i++) {
            alt_info_t *a = &alts[i];
            if (!a->ep) continue;
            printf("  -i %d -a %d : ep 0x%02x max %d, %d ch, %d bytes, %d bits, rates", a->iface, a->alt, a->ep, a->maxp, a->ch, a->subframe, a->bits);
            for (int k = 0; k < a->nrates; k++) printf(" %u", a->rates[k]);
            printf("\n");
        }
        usbd_detach(dev); usbd_disconnect(conn); return 0;
    }

    alt_info_t *a = NULL;
    for (int i = 0; i < nalts; i++)
        if (alts[i].ep && alts[i].alt == want_alt && (want_if < 0 || alts[i].iface == want_if)) { a = &alts[i]; break; }
    if (!a) { fprintf(stderr, "usbmic: no capture alternate %d\n", want_alt); usbd_detach(dev); usbd_disconnect(conn); return 2; }
    uint32_t rate = want_rate ? want_rate : (a->nrates ? a->rates[0] : 48000);
    int ch = a->ch ? a->ch : 1, bps = a->subframe ? a->subframe : 2;
    maxp = a->maxp;

    /* usbd_attach() owns the interface of the instance we were given; re-attach on the mic's
       streaming interface so we may select its alternate setting. */
    if (inst.iface != (uint32_t)a->iface) {
        fprintf(stderr, "usbmic: re-attaching on interface %d (was %u)\n", a->iface, inst.iface);
        usbd_detach(dev);
        inst.iface = a->iface;
        inst.alternate = 0;
        r = usbd_attach(conn, &inst, 0, &dev);
        if (r != EOK) { fprintf(stderr, "usbmic: usbd_attach iface %d: %s\n", a->iface, strerror(r)); return 2; }
    }
    r = usbd_select_interface(dev, a->iface, a->alt);
    if (r != EOK) { fprintf(stderr, "usbmic: select interface %d alt %d: %s\n", a->iface, a->alt, strerror(r)); return 2; }
    struct usbd_desc_node *ifn, *epn;
    if (!usbd_interface_descriptor(dev, 1, a->iface, a->alt, &ifn)) { fprintf(stderr, "usbmic: no interface descriptor\n"); return 2; }
    /* QNX lists the default control endpoint 0 first under every interface: look for our address. */
    usbd_descriptors_t *epd = NULL;
    for (int k = 0; k < 8; k++) {
        usbd_descriptors_t *d = usbd_parse_descriptors(dev, ifn, USB_DESC_ENDPOINT, k, &epn);
        if (!d) break;
        if (d->endpoint.bEndpointAddress == a->ep) { epd = d; break; }
    }
    if (!epd || usbd_open_pipe(dev, epd, &iso) != EOK) { fprintf(stderr, "usbmic: open iso pipe 0x%02x failed\n", a->ep); return 2; }
    if (verbose) fprintf(stderr, "usbmic: iso pipe on endpoint 0x%02x\n", epd->endpoint.bEndpointAddress);
    /* Only ask for a rate when the alternate offers a choice. Mics with one fixed rate per
       alternate STALL this request, and on the Pi 4 hub that STALL jams the endpoint. */
    if (a->nrates > 1 || (want_rate && a->nrates == 0)) {
        if (set_rate(a->ep, rate) != EOK) fprintf(stderr, "usbmic: note: could not set rate (using the mic default)\n");
    }
    fprintf(stderr, "usbmic: recording iface %d alt %d ep 0x%02x, %u Hz, %d ch, %d bytes/sample -> 16 kHz mono\n",
            a->iface, a->alt, a->ep, rate, ch, bps);

    FILE *fo = out ? fopen(out, "wb") : stdout;
    if (!fo) { perror(out); return 1; }
    for (int i = 0; i < NURB; i++) {
        slots[i].urb = usbd_alloc_urb(NULL);
        slots[i].buf = usbd_alloc(NFR * maxp);
        usbd_alloc_isochronous_frame_list(NFR, &slots[i].fl);
        if (!slots[i].urb || !slots[i].buf || !slots[i].fl) { fprintf(stderr, "usbmic: out of memory\n"); return 1; }
    }
    if (sync_mode) { pthread_t th; pthread_create(&th, NULL, sync_reader, NULL); }
    else for (int i = 0; i < NURB; i++) submit(i);

    /* convert: average channels -> mono, then average down to 16 kHz */
    int frame_bytes = ch * bps;
    double step = rate / 16000.0, acc_pos = 0;
    long long acc = 0; int acc_n = 0, peak = 0;
    time_t t0 = time(NULL), tlast = t0;
    uint8_t fr[64];
    int frn = 0;
    while (!stop && (!secs || time(NULL) - t0 < secs)) {
        pthread_mutex_lock(&mtx);
        while (rhead == rtail && !stop) {
            struct timespec w; clock_gettime(CLOCK_REALTIME, &w); w.tv_sec += 1;
            if (pthread_cond_timedwait(&cv, &mtx, &w) == ETIMEDOUT) break;
        }
        size_t h = rhead;
        pthread_mutex_unlock(&mtx);
        while (rtail != h) {
            fr[frn++] = ring[rtail];
            rtail = (rtail + 1) % sizeof ring;
            if (frn < frame_bytes) continue;
            frn = 0;
            long s = 0;
            for (int k = 0; k < ch; k++) {
                uint8_t *p = fr + k * bps;
                int32_t v;
                if (bps == 2) v = (int16_t)(p[0] | p[1] << 8);
                else if (bps == 3) v = ((int32_t)(p[0] << 8 | p[1] << 16 | p[2] << 24)) >> 16;
                else v = ((int32_t)(p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24)) >> 16;
                s += v;
            }
            acc += s / ch; acc_n++;
            acc_pos += 1.0;
            if (acc_pos >= step) {
                acc_pos -= step;
                int16_t o = (int16_t)(acc / acc_n);
                acc = 0; acc_n = 0;
                static long outn;
                if (outn++ < skip_ms * 16L) continue;      /* 16 samples per ms at 16 kHz */
                if (abs(o) > peak) peak = abs(o);
                fwrite(&o, 2, 1, fo);
            }
        }
        fflush(fo);                           /* a reader on a pipe (ear.py) gets the sound right away */
        if (time(NULL) != tlast) {
            tlast = time(NULL);
            fprintf(stderr, "usbmic: level %5d  frames ok %ld bad %ld\n", peak, frames_ok, frames_bad);
            peak = 0;
            fflush(fo);
        }
    }
    stop = 1;
    usbd_abort_pipe(iso);
    usleep(50000);
    if (fo != stdout) fclose(fo);
    usbd_close_pipe(iso);
    usbd_select_interface(dev, a->iface, 0);
    usbd_detach(dev);
    usbd_disconnect(conn);
    return 0;
}
