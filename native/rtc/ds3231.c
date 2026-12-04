/* ds3231: DS3231 real-time clock tool for QNX 8 (Raspberry Pi 4, /dev/i2c1).
 *   ds3231 -r   print the RTC time
 *   ds3231 -s   set the system clock from the RTC (at boot)
 *   ds3231 -w   write the system clock into the RTC (after NTP has set it)
 * The RTC keeps UTC. Build: qcc -Vgcc_ntoaarch64le -O2 -o ds3231 ds3231.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <devctl.h>
#include <hw/i2c.h>

#define RTC_ADDR 0x68
static int fd = -1;

static int rtc_read(uint8_t reg, uint8_t *out, int n)
{
    struct { i2c_sendrecv_t h; uint8_t d[16]; } m;
    memset(&m, 0, sizeof m);
    m.h.slave.addr = RTC_ADDR;
    m.h.slave.fmt = I2C_ADDRFMT_7BIT;
    m.h.send_len = 1;
    m.h.recv_len = n;
    m.h.stop = 1;
    m.d[0] = reg;
    int r = devctl(fd, DCMD_I2C_SENDRECV, &m, sizeof(m.h) + (n > 1 ? n : 1), NULL);
    if (r != EOK) { fprintf(stderr, "ds3231: i2c read failed: %s\n", strerror(r)); return -1; }
    memcpy(out, m.d, n);
    return 0;
}

static int rtc_write(uint8_t reg, const uint8_t *v, int n)
{
    struct { i2c_send_t h; uint8_t d[16]; } m;
    memset(&m, 0, sizeof m);
    m.h.slave.addr = RTC_ADDR;
    m.h.slave.fmt = I2C_ADDRFMT_7BIT;
    m.h.len = n + 1;
    m.h.stop = 1;
    m.d[0] = reg;
    memcpy(m.d + 1, v, n);
    int r = devctl(fd, DCMD_I2C_SEND, &m, sizeof(m.h) + n + 1, NULL);
    if (r != EOK) { fprintf(stderr, "ds3231: i2c write failed: %s\n", strerror(r)); return -1; }
    return 0;
}

static int bcd2bin(uint8_t b) { return (b >> 4) * 10 + (b & 0x0f); }
static uint8_t bin2bcd(int v) { return (uint8_t)(((v / 10) << 4) | (v % 10)); }

/* days since 1970-01-01 for a civil date (no timegm needed) */
static long days_from_civil(int y, int m, int d)
{
    y -= m <= 2;
    long era = (y >= 0 ? y : y - 399) / 400;
    long yoe = y - era * 400;
    long doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    long doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + doe - 719468;
}

/* returns seconds since epoch (UTC), or -1 if the RTC lost its time */
static long rtc_get(int verbose)
{
    uint8_t r[7], st;
    if (rtc_read(0x00, r, 7) || rtc_read(0x0f, &st, 1)) return -1;
    int sec = bcd2bin(r[0] & 0x7f), min = bcd2bin(r[1] & 0x7f), hour;
    if (r[2] & 0x40) hour = bcd2bin(r[2] & 0x1f) % 12 + ((r[2] & 0x20) ? 12 : 0);
    else hour = bcd2bin(r[2] & 0x3f);
    int day = bcd2bin(r[4] & 0x3f), mon = bcd2bin(r[5] & 0x1f), year = 2000 + bcd2bin(r[6]);
    if (verbose)
        printf("RTC %04d-%02d-%02d %02d:%02d:%02d UTC%s\n", year, mon, day, hour, min, sec,
               (st & 0x80) ? "  (oscillator-stop flag set)" : "");
    /* The stop flag can be set by a short power dip during a reboot while the time is still right.
       A real loss of time resets the chip to 2000-01-01, which the year check below rejects. */
    if (year < 2025 || mon < 1 || mon > 12 || day < 1 || day > 31) return -1;
    return days_from_civil(year, mon, day) * 86400L + hour * 3600L + min * 60L + sec;
}

static int rtc_set(time_t t)
{
    struct tm tm;
    gmtime_r(&t, &tm);
    uint8_t r[7] = {
        bin2bcd(tm.tm_sec), bin2bcd(tm.tm_min), bin2bcd(tm.tm_hour),    /* 24 h mode */
        (uint8_t)(tm.tm_wday + 1), bin2bcd(tm.tm_mday), bin2bcd(tm.tm_mon + 1),
        bin2bcd(tm.tm_year % 100)
    };
    uint8_t st;
    if (rtc_write(0x00, r, 7) || rtc_read(0x0f, &st, 1)) return -1;
    st &= (uint8_t)~0x80;                                                /* clear "oscillator stopped" */
    return rtc_write(0x0f, &st, 1);
}

int main(int argc, char **argv)
{
    const char *dev = getenv("RTC_I2C") ? getenv("RTC_I2C") : "/dev/i2c1";
    if (argc < 2 || argv[1][0] != '-') {
        fprintf(stderr, "usage: ds3231 -r | -s | -w   (bus %s, address 0x68)\n", dev);
        return 1;
    }
    fd = open(dev, O_RDWR);
    if (fd < 0) { perror(dev); return 1; }
    switch (argv[1][1]) {
    case 'r':
        return rtc_get(1) < 0 ? 2 : 0;
    case 's': {
        long t = rtc_get(1);
        if (t < 0) { fprintf(stderr, "ds3231: RTC time not valid, system clock not changed\n"); return 2; }
        struct timespec ts = { .tv_sec = t, .tv_nsec = 0 };
        if (clock_settime(CLOCK_REALTIME, &ts) != 0) { perror("clock_settime"); return 1; }
        printf("system clock set from RTC\n");
        return 0;
    }
    case 'w': {
        time_t now = time(NULL);
        struct tm tm;
        gmtime_r(&now, &tm);
        if (tm.tm_year + 1900 < 2025) { fprintf(stderr, "ds3231: system clock not set yet, RTC not changed\n"); return 2; }
        if (rtc_set(now)) return 1;
        printf("RTC set from system clock\n");
        return rtc_get(1) < 0 ? 2 : 0;
    }
    }
    fprintf(stderr, "ds3231: unknown option %s\n", argv[1]);
    return 1;
}
