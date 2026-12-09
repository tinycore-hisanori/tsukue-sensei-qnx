# tsukue_rtc — WebRTC (ICE + DTLS-SRTP + H.264) sender for QNX 8 / aarch64le
# Build on the host inside the QNX SDP env:  make -f build.mk -j8
.DEFAULT_GOAL := all
TP   ?= third_party
CC    = qcc -Vgcc_ntoaarch64le
CXX   = q++ -Vgcc_ntoaarch64le
AR    = ntoaarch64-ar
OPT   = -O2 -fPIC
O     = obj

# ---------------- libjuice (ICE) ----------------
JUICE_SRC := $(wildcard $(TP)/libjuice/src/*.c)
JUICE_OBJ := $(patsubst $(TP)/%.c,$(O)/%.o,$(JUICE_SRC))
$(JUICE_OBJ): CFLAGS = $(OPT) -DUSE_NETTLE=0 -DJUICE_STATIC -D_QNX_SOURCE -I$(TP)/libjuice/include/juice

# ---------------- libsrtp (SRTP, OpenSSL backend) ----------------
SRTP_SRC := srtp/srtp.c crypto/cipher/cipher.c crypto/cipher/null_cipher.c \
  crypto/cipher/aes_icm_ossl.c crypto/cipher/aes_gcm_ossl.c crypto/cipher/cipher_test_cases.c \
  crypto/hash/auth.c crypto/hash/null_auth.c crypto/hash/hmac_ossl.c crypto/hash/auth_test_cases.c \
  crypto/kernel/alloc.c crypto/kernel/crypto_kernel.c \
  crypto/kernel/err.c crypto/kernel/key.c crypto/math/datatypes.c \
  crypto/replay/rdb.c crypto/replay/rdbx.c
SRTP_OBJ := $(patsubst %.c,$(O)/libsrtp/%.o,$(SRTP_SRC))
$(SRTP_OBJ): CFLAGS = $(OPT) -DHAVE_CONFIG_H -D_QNX_SOURCE -Iconfig -I$(TP)/libsrtp/include -I$(TP)/libsrtp/crypto/include

# ---------------- openh264 (encoder only, C++ path) ----------------
OH := $(TP)/openh264/codec
OH_SRC := $(wildcard $(OH)/common/src/*.cpp) $(wildcard $(OH)/encoder/core/src/*.cpp) \
  $(OH)/encoder/plus/src/welsEncoderExt.cpp \
  $(wildcard $(OH)/processing/src/*/*.cpp)
OH_OBJ := $(patsubst $(TP)/%.cpp,$(O)/%.o,$(OH_SRC))
$(OH_OBJ): CXXFLAGS = $(OPT) -D_QNX_SOURCE -fno-exceptions \
  -I$(OH)/api/wels -I$(OH)/common/inc -I$(OH)/encoder/core/inc -I$(OH)/encoder/plus/inc \
  -I$(OH)/processing/interface -I$(OH)/processing/src/common -I$(OH)/processing/src/adaptivequantization \
  -I$(OH)/processing/src/downsample -I$(OH)/processing/src/scrolldetection -I$(OH)/processing/src/vaacalc

# ---------------- opus (audio encoder, float build) ----------------
include $(TP)/opus/celt_sources.mk
include $(TP)/opus/silk_sources.mk
include $(TP)/opus/opus_sources.mk
OPUS_SRC := $(addprefix $(TP)/opus/,$(CELT_SOURCES) $(SILK_SOURCES) $(SILK_SOURCES_FLOAT) $(OPUS_SOURCES) $(OPUS_SOURCES_FLOAT))
OPUS_OBJ := $(patsubst $(TP)/%.c,$(O)/%.o,$(OPUS_SRC))
$(OPUS_OBJ): CFLAGS = $(OPT) -DOPUS_BUILD -DVAR_ARRAYS -DHAVE_LRINTF -DHAVE_LRINT -D_QNX_SOURCE \
  -I$(TP)/opus/include -I$(TP)/opus/celt -I$(TP)/opus/silk -I$(TP)/opus/silk/float -I$(TP)/opus

# ---------------- tsukue_rtc ----------------
APP_OBJ := $(O)/tsukue_rtc.o
$(O)/tsukue_rtc.o: src/hls_mux.h
$(APP_OBJ): CXXFLAGS = $(OPT) -std=gnu++17 -D_QNX_SOURCE -DJUICE_STATIC \
  -I$(TP)/libjuice/include -I$(TP)/libsrtp/include -I$(TP)/libsrtp/crypto/include -Iconfig -I$(OH)/api/wels -I$(TP)/opus/include

all: tsukue_rtc

libs: $(O)/libjuice.a $(O)/libsrtp.a $(O)/libopenh264.a $(O)/libopus.a

$(O)/libjuice.a: $(JUICE_OBJ) ; $(AR) rcs $@ $^
$(O)/libsrtp.a:  $(SRTP_OBJ)  ; $(AR) rcs $@ $^
$(O)/libopenh264.a: $(OH_OBJ) ; $(AR) rcs $@ $^
$(O)/libopus.a:  $(OPUS_OBJ)  ; $(AR) rcs $@ $^

tsukue_rtc: $(APP_OBJ) $(O)/libjuice.a $(O)/libsrtp.a $(O)/libopenh264.a $(O)/libopus.a
	$(CXX) -o $@ $(APP_OBJ) $(O)/libopenh264.a $(O)/libopus.a $(O)/libsrtp.a $(O)/libjuice.a -ljpeg -lm -lssl -lcrypto -lsocket

$(O)/libsrtp/%.o: $(TP)/libsrtp/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(O)/%.o: $(TP)/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(O)/%.o: $(TP)/%.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -c $< -o $@
$(O)/%.o: src/%.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -c $< -o $@

clean: ; rm -rf $(O) tsukue_rtc
.PHONY: all libs clean
