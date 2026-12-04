# whisper.cpp speech-to-text for QNX 8 (aarch64le, Raspberry Pi 4), built with the QNX SDP.
# Windows: run qnxsdp-env.bat, then "make -j8" in this folder. Output: stt
CC  = qcc -Vgcc_ntoaarch64le
CXX = q++ -Vgcc_ntoaarch64le_cxx
ARCH = -march=armv8-a+crc
DEFS = -DNDEBUG -DGGML_USE_CPU -DGGML_USE_CPU_REPACK -DGGML_SCHED_MAX_COPIES=4 -D_QNX_SOURCE -DWHISPER_VERSION=\"1.9.6-qnx\"
INC  = -Iinclude -Iggml/include -Iggml/src -Iggml/src/ggml-cpu -Isrc
CFLAGS   = -O3 $(ARCH) -std=gnu11 $(DEFS) $(INC)
CXXFLAGS = -O3 $(ARCH) -std=gnu++17 $(DEFS) $(INC)

G = ggml/src
C = $(G)/ggml-cpu
CSRC = $(G)/ggml.c $(G)/ggml-alloc.c $(G)/ggml-quants.c \
       $(C)/ggml-cpu.c $(C)/quants.c $(C)/arch/arm/quants.c
CXXSRC = $(G)/ggml.cpp $(G)/ggml-backend.cpp $(G)/ggml-backend-reg.cpp $(G)/ggml-backend-meta.cpp $(G)/ggml-backend-dl.cpp \
         $(G)/ggml-opt.cpp $(G)/ggml-threading.cpp $(G)/gguf.cpp \
         $(C)/ggml-cpu.cpp $(C)/binary-ops.cpp $(C)/unary-ops.cpp $(C)/ops.cpp $(C)/vec.cpp \
         $(C)/repack.cpp $(C)/arch/arm/repack.cpp $(C)/traits.cpp $(C)/hbm.cpp \
         $(C)/tiled/tiled.cpp $(C)/tiled/tiled-kernel.cpp \
         src/whisper.cpp src/aneforge/whisper-aneforge.cpp app/stt.cpp
OBJS = $(CSRC:=.o) $(CXXSRC:=.o)        # ggml.c and ggml.cpp both exist: keep the suffix

stt: $(OBJS)
	$(CXX) -o $@ $(OBJS) -lm

%.c.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@
%.cpp.o: %.cpp
	$(CXX) $(CXXFLAGS) -c $< -o $@
clean:
	rm -f $(OBJS) stt
