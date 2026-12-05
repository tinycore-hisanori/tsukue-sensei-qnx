# Codelab: Write a USB webcam driver for QNX 8.0 with libusbdi

**Take photos and detect motion from any UVC webcam on a Raspberry Pi 4, in about 500 lines of C.**

| | |
|---|---|
| Level | Intermediate: you know C and the basics of USB |
| Time | 60–90 minutes |
| Target | Raspberry Pi 4 running the QNX 8.0 (QNX Everywhere) image |
| Host | QNX SDP 8.0 on Windows or Linux (`qcc`) |
| You need | A USB webcam that is a **UVC** device (almost all are), SSH access to the Pi as root |
| Finished code | [`native/usbcam/usbcam.c`](../../native/usbcam/usbcam.c) in this repository (MIT) |

## What you'll build

`usbcam` is a small command-line tool that talks to a USB webcam directly through QNX's USB stack (`libusbdi`):

```sh
usbcam -d                 # list the video formats and frame sizes the camera offers
usbcam -o photo.jpg       # take one 640x480 JPEG
usbcam -f 1 -o big.jpg    # take one JPEG at frame size 1 (often 1920x1080)
usbcam -w                 # watch mode: print how much of the picture moves, twice a second
```

Along the way you'll learn:

- how a USB class driver is structured on QNX (connect → insertion callback → attach → pipes),
- how to read and parse the USB Video Class descriptors,
- how to start a video stream with **PROBE/COMMIT** control requests,
- how to read **high-bandwidth isochronous** transfers with `usbd_setup_isochronous_stream`,
- how to rebuild video frames from UVC payloads, and fix up MJPEG so any decoder can open it,
- four traps we hit on the Pi 4, and how to get out of each one.

We wrote this for a desk tutor robot. It photographs a child's notebook for an AI teacher and uses watch mode to see whether the pencil is moving. The tutorial itself is generic, though.

---

## 1. Before you start: free the camera

QNX 8.0 on the Pi ships with the **sensor service** (`sensor`). Its default configuration contains a `usb_camera` unit that claims every UVC camera as soon as it is plugged in. If another process holds the camera, your `usbd_attach()` fails with `EBUSY`.

Check for it and stop it:

```sh
pidin arg | grep "sensor -U"
slay -f sensor
```

To make this permanent, add `slay -f sensor` to your own start-up script (we call ours from `post_startup.sh`).

> Use `slay -f sensor`, **not** `slay -f slm`, or any other broad name. On the QNX image, system services such as networking and sshd run under a process called `slm`. We killed it once by accident and lost the Pi until a power cycle.

## 2. Look at the camera

Plug the camera in and list the USB devices:

```sh
usb -vv | grep -E "Vendor|Product|Class"
```

Our camera reports `Vendor 0x1224 Product 0x2a25 Class 0xef (Miscellaneous)`. Class `0xEF` with an Interface Association means a **composite** device: video plus a built-in microphone. The video function itself is class 14 (`0x0E`).

## 3. The skeleton: connect, wait for the device, attach

Every libusbdi client follows the same pattern:

1. `usbd_connect()` to the USB stack (`io-usb-otg`), with an ident filter (vendor, product, class…) and callbacks.
2. The stack calls your **insertion** callback for each matching device instance.
3. You `usbd_attach()` to an instance. You now own that interface.

```c
#include <sys/usbdi.h>

static struct usbd_connection *conn;
static struct usbd_device *dev;
static usbd_device_instance_t inst;
static int have_dev;
static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;

static void insertion(struct usbd_connection *c, usbd_device_instance_t *in)
{
    pthread_mutex_lock(&mtx);
    if (!have_dev) { inst = *in; have_dev = 1; pthread_cond_signal(&cv); }
    pthread_mutex_unlock(&mtx);
}
static void removal(struct usbd_connection *c, usbd_device_instance_t *in) { stop = 1; }

usbd_device_ident_t ident = { 0x1224, 0x2a25,          /* vendor, product */
                              USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD, USBD_CONNECT_WILDCARD };
usbd_funcs_t funcs = { _USBDI_NFUNCS, insertion, removal, NULL };
usbd_connect_parm_t parm = { 0 };
parm.vusb = USB_VERSION; parm.vusbd = USBD_VERSION;
parm.ident = &ident; parm.funcs = &funcs;
parm.connect_wait = USBD_CONNECT_WAIT;
parm.argc = argc; parm.argv = argv;
parm.evtbufsz = 4096; parm.evtprio = 21;
usbd_connect(&parm, &conn);
/* ...wait on cv for have_dev, with a timeout... */
usbd_attach(conn, &inst, 0, &dev);
```

Notes:

