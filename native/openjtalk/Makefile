# Open JTalk + hts_engine for QNX 8.0 (aarch64le), built with the QNX SDP.
# Windows:  run qnxsdp-env.bat, then "make" in this folder.
# Output:   open_jtalk  (copy it to the Pi)
CC  = qcc -Vgcc_ntoaarch64le
CXX = q++ -Vgcc_ntoaarch64le_cxx
O   = src/ojt
DIRS = jpcommon mecab2njd njd njd2jpcommon njd_set_accent_phrase njd_set_accent_type \
       njd_set_digit njd_set_long_vowel njd_set_pronunciation njd_set_unvoiced_vowel text2mecab
INC  = -Isrc/hts/include -Isrc/hts/lib -I$(O)/mecab/src $(addprefix -I$(O)/,$(DIRS))
DEFS = -DHAVE_CONFIG_H -DCHARSET_UTF_8 -DMECAB_CHARSET=utf-8 -DMECAB_UTF8_USE_ONLY -DAUDIO_PLAY_NONE
CFLAGS   = -O2 $(DEFS) $(INC)
CXXFLAGS = -O2 $(DEFS) $(INC)

CSRC   = $(wildcard src/hts/lib/*.c) $(foreach d,$(DIRS),$(wildcard $(O)/$(d)/*.c)) $(O)/bin/open_jtalk.c
CXXSRC = $(wildcard $(O)/mecab/src/*.cpp)
OBJS   = $(CSRC:.c=.o) $(CXXSRC:.cpp=.o)

open_jtalk: $(OBJS)
	$(CXX) -o $@ $(OBJS) -lm

%.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@

%.o: %.cpp
	$(CXX) $(CXXFLAGS) -c $< -o $@

clean:
	rm -f $(OBJS) open_jtalk