- **Run as root.** `/dev/usb/io-usb-otg` is `crw-r--r-- root`. As a normal user, `usbd_connect()` just blocks. If an unprivileged service must run the tool, install it setuid root (`chown root:root usbcam && chmod 4755 usbcam`).
- Match by vendor/product. Our first try used wildcards for vendor and product with class 14, and it hung. On a composite camera the device class is `0xEF`, not 14. Filtering by vendor/product worked every time.
- Put a watchdog on your program: `alarm()` plus a `SIGALRM` handler that prints which stage it is in and calls `_exit()`. If a USB call hangs, you'll know where, and the caller is never stuck.

## 4. Read and parse the descriptors

Fetch the whole configuration descriptor in two steps: the 9-byte header first to learn `wTotalLength`, then the whole thing:

```c
int rt = USB_DIRECTION_HOST | USB_TYPE_STANDARD | USB_RECIPIENT_DEVICE;
usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, 9);
cfglen = cfgbuf[2] | (cfgbuf[3] << 8);
usbd_descriptor(dev, 0, USB_DESC_CONFIGURATION, rt, 0, 0, cfgbuf, cfglen);
```

Then walk it descriptor by descriptor (`cfgbuf[o]` is each descriptor's length). The pieces you need:

| Descriptor | How to recognise it | What you take |
|---|---|---|
| Interface | type `0x04`, class 14, subclass 1 | the **VideoControl** interface number |
| Interface | type `0x04`, class 14, subclass 2 | the **VideoStreaming** interface number. Alternates > 0 carry the bandwidth |
| VC header | type `0x24`, subtype `0x01` on the control interface | `bcdUVC` (1.00 → probe length 26; 1.10+ → 34) |
| VS format MJPEG | type `0x24`, subtype `0x06` | `bFormatIndex` |
| VS frame MJPEG | type `0x24`, subtype `0x07` | `bFrameIndex`, width `[5..6]`, height `[7..8]`, default interval `[21..24]` |
| VS format uncompressed | type `0x24`, subtype `0x04` | `bFormatIndex` (YUY2) |
| VS frame uncompressed | type `0x24`, subtype `0x05` | same layout as the MJPEG frame |
| Endpoint | type `0x05` on a streaming alternate | address, and **`wMaxPacketSize` including the multiplier bits** |

The multiplier is the first trap. For high-speed isochronous endpoints, bits 11–12 of `wMaxPacketSize` say how many transactions happen per microframe:

```c
int w = d[4] | (d[5] << 8);
int maxp = (w & 0x7ff) * (1 + ((w >> 11) & 3));    /* 0x1400 -> 1024 * 3 = 3072 bytes */
```

Our camera's only streaming alternate is `0x1400`. If you read it as 1024, every buffer is too small.

What `usbcam -d` prints for our camera:

```
Interface 0 alt 0  video control
Interface 1 alt 0  video streaming
  format 1: MJPEG, 4 frame sizes
    frame 1: 1920x1080, 30 fps
    frame 2: 1280x720, 30 fps
    frame 3: 640x480, 30 fps
    frame 4: 640x320, 30 fps
  format 2: uncompressed YUY2 (watch mode)
Interface 1 alt 1  video streaming
  alt 1: iso IN 0x84, 3072 bytes per microframe
UVC 1.00, control iface 0, streaming iface 1
```

## 5. Own the streaming interface

`usbd_attach()` gives you one interface: the one in the insertion's `inst.iface`. For the stream you need the **VideoStreaming** interface. If you got another one, detach and attach again:

```c
if (inst.iface != vs_if) {
    usbd_detach(dev);
    inst.iface = vs_if; inst.alternate = 0;
    usbd_attach(conn, &inst, 0, &dev);
}
```

Then open the default control pipe. You'll send class requests through it:

```c
struct usbd_desc_node *node;
usbd_device_descriptor_t *dd = usbd_device_descriptor(dev, &node);
usbd_open_pipe(dev, (usbd_descriptors_t *)dd, &ctrl);
```

## 6. Negotiate the stream: PROBE and COMMIT

A UVC camera does not stream until you agree on a format. The exchange always goes:

1. **SET_CUR(PROBE)**: "I'd like format F, frame size N, at this interval."
2. **GET_CUR(PROBE)**: the camera answers with what it will really do, including `dwMaxVideoFrameSize` and `dwMaxPayloadTransferSize`.
3. **SET_CUR(COMMIT)**: "Do that."

These are class requests to the streaming interface. In libusbdi that is `usbd_setup_vendor` with `USB_TYPE_CLASS | USB_RECIPIENT_INTERFACE`:

```c
static int vs_req(int dir_in, int req, int sel, uint8_t *data, int len)
{
    struct usbd_urb *urb = usbd_alloc_urb(NULL);
    uint8_t *b = usbd_alloc(len);                  /* DMA-able memory */
    if (!dir_in) memcpy(b, data, len); else memset(b, 0, len);
    usbd_setup_vendor(urb, dir_in ? URB_DIR_IN : URB_DIR_OUT, req,
                      USB_TYPE_CLASS | USB_RECIPIENT_INTERFACE,
                      sel << 8, vs_if, b, len);    /* wValue = control selector << 8 */
    int r = usbd_io(urb, ctrl, NULL, NULL, 1000);
    if (dir_in && r == EOK) memcpy(data, b, len);
    usbd_free(b); usbd_free_urb(urb);
    return r;
}

uint8_t pr[48] = { 0 };
pr[0] = 1;                       /* bmHint: keep dwFrameInterval */
pr[2] = mjpeg_format_index;
pr[3] = frame_index;
memcpy(pr + 4, &frame_interval, 4);
vs_req(0, 0x01 /*SET_CUR*/, 0x01 /*PROBE*/,  pr, 26);
vs_req(1, 0x81 /*GET_CUR*/, 0x01 /*PROBE*/,  pr, 26);
uint32_t max_payload = pr[22] | pr[23] << 8 | pr[24] << 16 | (uint32_t)pr[25] << 24;
vs_req(0, 0x01 /*SET_CUR*/, 0x02 /*COMMIT*/, pr, 26);
```

Pick the smallest streaming alternate whose `maxp` is at least `max_payload`, then switch to it. Switching the alternate is what starts the bandwidth reservation:

```c
usbd_select_interface(dev, vs_if, alt);
```

## 7. Open the isochronous pipe — by address

The second trap: when you walk the endpoints of an interface with `usbd_parse_descriptors(..., USB_DESC_ENDPOINT, k, ...)`, QNX returns **the default control endpoint 0 at index 0** for every interface. So "the first endpoint of the streaming alternate" is not the video endpoint. Match by address instead:

```c
struct usbd_desc_node *ifn, *epn;
usbd_interface_descriptor(dev, 1, vs_if, alt, &ifn);
for (int k = 0; k < 8; k++) {
    usbd_descriptors_t *d = usbd_parse_descriptors(dev, ifn, USB_DESC_ENDPOINT, k, &epn);
    if (!d) break;
    if (d->endpoint.bEndpointAddress == 0x84) { usbd_open_pipe(dev, d, &iso); break; }
}
```

(We first hit this with a USB microphone: the stream "opened" fine, but no callback ever came.)

## 8. Stream: isochronous URBs in flight

Isochronous IN data is only delivered if a request is already waiting for it. So keep several URBs queued, and resubmit each one from its completion callback:

```c
#define NURB 4      /* URBs in flight */
#define NPK  32     /* packets (microframes) per URB */

for (int i = 0; i < NURB; i++) {
    slot[i].urb = usbd_alloc_urb(NULL);
    slot[i].buf = usbd_alloc(NPK * maxp);
    usbd_alloc_isochronous_frame_list(NPK, &slot[i].fl);
}

static void submit(int i)
{
    for (int k = 0; k < NPK; k++) { slot[i].fl[k].frame_len = maxp; slot[i].fl[k].frame_status = 0; }
    usbd_setup_isochronous_stream(slot[i].urb, URB_DIR_IN | URB_ISOCH_ASAP, 0,
                                  slot[i].buf, NPK * maxp, slot[i].fl, NPK);
    usbd_io(slot[i].urb, iso, iso_done, (void *)(intptr_t)i, USBD_TIME_INFINITY);
}

static void iso_done(struct usbd_urb *urb, struct usbd_pipe *p, void *h)
{
    int i = (int)(intptr_t)h;
    for (int k = 0; k < NPK; k++) {
        uint32_t n = slot[i].fl[k].frame_len;            /* bytes actually received */
        if (n > maxp) n = maxp;
        add_packet(slot[i].buf + k * maxp, n);           /* packet k sits at k * maxp */
    }
    if (!stop) submit(i);
}
```

Two traps live here.

**Trap 3: don't queue too much.** We started with 8 URBs × 32 packets = 256 packets in flight. The Pi 4's xHCI transfer ring overflowed, `slog2info` filled with `out of TRBs`, and the USB stack wedged until a reboot (even the microphone stopped working). 3–4 URBs of 8–32 packets is plenty: 4 × 32 = 128 microframes = 16 ms of buffering.

**Trap 4: empty completions are normal.** An MJPEG camera sends each frame as a burst of full packets and then sends almost nothing until the next frame. So most completions report `actual length 0`. That is not an error. Our first version counted them as failures and gave up after 200, before a single frame arrived. If you are confused, dump the raw buffers and frame lengths to a file and study them on your PC. That's how we found it.

## 9. Rebuild frames from UVC payloads

Each isochronous packet starts with a **UVC payload header**:

| Byte | Meaning |
|---|---|
| 0 | header length (`bHeaderLength`, usually 2 or 12) |
| 1 | flags: bit 0 **FID** (toggles every frame), bit 1 **EOF**, bit 6 **ERR**, bit 7 EOH |
| 2… | optional PTS/SCR timestamps (our camera leaves them at 0) |

Append the bytes after the header. A frame ends on EOF, or when FID toggles:

```c
static void add_packet(const uint8_t *p, uint32_t n)
{
    if (n < 2) return;
    uint32_t hl = p[0];
    if (hl < 2 || hl > n) return;
    uint8_t fl = p[1];
    if (fid >= 0 && (fl & 1) != fid && flen) finish_frame();   /* a new frame started */
    fid = fl & 1;
    if (fl & 0x40) ferr = 1;                                    /* camera says: bad frame */
    append(p + hl, n - hl);
    if (fl & 0x02) finish_frame();                              /* end of frame */
}
```

In `finish_frame()`, keep a frame only if it is error-free and (for MJPEG) starts with `FF D8`. Skip the first 10–20 frames, because auto-exposure needs a moment and the first pictures are dark.

## 10. Make the MJPEG a real JPEG

Many webcams leave the **Huffman tables (DHT)** out of each MJPEG frame, because the MJPEG standard says to assume the standard tables from ITU T.81 Annex K. Some decoders add them for you; many image viewers and cloud vision APIs don't.

The fix: scan the markers up to Start-Of-Scan (`FF DA`). If there was no `FF C4`, insert one DHT segment with the four standard tables right before SOS. The tables are 420 bytes of constants; copy them from `usbcam.c` (`dc_l_bits`, `ac_l_val`…). We checked this by stripping the DHT from a known JPEG, running it through `write_jpeg()`, and comparing the decoded pixels: **identical**.

Write to `photo.jpg.tmp`, then `rename()`, so whoever reads the photo never sees half a file.

## 11. Bonus: motion detection without decoding JPEG

For "is anyone working at the desk?", you don't need a JPEG decoder. Ask for the **uncompressed YUY2** format at the smallest size (320×240) in PROBE/COMMIT. The frame is then raw `Y0 U Y1 V` bytes, and a complete frame is exactly `w * h * 2` bytes.

```c
/* 8x8 blocks of luma, compared with the previous frame */
for (by...) for (bx...) {
    int sum = 0;
    for (y = 0; y < 8; y++) for (x = 0; x < 8; x++)
        sum += frame[((by*8 + y) * w + bx*8 + x) * 2];        /* luma = even bytes */
    int v = sum / 64;
    if (abs(v - prev[by*bw + bx]) > 12) changed++;
    prev[by*bw + bx] = v;
}
/* every 0.5 s: printf("M %d %d\n", changed_per_mille, mean_brightness); fflush(stdout); */
```

In an empty room this prints `M 0 147` all day. A moving hand gives tens to hundreds per mille. Any language can read the lines from a pipe. Our Python service treats ≥ 8 ‰ as "the child is working" and counts long quiet periods as "stuck".

## 12. Build and run

```sh
qcc -Vgcc_ntoaarch64le -O2 -Wall -o usbcam usbcam.c -lusbdi
scp usbcam root@<pi>:/data/
ssh root@<pi>
slay -f sensor
/data/usbcam -d
/data/usbcam -V -o /tmp/cam.jpg          # ~1 s
/data/usbcam -f 1 -o /tmp/full.jpg       # 1920x1080
/data/usbcam -w                          # Ctrl-C to stop
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `usbd_attach: Device or resource busy` | The `sensor` service owns the camera | `slay -f sensor` |
| Stuck in `usbd_connect` | Not root | Run as root, or install setuid root |
| No insertion callback | The ident filter doesn't match (the device class is 0xEF, not 14) | Filter by vendor/product |
| Pipe opens, but no data | You opened endpoint 0 | Match the endpoint by address |
| `out of TRBs` in `slog2info`, then USB hangs | Too many isochronous packets queued | Fewer URBs/packets. Reboot to recover |
| Frames are 1/3 of the size they should be | `wMaxPacketSize` multiplier ignored | `(w & 0x7ff) * (1 + ((w >> 11) & 3))` |
| JPEG won't open in a viewer | No DHT segment | Insert the standard tables |
| First photos are dark | Auto-exposure is still settling | Skip about 20 frames |

## What you learned

- A UVC driver on QNX is a normal user-space process: connect, attach, read descriptors, PROBE/COMMIT, select an alternate, queue isochronous URBs, parse payload headers.
- Because it is just a process, you can supervise it, restart it, and drop its privileges like any other QNX service. In our robot, it runs under SLM next to the rest of the system.

Full source: [`native/usbcam/usbcam.c`](../../native/usbcam/usbcam.c). It also has a raw-dump option (`-R file`) for when you need to see exactly what the controller delivered.
